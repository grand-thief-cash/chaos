"""Offline private recovery. Export only reviewed report hashes, restore into a fresh directory."""
import argparse
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import tempfile

from aegis.application.us_trial import digest, read, revision

FORMAT = "us-research-snapshots-v1"


def validate(record):
    report = record["report"]
    stamp = datetime.fromisoformat(record["captured"])
    session = date.fromisoformat(report["session"]).isoformat()
    edition = report["edition"]
    if (set(record) != {"report", "captured", "sha256"} or stamp.utcoffset() is None
            or session != report["session"] or report["mode"] != "RESEARCH_ONLY"
            or edition not in {"archive", "preliminary", "latest"}
            or digest(report) != record["sha256"] or not report["rules"]
            or datetime.fromisoformat(report["cutoff"]) > stamp):
        raise ValueError("Untrusted snapshot")
    name = revision(report) if edition == "latest" else edition
    return Path("reports") / session / (name + ".json")


def backup(base, target, approved):
    selected = set(approved)
    if not selected or not all(re.fullmatch("[0-9a-f]{64}", key) for key in selected):
        raise ValueError("Explicit reviewed digests required")
    records = []
    folder = (base / "reports").resolve(strict=True)
    for path in sorted(folder.glob("*/*.json")):
        if path.is_symlink() or path.parent.is_symlink():
            continue
        entry = read(path)
        if entry["sha256"] in selected:
            if validate(entry) != path.relative_to(folder.parent):
                raise ValueError("Unexpected edition")
            selected.remove(entry["sha256"])
            records.append(entry)
    if selected:
        raise ValueError("Reviewed snapshot not found")
    payload = dict(format=FORMAT, records=records)
    tag = digest(payload)
    with tempfile.NamedTemporaryFile(mode="w", dir=target.parent, delete=False) as tmp:
        try:
            json.dump(payload, tmp, allow_nan=False)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name, target)
        finally:
            os.unlink(tmp.name)
    return tag


def recover(source, target, expected):
    payload = json.loads(source.read_text())
    if (digest(payload) != expected or payload["format"] != FORMAT
            or not isinstance(payload["records"], list) or not payload["records"]):
        raise ValueError("Invalid recovery bundle")
    files = {}
    for entry in payload["records"]:
        name = validate(entry)
        if name in files:
            raise ValueError("Duplicate recovery record")
        files[name] = entry
    # The parent is private, created exclusively. A partial restore is never activated.
    target.mkdir(mode=0o700, exist_ok=False)
    for name, entry in files.items():
        path = target / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open("x") as stream:
            json.dump(entry, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        if read(path) != entry:
            raise IOError("Recovery readback failed")
    return len(files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    export = commands.add_parser("backup")
    export.add_argument("--approved", nargs="+", required=True)
    restore = commands.add_parser("recover")
    restore.add_argument("--sha256", required=True)
    for sub in (export, restore):
        sub.add_argument("source", type=Path)
        sub.add_argument("target", type=Path)
    args = parser.parse_args()
    if args.mode == "backup":
        print(backup(args.source, args.target, args.approved))
    else:
        print(recover(args.source, args.target, args.sha256))


if __name__ == "__main__":
    main()
