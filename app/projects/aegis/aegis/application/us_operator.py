"""Private, explicitly enabled single-operator endpoint. No access to market data writes."""
from datetime import datetime, timezone
import json
import secrets
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from aegis.application.us_trial import home
from aegis.application.us_system_review import record, system_review
from aegis.domain.us_cash_calendar import NY


def authenticate(base, origin, token, secure, loopback):
    if not base or not origin or not token or not (secure or loopback):
        raise HTTPException(403, "Private review disabled")
    try:
        path = base/"operator.json"
        if path.stat().st_mode & 0o077 or path.is_symlink():
            raise ValueError()
        config = json.loads(path.read_text())
        url = urlsplit(origin)
        if not (url.scheme == "https" or (loopback and url.hostname in ("localhost","127.0.0.1","::1"))):
            raise ValueError()
        if (len(config["token"]) < 32 or not secrets.compare_digest(token,config["token"])
                or config["origin"] != origin or not config["reviewer"].strip()):
            raise ValueError()
        return config["reviewer"]
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        raise HTTPException(403, "Private review unavailable") from None


def apply(base, actor, raw):
    if not isinstance(raw,dict):
        raise ValueError()
    action = raw["action"]
    if action != "HISTORY":
        common = {"action","rule_id","reference","reason"}
        event = {"event_id","started","known","function","verified","source","affected","event_type"}
        fields = {"REGISTER":{"operator","function","condition","recovery_source","release_condition"},
                  "OPEN":event|{"unplanned","due"}, "RESTORE":event|{"other_clear","feed_gap"},
                  "CHECK":{"feed_gap","complete"}, "REQUEST":{"event_id"}, "DISPUTE":{"event_id"},
                  "NARROW":{"event_id","scope"}, "REJECT":{"event_id"}, "CORRECT":{"event_id"}}
        if set(raw) != common | fields[action]:
            raise ValueError()
        record(base,dict(raw,reviewer=actor))
    path = base/"system-reviews.jsonl"
    history = []
    if path.exists():
        import fcntl
        with path.open() as stream:
            fcntl.flock(stream, fcntl.LOCK_SH)
            for line in stream:
                item = json.loads(line)
                if item["reviewer"] == actor:
                    history.append(item)
    now = datetime.now(timezone.utc)
    return dict(history=history[::-1], audit=system_review(base,now.astimezone(NY).date(),now))


async def operator(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    base = home()
    actor = authenticate(base,request.headers.get("origin"),request.headers.get("x-chaos-review"),
                         request.url.scheme=="https",request.client and request.client.host in ("127.0.0.1","::1")
                         and request.url.hostname in ("127.0.0.1","::1","localhost"))
    if request.headers.get("content-type","").split(";")[0] != "application/json":
        raise HTTPException(415,"JSON only")
    body = bytearray()
    async for chunk in request.stream():
        if len(body)+len(chunk) > 16384:
            raise HTTPException(413,"Too large")
        body.extend(chunk)
    try:
        return await run_in_threadpool(apply,base,actor,json.loads(body))
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError, RecursionError):
        raise HTTPException(422,"Review not accepted") from None
    except OSError:
        raise HTTPException(503,"Review ledger unavailable") from None
