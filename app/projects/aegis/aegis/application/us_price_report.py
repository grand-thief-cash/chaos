"""Compose a point-in-time report without saving, generating text or mixing quote and close."""
import asyncio
from datetime import datetime, time, timedelta, timezone

import httpx

from aegis.application.us_research import STREAMS, _read, session_window
from aegis.domain.macro_release import utc_time
from aegis.domain.us_cash_calendar import CALENDAR_VERSION, NY, close_hour, is_cash_session
from aegis.domain.us_price import indicators
from aegis.application.us_structure import recorded
from aegis.domain.us_cash_calendar import is_cash_session, previous_cash_session
from aegis.domain.policy_release import policy_view
from aegis.domain.us_watch import recovery, watches
from aegis.domain.us_breadth import health
from aegis.domain.us_cycle import replay
from aegis.domain.us_opportunity import opportunities
from aegis.domain.us_outlook import outlook
from aegis.domain.us_context import credit, volatility, market, scenarios, highlights


def evidence(day, stream, point):
    available, clock, key, value = point
    return dict(session=day.isoformat(), id=key, value=float(value),
                source=STREAMS[stream][2], instrument=STREAMS[stream][3],
                available_at=available.isoformat(), source_at=clock.isoformat() if clock else None)


def latest(rows, at):
    return max((p for p in rows if p[0] <= at), key=lambda p: (p[0], p[2]), default=None)


async def context(service, client, day, cutoff):
    start = day - timedelta(days=550)

    from aegis.domain.us_macro_evidence import macro_evidence
    from aegis.application.us_system_review import system_review
    from aegis.application.us_trial import home
    releases = []

    async def policy():
        try:
            rows = await service._pages(client, "/api/v2/macro-risk/releases", dict(
                start_date=start.isoformat(), as_of=cutoff.isoformat(), limit=5000))
            releases.extend(rows)
            events = policy_view(rows, cutoff)["history"]
            return next((ev for ev in reversed(events)
                         if utc_time(ev["announced_at"]).astimezone(NY).date() <= day),
                        {"status": "MISSING"})
        except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError, RuntimeError):
            return {"status": "UNAVAILABLE"}

    (groups, error), fed, etf = await asyncio.gather(
        _read(client, "hy", start, cutoff), policy(), recorded(service, client, day, cutoff))
    points = {d: latest(rows, cutoff) for d, rows in groups.items()
              if d <= day and is_cash_session(d)}
    points = {d: p for d, p in points.items() if p}
    hy = credit({d: p[3] for d, p in points.items()})
    if points:
        last = max(points)
        hy.update(id=points[last][2], available_at=points[last][0].isoformat(),
                  stale=last < previous_cash_session(day))
    audit = await asyncio.to_thread(system_review, home(), day, cutoff)
    return {"etf": etf, "hy": hy, "hy_error": error, "policy": fed,
            "macro": macro_evidence(releases, cutoff), "system_risk": audit["state"], "system_review": audit}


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
    days = session_window(close, 300)
    async with httpx.AsyncClient(base_url=service.url, transport=service.transport,
                                 timeout=12, trust_env=False) as client:
        parts, extra = await asyncio.gather(asyncio.gather(*(
            _read(client, name, day if name == "quote" else days[-1],
                  min(cutoff, early) if name == "quote" else cutoff)
            for name in STREAMS)),
            context(service, client, day, cutoff))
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
    vol = []
    for d in days:
        v = latest(groups["vix"].get(d, ()), cutoff)
        if v:
            vol.append(v[3])
        elif vol:
            break
        if len(vol) >= 20:
            break
    flat = scenarios(dates, prices, day, current)
    stale = not dates or dates[-1] != day.isoformat()
    features = {k:dict(v) for k,v in extra["etf"].get("participation_history", {}).items()}
    for d in days:
        point = latest(groups["vix"].get(d, ()), cutoff)
        if point:
            features.setdefault(d.isoformat(), {})["vix"] = point[3]
    pullback = None if stale else recovery(dates, prices)
    if not stale:
        etf = extra["etf"]
        equal = next((r.get("rs20") for r in etf.get("rows", []) if r["symbol"] == "RSP"), None)
        features.setdefault(dates[-1], {}).update(
            sec50=etf.get("sec50"), ew20=equal, credit=extra["hy"].get("state") if not extra["hy"].get("stale") else None,
            high_pressure=(extra["system_risk"] == "CONFIRMED" or
                           (not extra["hy"].get("stale") and (extra["hy"].get("value") or 0) >= 7)),
            pullback=bool(pullback), rotation=bool(etf.get("entered") or etf.get("exited")))
    cycle = await asyncio.to_thread(replay, dates, prices, features)
    cycle["stale"] = stale
    report = dict(opportunities=opportunities(cycle, extra, prices, pullback, day.isoformat()),
                cycle=cycle, health=health(None, None, extra["etf"].get("sec50")),
                watches=watches(current, extra, stale), recovery=pullback,
                market=market(prices, current), volatility=volatility(vol) if vix else None,
                focus=highlights(current, changes, errors, stale), flat=flat, context=extra,
                mode="RESEARCH_ONLY", rules="R4.2.0-rc10", calendar_version=CALENDAR_VERSION,
                session=day.isoformat(), edition=edition, cutoff=cutoff.isoformat(),
                basis=dates[-1] if dates else None, daily_current=bool(dates and dates[-1] == day.isoformat()),
                quote=evidence(day, "quote", quote) if quote else None, vix=vix,
                close=observations[0] if observations else None, history=observations,
                price=current, changes=changes, errors=errors)
    extra["etf"].pop("participation_history", None)
    report["outlook"] = outlook(report)
    report["focus"] = report["outlook"]["focus"]
    from aegis.application.us_evidence import research
    from aegis.application.us_trial import home
    report["inquiries"] = await asyncio.to_thread(research, report, home(), cutoff)
    return report
