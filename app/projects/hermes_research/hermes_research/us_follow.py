"""Listen for sealed files from Aegis. No feed downloads, external API or cron registration."""
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import stat
import tempfile
import time

from .storage import ObjectStore
from .us_deep import VERSION, invoke, research, validate
from .us_delivery import BUCKET, PREFIX, digest, project, publish
from .us_review_text import describe

log = logging.getLogger(__name__)


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
        try:
            json.dump(dict(payload=value, digest=digest(value)),tmp,allow_nan=False)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name,path)
        finally:
            os.unlink(tmp.name)


def read(path):
    record = json.loads(path.read_text())
    if digest(record["payload"]) != record["digest"]:
        raise ValueError("Local receipt mismatch")
    return record["payload"]


def path_for(state, entry):
    return state/"notes"/VERSION/(entry["sha256"]+".json")


def load_note(state, entry):
    return validate(entry, read(path_for(state,entry)))


def publish_note(store, entry, note):
    doc = project(entry)
    validate(entry, note)
    obj = dict(note=note,reading=describe(note),mode="RESEARCH_ONLY",backfilled=doc["backfilled"])
    key = f"{PREFIX}/{doc['session']}/{doc['edition']}/{doc['rules']}/{VERSION}/{digest(obj)}.json"
    raw = json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()
    try:
        previous = store.get_bytes(key)
    except Exception as exc:
        if not isinstance(exc,FileNotFoundError) and getattr(exc,"code",None)!="NoSuchKey":
            raise
        store.put_bytes(key,raw,"application/json")
        previous = store.get_bytes(key)
    if previous!=raw:
        raise IOError("Note readback mismatch")
    return key


def handle(store, path, state, filings=None, ask=invoke):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Unexpected link")
    entry = json.loads(path.read_bytes())
    doc = project(entry)
    if (path.parent.name != doc["session"] or
            (path.stem != doc["edition"] if doc["edition"]!="latest" else not path.stem.startswith("revision-"))):
        raise ValueError("Wrong edition")
    identity = digest([entry["sha256"],entry["captured"]])
    receipt = state/"verified"/VERSION/(identity+".json")
    if receipt.exists():
        result=read(receipt)
        if result["snapshot"]!=entry["sha256"] or result.get("verified") is not True:
            raise ValueError("Bad acknowledgement")
        return "SKIPPED"
    # Always make the deterministic reading durable first. Generation is optional.
    result=publish(store, entry)
    if doc["edition"] != "preliminary":
        location = path_for(state,entry)
        if not location.exists():
            note=research(entry,filings,ask)
            validate(entry,note)
            write(location,note)
        note=load_note(state,entry)
        result.update(note=publish_note(store,entry,note),status=note["status"])
    result["checked"]=datetime.now(timezone.utc).isoformat()
    write(receipt,result)
    return result.get("status","SEALED")


def visible_filings(folder, entry):
    if not folder.is_dir():
        return None
    cutoff=entry["report"]["cutoff"]
    from .us_delivery import stamp
    for path in sorted(folder.glob("20*T*Z.json"), reverse=True):
        if path.is_symlink():
            continue
        try:
            item=json.loads(path.read_text())
            if stamp(item["checked"]) <= stamp(cutoff):
                return item
        except (ValueError,TypeError,OSError,KeyError):
            continue
    return None


def sweep(store, root, state, seen, ask=invoke):
    counts={}
    for file in sorted((root/"reports").glob("*/*.json"), reverse=True):
        try:
            meta=file.lstat()
            if not stat.S_ISREG(meta.st_mode) or file.parent.is_symlink():
                continue
            signature=(meta.st_ino,meta.st_size,meta.st_mtime_ns)
            if seen.get(file)==signature:
                continue
            entry=json.loads(file.read_bytes())
            status=handle(store,file,state,visible_filings(root/"sec",entry),ask)
            seen[file]=signature
        except Exception as error:
            status="RETRY"
            log.warning("US research pending (%s)",type(error).__name__)
        counts[status]=counts.get(status,0)+1
    return counts


def main():
    logging.basicConfig(level=logging.INFO)
    cfg=Path("/run/us-store.json")
    if cfg.stat().st_mode & 0o077:
        raise ValueError("Private store configuration required")
    config=json.loads(cfg.read_text())
    if config["bucket"]!=BUCKET:
        raise ValueError("Unexpected bucket")
    store=ObjectStore(config,prefix=PREFIX)
    seen={}
    state=Path("/state")
    while True:
        counts=sweep(store,Path("/input"),state,seen)
        if counts:
            log.info("Sealed editions %s",counts)
        heartbeat=state/"health.tmp"
        heartbeat.write_text(json.dumps(dict(at=time.time(),verified=len(seen),failed=counts.get("RETRY",0))))
        heartbeat.replace(state/"health.json")
        time.sleep(60)


if __name__=="__main__":
    main()
