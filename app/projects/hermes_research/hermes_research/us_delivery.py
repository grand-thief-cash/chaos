"""Publish a derived-only research edition. Original observations remain on the source host."""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

from .storage import identifier, ObjectStore

BUCKET = "chaos-us-research"
PREFIX = "agent_research/us-market"
FORMAT = "daily-v1"


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def stamp(value):
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError("Missing time zone")
    return result


def project(entry):
    r = entry["report"]
    session = date.fromisoformat(r["session"])
    when = stamp(entry["captured"])
    cutoff = stamp(r["cutoff"])
    ny = ZoneInfo("America/New_York")
    if (entry["sha256"] != digest(r) or r["mode"] != "RESEARCH_ONLY"
            or r["edition"] not in ("archive", "preliminary", "latest")
            or cutoff > when or when > datetime.now(timezone.utc)
            or (r["edition"] != "latest" and cutoff.astimezone(ny).date() != session)):
        raise ValueError("Invalid snapshot")
    for p in [*r["history"], r["close"], r.get("quote"), r.get("vix")]:
        if p and (date.fromisoformat(p["session"]) > session or stamp(p["available_at"]) > cutoff):
            raise ValueError("Late evidence")
    if (r["close"] != next(iter(r["history"]), None) or r["price"]["count"] != len(r["history"])
            or (r["close"] or {}).get("session") != r["basis"]
            or (r["basis"] == r["session"]) != r["daily_current"]):
        raise ValueError("Snapshot basis mismatch")
    trends = {}
    for t in r["price"]["trends"]:
        if t["period"] not in (20, 50, 200) or t["direction"] not in ("UP","DOWN","TRANSITION","UNKNOWN"):
            raise ValueError("Unknown trend")
        trends[str(t["period"])] = t["direction"]
    market = r.get("market", "UNKNOWN")
    if market not in ("UP","DOWN","TRANSITION","UNKNOWN","PULLBACK","REBOUND","RANGE"):
        raise ValueError("Unknown market")
    return dict(format=FORMAT, mode="RESEARCH_ONLY", session=session.isoformat(),
                rules=identifier(r["rules"]), edition=r["edition"], snapshot=entry["sha256"],
                captured=when.isoformat(), cutoff=cutoff.isoformat(), basis=r["basis"],
                backfilled=r["edition"] != "latest" and when.astimezone(ny).date() > session,
                current=r["daily_current"], source_error=bool(r["errors"]),
                market=market if r["daily_current"] else "UNKNOWN", trends=trends if r["daily_current"] else {},
                alert_codes=[code for code in r["price"].get("alerts", [])
                             if r["daily_current"] and code in ("L10","L20","DROP","H20","SURGE")])


def publish(store, entry):
    doc = project(entry)
    key = f"{PREFIX}/{doc['session']}/{doc['edition']}/{doc['rules']}/{FORMAT}/{digest(doc)}.json"
    raw = json.dumps(doc, allow_nan=False, sort_keys=True).encode()
    store.ready()
    try:
        existing = store.get_bytes(key)
    except Exception as exc:
        if not isinstance(exc, FileNotFoundError) and getattr(exc, "code", None) != "NoSuchKey":
            raise
        store.put_bytes(key, raw, "application/json")
        existing = store.get_bytes(key)
    if existing != raw:
        raise IOError("Object mismatch")
    return dict(key=key, sha256=sha256(raw).hexdigest(), snapshot=doc["snapshot"], verified=True)


def deliver(config, entry):
    if config["bucket"] != BUCKET:
        raise ValueError("Dedicated bucket required")
    return publish(ObjectStore(config, prefix=PREFIX), entry)


if __name__ == "__main__":
    path = Path(os.environ["US_REPORT_STORE"])
    if path.stat().st_mode & 0o077 or path.is_symlink():
        raise ValueError("Private configuration required")
    print(json.dumps(deliver(json.loads(path.read_text()), json.load(sys.stdin))))
