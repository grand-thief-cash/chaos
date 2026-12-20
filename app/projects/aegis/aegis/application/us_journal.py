"""Forward-only scoring of sealed same-day reports, never revisions or backfills."""
from collections import Counter
from datetime import datetime
from math import isfinite

from aegis.application.us_trial import read, cutoffs, home
from aegis.application.us_research import session_window
from aegis.domain.us_cash_calendar import NY
from aegis.domain.us_quality import forward
from aegis.domain.us_candidates import observations, track

VERSION = "SPX-ETF-v2"
DIRECTIONS = ("UP", "DOWN")


def sample(base, day, at):
    session = day.isoformat()
    row = dict(session=session, rules=None, close=None, direction=None, signals=[])
    try:
        entry = read(base / "reports" / session / "archive.json")
        r = entry["report"]
        when = datetime.fromisoformat(entry["captured"])
        due = cutoffs(day)["archive"]
        if not due <= when <= at or when.astimezone(NY).date() != day:
            return dict(row, status="LATE")
        if datetime.fromisoformat(r["cutoff"]) != due or r["mode"] != "RESEARCH_ONLY":
            raise ValueError()
        returns, candidates = observations(r)
        from aegis.domain.us_replay import inputs
        ctx = r["context"]
        vix = r.get("vix") or {}
        audit = ctx.get("system_review") or {}
        row.update(inquiries=r.get("inquiries"), captured=entry["captured"], macro=ctx.get("macro", []),
                   vix=vix.get("value") if vix.get("session") == session else None,
                   review_at=audit.get("confirmed") or audit.get("received"), event_known=audit.get("known"), event_count=audit.get("active"),
                   source=ctx.get("etf", {}).get("source"))
        row.update(returns=returns, candidates=candidates, rules=r["rules"], snapshot=entry["sha256"],
                   **inputs(r,returns))
        if not r["daily_current"]:
            return dict(row, status="STALE")
        p = r["close"]
        if (p["session"] != session or p["source"] != "fred" or p["instrument"] != "SP500"
                or not isfinite(p["value"]) or p["value"] <= 0
                or datetime.fromisoformat(p["available_at"]) > due):
            raise ValueError()
        medium = next(t for t in r["price"]["trends"] if t["period"] == 50)
        direction = medium["direction"]
        if direction not in (*DIRECTIONS,"UNKNOWN","TRANSITION"):
            raise ValueError("Invalid direction")
        signals = [dict(kind=key, layer="PRICE", anchor=None) for key in r["price"]["alerts"]]
        for event in (r.get("cycle") or {}).get("events", []):
            if event["day"] == session and event["kind"] in (
                    "T1", "T2", "T3", "T4", "T5", "T6", "TF", "B1", "B2", "B3", "B4",
                    "B5", "B6", "BF", "DIRECT", "EXPIRED", "CANCELLED"):
                signals.append(dict(kind=event["kind"], layer="CYCLE", anchor=event["anchor"],
                                    round=event["round"]))
        return dict(row, rules=r["rules"], status="OK", direction=direction,
                    market=r.get("market"),floor=r["price"].get("l10"),ma50=medium.get("ma"), close=p["value"], signals=signals, snapshot=entry["sha256"])
    except FileNotFoundError:
        return dict(row, status="MISSING")
    except (ValueError, TypeError, StopIteration, OSError, KeyError, AttributeError):
        return dict(row, returns={}, candidates={}, status="INVALID")


def horizon(rows, index, n, anchor, kind):
    window = rows[index:index+n+1]
    if len(window) < n+1:
        return dict(status="PENDING", remaining=n+1-len(window))
    due = window[-1]["session"]
    if any(r["close"] is None for r in window):
        return dict(status="INSUFFICIENT", due=due)
    prices = [r["close"] for r in window]
    result = forward(prices, 0, n)
    # The sign of an SPX move is never inverted for a top alert.
    result["best_pct"] = 100*(max(prices[1:])/prices[0]-1)
    if anchor is not None and kind in ("T4", "B4", "T5", "B5"):
        result["breach"] = next((row["session"] for row in window[1:]
                                 if (row["close"] > anchor if kind[0] == "T" else row["close"] < anchor)), None)
    return dict(result, status="MATURE", due=due)


def summarize(rows):
    monthly, events = {}, []
    previous = version = None
    for i, row in enumerate(rows):
        events.extend(track(rows, i))
        if row["status"] != "OK":
            previous = version = None
            continue
        month = row["session"][:7]
        key = (month, row["rules"])
        group = monthly.setdefault(key, dict(month=month, rules=key[1], days=0, transition=0,
                                             unknown=0, changes=0, mature=0, reversed=0))
        group["days"] += 1
        if version != key[1]:
            previous, version = None, key[1]
        signals = row["signals"].copy()
        direction = row["direction"]
        if direction == "TRANSITION":
            group["transition"] += 1
        elif direction not in DIRECTIONS:
            previous = None
            group["unknown"] += 1
        else:
            if previous and previous != direction:
                group["changes"] += 1
                signals.append(dict(kind=direction, layer="PRICE", anchor=None))
                following = rows[i+1:i+6]
                if len(following) == 5 and all(
                        r["rules"] == version and r["direction"] in (*DIRECTIONS, "TRANSITION")
                        for r in following):
                    group["mature"] += 1
                    group["reversed"] += int(any(r["direction"] == previous for r in following))
            previous = direction
        for signal in signals:
            windows = {str(n): horizon(rows, i, n, signal["anchor"], signal["kind"]) for n in (5, 20, 60)}
            events.append(dict(signal, session=row["session"], rules=version,
                               snapshot=row["snapshot"], windows=windows))
    return dict(version=VERSION, total=len(rows), coverage=Counter(r["status"] for r in rows),
                monthly=list(monthly.values())[::-1], events=events[::-1])


def journal(at, count=120):
    base = home()
    if not base:
        return {"enabled": False}
    days = [day for day in reversed(session_window(at, count+1)) if cutoffs(day)["archive"] <= at]
    rows = [sample(base, day, at) for day in days[-count:]]
    # Do not treat time before the first trial file as failed daily runs.
    first = next((i for i, r in enumerate(rows) if r["status"] != "MISSING"), len(rows))
    return dict(enabled=True, **summarize(rows[first:]))
