"""Exploratory price comparisons for the exact PRD 4.2 Appendix B interval."""
from datetime import date, datetime, timezone

import httpx

from aegis.application.us_price_report import latest
from aegis.application.us_research import _read
from aegis.domain.us_cash_calendar import previous_cash_session
from aegis.domain.us_quality import evaluation

START = date(2016, 12, 19)
FIRST = date(2017, 2, 7)
END = date(2026, 12, 15)


def compare(prices):
    if (not prices or prices[0][0] != START or prices[-1][0] != END or
            any(previous_cash_session(b[0]) != a[0] for a, b in zip(prices, prices[1:])) or
            any(p <= 0 or p*100 != int(p*100) for _, p in prices)):
        raise ValueError("Missing or invalid benchmark sessions")
    days = [d.isoformat() for d, _ in prices]
    x = [int(p*100) for _, p in prices]
    start = days.index(FIRST.isoformat())
    if len(x)-start != 2478:
        raise ValueError("Unexpected calendar")
    last, rallies, breaks = -1000, [], []
    for i in range(start+84, len(x)):
        b = i-2
        if i-last <= 60 or min(x[b:i+1]) <= max(x[b-10:b]):
            continue
        if not any(100*x[j] <= 92*max(x[j-62:j+1]) for j in range(b-20, b)):
            continue
        last = i
        low = min(x[b-40:b])
        breach = None if i+60 >= len(x) else next(
            (days[j] for j in range(i+1, i+61) if x[j] < low), "HELD")
        rallies.append(dict(session=days[i], low=low/100, close=x[i]/100, breach=breach,
                            returns={str(n): 100*(x[i+n]-x[i])/x[i] if i+n < len(x) else None
                                     for n in (20, 60)}))

    def first(i, n):
        return x[i] < min(x[i-n:i]) and x[i-1] >= min(x[i-n-1:i-1])

    def old(i):
        return first(i, 20) or 100*x[i] <= 97*x[i-1]

    for i in range(start, len(x)-2):
        prior, short = old(i), first(i, 10)
        if not (prior or short):
            continue
        extra = short and not prior
        breaks.append(dict(session=days[i], prior=prior, short=short, extra=extra,
                           held=max(x[i+1:i+3]) < min(x[i-10:i]) if extra else None,
                           lead=next((j for j in (1, 2) if old(i+j)), 0) if extra else None))
    counts = {k: sum(bool(r[k]) for r in breaks) for k in ("prior", "short", "extra", "held", "lead")}
    return dict(start=days[start], end=days[-1], evaluated=len(x)-start-2, rallies=rallies,
                breaks=breaks, quality=evaluation(days[start:], x[start:], breaks), counts=counts, mode="REVISED_PRICE_EXPERIMENT")


async def benchmark(service):
    at = datetime.now(timezone.utc)
    async with httpx.AsyncClient(base_url=service.url, transport=service.transport,
                                 trust_env=False, timeout=15) as client:
        rows, error = await _read(client, "spx", START, at)
    if error:
        raise RuntimeError(error)
    prices = [(day, latest(rows[day], at)[3]) for day in sorted(rows) if START <= day <= END]
    return {**compare(prices), "as_of": at.isoformat(), "source": "fred/SP500"}
