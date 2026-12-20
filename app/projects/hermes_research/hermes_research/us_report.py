"""Archive one reviewed Aegis report. No background writer or implicit weekly credentials.

Pipe a reviewed /api/v1/research/us/report JSON response to
python -m hermes_research.us_report --config /run/secrets/us-report.json
The private JSON file contains endpoint, secure, access_key, secret_key and bucket.
Use a dedicated identity scoped by policies/us-report.json. Do not reuse the weekly key.
"""
import argparse
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import sys

from .storage import ObjectStore, identifier

BUCKET = "chaos-us-research"
PREFIX = "agent_research/us-market"


def timestamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("Report times must include an offset")
    return stamp


def archive(store, report):
    if report["mode"] != "RESEARCH_ONLY" or report["errors"]:
        raise ValueError("Review source failures before archiving")
    session = date.fromisoformat(report["session"])
    edition = report["edition"]
    if edition not in ("preliminary", "archive", "latest"):
        raise ValueError("Invalid edition")
    rules = identifier(report["rules"])
    cutoff = timestamp(report["cutoff"])
    history = report["history"]
    if (not history or history[0] != report["close"] or report["basis"] != history[0]["session"]
            or report["price"]["count"] != len(history)
            or report["daily_current"] != (report["basis"] == session.isoformat())):
        raise ValueError("Inconsistent daily evidence")
    for point in [*history, report["quote"], report["vix"]]:
        if point and (date.fromisoformat(point["session"]) > session
                      or timestamp(point["available_at"]) > cutoff):
            raise ValueError("Evidence exceeds cutoff")
    data = json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode()
    digest = sha256(data).hexdigest()
    key = f"{PREFIX}/{session.isoformat()}/{edition}/{rules}/{digest}.json"
    store.ready()
    store.put_bytes(key, data, "application/json; charset=utf-8")
    if store.get_bytes(key) != data:
        raise IOError("Report readback mismatch")
    return {"key": key, "sha256": digest, "bytes": len(data)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    if config["bucket"] != BUCKET:
        parser.error("A dedicated US research bucket is required")
    report = json.load(sys.stdin)
    print(json.dumps(archive(ObjectStore(config, prefix=PREFIX), report)))


if __name__ == "__main__":
    main()
