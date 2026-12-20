"""Read-only arrival audit. An observation's date is never its availability time."""
import asyncio
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite

import httpx

from aegis.domain.macro_release import utc_time
from aegis.domain.us_cash_calendar import (
    CALENDAR_VERSION, NY, cash_clock, close_hour, previous_cash_session,
)

# Do not merge other feeds, especially a VIXCLS fallback, into the primary series.
STREAMS = {
    "quote": ("SPX", "quote", "tencent", ".INX"),
    "spx": ("SPX", "daily", "fred", "SP500"),
    "vix": ("VIX", "daily", "cboe", "VIX"),
}
ETF_POOL = ("SPY", "QQQ", "IWM", "RSP", "XLB", "XLC", "XLE", "XLF", "XLI",
            "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY")


IDENTITIES = {**STREAMS, "hy": ("HY_OAS", "daily", "fred", "BAMLH0A0HYM2")}


def session_window(at, count):
    day = date.fromisoformat(cash_clock(at)["completed_session"])
    days = []
    for _ in range(count):
        days.append(day)
        day = previous_cash_session(day)
    return days


def _observation(row, stream, at):
    identity = tuple(row[k] for k in ("metric", "frequency", "source", "provider_identity"))
    if identity != IDENTITIES[stream]:
        return None
    if row["unit"] != ("percent" if stream == "hy" else "index_points") or not isfinite(row["value"]) or row["value"] <= 0:
        raise ValueError("Unexpected unit or value")
    seen = max(utc_time(row["first_seen_at"]), utc_time(row["received_at"]))
    clock = utc_time(row["source_at"]) if row.get("source_at") else None
    if stream == "quote" and clock is None:
        raise ValueError("No quote clock")
    available = max(seen, clock) if clock else seen
    if available > at:
        return None
    return (available, clock, str(row["observation_id"]), Decimal(str(row["value"])))


async def _read(client, stream, start, at):
    metric, frequency, _, _ = IDENTITIES[stream]
    params = dict(metric=metric, frequency=frequency, start_date=start.isoformat(),
                  as_of=at.isoformat(), limit=5000)
    groups = defaultdict(list)
    try:
        for _ in range(4):
            r = await client.get("/api/v2/us-risk/observations", params=params)
            if r.status_code == 429:
                return {}, "RATE_LIMITED"
            r.raise_for_status()
            page = r.json()
            if not isinstance(page["data"], list) or not isinstance(page["has_more"], bool):
                raise ValueError("Invalid page")
            for row in page["data"]:
                point = _observation(row, stream, at)
                if point:
                    groups[date.fromisoformat(row["observation_date"])].append(point)
            if not page["has_more"]:
                return groups, None
            offset = page["next_offset"]
            if offset <= params.get("offset", 0) or utc_time(page["as_of"]) != at:
                raise ValueError("Invalid page boundary")
            params["offset"] = offset
        return {}, "INCOMPLETE"
    except httpx.HTTPError:
        return {}, "UNAVAILABLE"
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return {}, "INVALID"


def _arrival(point, deadline, at, error):
    if error:
        return {"status": error}
    data = {}
    if point:
        data = {"available_at": point[0].isoformat(), "id": point[2]}
        if point[1]:
            data["source_at"] = point[1].isoformat()
    if point and point[0] <= deadline:
        status = "ON_TIME"
    elif at < deadline:
        status = "PENDING"
    else:
        status = "LATE" if point else "MISSING"
    return {**data, "status": status}


def _session(day, groups, errors, at):
    close = datetime.combine(day, time(close_hour(day)), NY)
    early = close + timedelta(minutes=30)
    archive = datetime.combine(day, time(20, 30), NY)
    quotes = [p for p in groups["quote"].get(day, []) if close <= p[1] <= early]
    # Pick the last quote actually known by the initial cutoff. Late receipts
    # are evidence of delay only, never a replacement for a timely reading.
    q = max((p for p in quotes if p[0] <= early), key=lambda p: (p[1], p[0], p[2]),
            default=min(quotes, default=None))
    spx = min(groups["spx"].get(day, []), default=None)
    vix = min(groups["vix"].get(day, []), default=None)
    match = None
    if q and q[0] <= early and spx:
        match = (q[3].quantize(Decimal("0.01"), ROUND_HALF_UP)
                 == spx[3].quantize(Decimal("0.01"), ROUND_HALF_UP))
    last_vix = max((d for d, points in groups["vix"].items()
                    if d <= day and any(p[0] <= min(archive, at) for p in points)), default=None)
    return {
        "session": day.isoformat(), "close": close.isoformat(),
        "preliminary": early.isoformat(), "archive": archive.isoformat(),
        "quote": _arrival(q, early, at, errors.get("quote")),
        "spx": _arrival(spx, archive, at, errors.get("spx")),
        "vix": _arrival(vix, archive, at, errors.get("vix")),
        "vix_at_archive": last_vix.isoformat() if last_vix else None,
        "quote_matches_first_daily": match,
    }


async def capabilities(service, as_of=None, days=20):
    now = datetime.now(timezone.utc)
    at = utc_time(as_of) if as_of is not None else now
    if at > now:
        raise ValueError("Future cutoff")
    sessions = session_window(at, days)
    # Extra sessions supply the VIX age at the oldest archive cutoff.
    valid = set(session_window(at, days + 5))
    async with httpx.AsyncClient(base_url=service.url, transport=service.transport,
                                 timeout=12, trust_env=False) as client:
        parts = await asyncio.gather(*(_read(client, key, min(valid), at) for key in STREAMS))
    groups = {k: {d: rows for d, rows in data.items() if d in valid}
              for k, (data, _) in zip(STREAMS, parts)}
    errors = {k: error for k, (_, error) in zip(STREAMS, parts) if error}
    rows = [_session(day, groups, errors, at) for day in sessions]
    summary = {}
    for key in STREAMS:
        deadline = "preliminary" if key == "quote" else "archive"
        due = [r for r in rows if utc_time(r[deadline]) <= at]
        summary[key] = {
            "due": len(due),
            "on_time": None if key in errors else sum(r[key]["status"] == "ON_TIME" for r in due),
            "late": None if key in errors else sum(r[key]["status"] == "LATE" for r in due),
            "source": STREAMS[key][2], "instrument": STREAMS[key][3],
        }
    return {"as_of": at.isoformat(), "calendar_version": CALENDAR_VERSION,
            "mode": "RESEARCH_ONLY", "access": "READ_ONLY_GET",
            "summary": summary, "sessions": rows, "errors": errors,
            "etf_pool": ETF_POOL, "total_return_status": "NOT_CONNECTED"}
