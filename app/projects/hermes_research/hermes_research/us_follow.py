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


def receipt_for(state,entry):
    identity = digest([entry["sha256"],entry["captured"]])
    return state/"verified"/VERSION/(identity+".json")


def handle(store, path, state, filings=None, ask=invoke):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Unexpected link")
    entry = json.loads(path.read_bytes())
    doc = project(entry)
    if (path.parent.name != doc["session"] or
            (path.stem != doc["edition"] if doc["edition"]!="latest" else not path.stem.startswith("revision-"))):
        raise ValueError("Wrong edition")
    receipt = receipt_for(state,entry)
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


def files(root):
    # glob() can hide access failures. An unreadable directory isn't an empty queue.
    for day in sorted((root/"reports").iterdir(), reverse=True):
        if day.is_symlink() or not day.is_dir():
            continue
        for path in sorted(day.iterdir(), reverse=True):
            if path.suffix == ".json" and stat.S_ISREG(path.lstat().st_mode):
                yield path


def sweep(store, root, state, seen, ask=invoke, *, limit=None, retries=None):
    from .us_schedule import Deferred
    counts = {}
    pending = False
    for file in files(root):
        try:
            meta = file.lstat()
            signature = (meta.st_ino, meta.st_size, meta.st_mtime_ns)
            if seen.get(file)==signature:
                continue
            if retries is not None and retries.get(file,0)>time.monotonic():
                pending = True
                continue
            if limit is not None and limit<=0:
                counts["PENDING"] = 1
                break
            entry=json.loads(file.read_bytes())
            status=handle(store,file,state,visible_filings(root/"sec",entry),ask)
            seen[file]=signature
            if retries is not None:
                retries.pop(file,None)
        except Deferred:
            counts["BUSY"]=1
            break
        except Exception as error:
            status="RETRY"
            if retries is not None:
                retries[file]=time.monotonic()+60
            log.warning("US research pending (%s)", type(error).__name__)
        counts[status]=counts.get(status,0)+1
        if limit is not None and status!="SKIPPED":
            limit-=1
    if pending:
        counts["RETRY"]=counts.get("RETRY",0)+1
    return counts


def check_existing(store, root, state):
    """Read-only cutover check. Never call publish or infer success from a count."""
    from hashlib import sha256
    verified = notes = waiting = 0
    for path in files(root):
        entry=json.loads(path.read_bytes())
        doc=project(entry)
        receipt=receipt_for(state,entry)
        if not receipt.exists():
            waiting+=1
            continue
        ack=read(receipt)
        raw=store.get_bytes(ack["key"])
        if (ack["verified"] is not True or ack["snapshot"]!=entry["sha256"]
                or sha256(raw).hexdigest()!=ack["sha256"] or json.loads(raw)!=doc):
            raise ValueError("Daily readback failed")
        if doc["edition"]!="preliminary":
            note=load_note(state,entry)
            obj=json.loads(store.get_bytes(ack["note"]))
            if (obj["note"]!=note or obj["reading"]!=describe(note)
                    or not ack["note"].endswith("/"+digest(obj)+".json")):
                raise ValueError("Annotation readback failed")
            notes+=1
        verified+=1
    return dict(verified=verified,notes=notes,waiting=waiting)
