"""Compose a point-in-time report without saving, generating text or mixing quote and close."""
import asyncio
from datetime import datetime, time, timedelta, timezone

import httpx

from aegis.application.us_research import STREAMS, _read, session_window
from aegis.domain.macro_release import utc_time
from aegis.domain.us_cash_calendar import CALENDAR_VERSION, NY, close_hour, is_cash_session
from aegis.domain.us_price import indicators


def evidence(day, stream, point):
    available, clock, key, value = point
    return dict(session=day.isoformat(), id=key, value=float(value),
                source=STREAMS[stream][2], instrument=STREAMS[stream][3],
                available_at=available.isoformat(), source_at=clock.isoformat() if clock else None)


def latest(rows, at):
    return max((p for p in rows if p[0] <= at), key=lambda p: (p[0], p[2]), default=None)


async def price_report(service, session=None, edition="latest", as_of=None):
    now = datetime.now(timezone.utc)
    at = utc_time(as_of) if as_of is not None else now
    if at > now:
        raise ValueError("Future cutoff")
    day = session or session_window(at, 1)[0]
    if not is_cash_session(day):
        raise ValueError("Not a US cash session")
    close = datetime.combine(day, time(close_hour(day)), NY)
    early = close + timedelta(minutes=30)
    archive = datetime.combine(day, time(20, 30), NY)
    cutoff = {"preliminary": early, "archive": archive, "latest": at}[edition]
    if close > at or cutoff > at:
        raise ValueError("Report deadline has not arrived")
    days = session_window(close, 260)
    async with httpx.AsyncClient(base_url=service.url, transport=service.transport,
                                 timeout=12, trust_env=False) as client:
        parts = await asyncio.gather(*(
            _read(client, name, day if name == "quote" else days[-1],
                  min(cutoff, early) if name == "quote" else cutoff)
            for name in STREAMS))
    groups = {name: rows for name, (rows, _) in zip(STREAMS, parts)}
    errors = {name: err for name, (_, err) in zip(STREAMS, parts) if err}
    quote = max((p for p in groups["quote"].get(day, ()) if close <= p[1] <= early
                 and p[0] <= min(early, cutoff)), key=lambda p: (p[1], p[0], p[2]), default=None)
    vix = next((evidence(d, "vix", p) for d in days[:6]
                if (p := latest(groups["vix"].get(d, ()), cutoff))), None)
    dates, prices, observations = [], [], []
    for d in days:
        point = latest(groups["spx"].get(d, ()), cutoff)
        if point:
            dates.append(d.isoformat())
            prices.append(point[3])
            observations.append(evidence(d, "spx", point))
        elif prices:
            break
    dates.reverse()
    prices.reverse()
    current = indicators(dates, prices)
    changes = []
    if len(prices) > 1:
        previous = indicators(dates[:-1], prices[:-1])
        for old, new in zip(previous["trends"], current["trends"]):
            if old["direction"] != new["direction"] and old["direction"] != "UNKNOWN":
                changes.append(dict(period=new["period"], before=old["direction"], after=new["direction"]))
    return dict(mode="RESEARCH_ONLY", rules="R4.2.0-rc1", calendar_version=CALENDAR_VERSION,
                session=day.isoformat(), edition=edition, cutoff=cutoff.isoformat(),
                basis=dates[-1] if dates else None, daily_current=bool(dates and dates[-1] == day.isoformat()),
                quote=evidence(day, "quote", quote) if quote else None, vix=vix,
                close=observations[0] if observations else None, history=observations,
                price=current, changes=changes, errors=errors)
