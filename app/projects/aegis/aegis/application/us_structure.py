"""One licensed input vintage, isolated from published observations."""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, DecimalException
from io import StringIO

from aegis.application.us_research import ETF_POOL
from aegis.domain.us_cash_calendar import previous_cash_session
from aegis.domain.us_etf_input import parse_csv
from aegis.domain.us_shadow import evaluate as shadow_paths
from aegis.domain.us_breakout import breakouts
from aegis.domain.us_price import direction, HORIZONS

SECTORS = ETF_POOL[4:]


def turnover(now, before):
    if now is None or before is None:
        return {"status": "UNKNOWN"}
    union = now | before
    if not union:
        return {"status": "EMPTY"}
    return dict(status="OK", intersection=len(now & before), union=len(union),
                pct=100 * len(now ^ before) / len(union))


def relative(series, symbol, n):
    target, spy = series[symbol], series["SPY"]
    if min(len(target), len(spy)) > n:
        return 100 * (target[-1]/target[-1-n] - spy[-1]/spy[-1-n])


def ranking(series):
    pairs = {k: (relative(series, k, 20), relative(series, k, 60)) for k in SECTORS}
    if any(None in pair for pair in pairs.values()):
        return {}
    def score(k):
        total = sum(1 + sum(p[i] > pairs[k][i] for p in pairs.values()) for i in (0, 1))
        return total, -pairs[k][1], k
    return {k: i for i, k in enumerate(sorted(pairs, key=score), 1)}


def participation(series, n, ago=0):
    if any(len(series[k]) < n+ago for k in SECTORS):
        return None
    return sum(series[k][-1-ago]*n > sum(series[k][-n-ago:len(series[k])-ago]) for k in SECTORS)


def analyze(text, source, license_id):
    import csv
    try:
        prices, version = parse_csv(StringIO(text.removeprefix("\ufeff")), source=source,
                                    license_id=license_id, as_of=datetime.now(timezone.utc))
        return structure(prices, version, source, license_id)
    except (DecimalException, OverflowError, csv.Error) as exc:
        raise ValueError("Invalid CSV, price or adjustment") from exc


def structure(prices, version, source, license_id):
    end = max(d for _, d in prices)
    start = min(d for _, d in prices)
    days = [end]
    while days[-1] > start:
        if len(days) >= 756:
            raise ValueError("Limit previews to 756 sessions")
        days.append(previous_cash_session(days[-1]))
    series = {k: [] for k in ETF_POOL}
    streak = defaultdict(list)
    outside = defaultdict(int)
    active, snapshots = set(), []
    support = {}
    initialized = False
    for day in reversed(days):
        for symbol, values in series.items():
            row = prices.get((symbol, day))
            if row is None or None in row[1:3]:
                values.clear()
                continue
            close, split, cash, _ = row
            if values:
                prev = prices[symbol, previous_cash_session(day)][0]
                value = values[-1] * split * (close + cash) / prev
            else:
                value = close
            if not Decimal("1e-50") <= value <= Decimal("1e50"):
                raise ValueError("Invalid total return scale")
            values.append(value)

        support[day] = participation(series, 50), relative(series, "RSP", 20)
        ranks = ranking(series)
        before = active.copy()
        if not ranks or any(len(series[k]) < 66 for k in SECTORS):
            snapshots.append(None)
            continue
        for k, rank in ranks.items():
            mid = direction(series[k], *HORIZONS[1])["direction"]
            candidate = (rank <= 3 and mid == "UP" and relative(series, k, 20) > 0
                         and relative(series, k, 60) > 0)
            streak[k].append(candidate)
            outside[k] = outside[k]+1 if rank > 5 else 0
            if len(streak[k]) >= 5 and candidate and sum(streak[k][-5:]) >= 3:
                active.add(k)
            if outside[k] >= 3 or mid == "DOWN":
                active.discard(k)
        ready = len(streak[SECTORS[0]]) >= 5
        snapshots.append(active.copy() if ready else None)
        first = not initialized
        initialized |= ready

    rows = []
    for k, values in series.items():
        row = prices.get((k, end))
        def rs(n):
            v = relative(series, k, n)
            return float(v) if v is not None else None
        rows.append(dict(symbol=k, count=len(values), close=float(row[0]) if row else None,
                         above20=20*values[-1] > sum(values[-20:]) if len(values)>=20 else None,
                         ma20_start=days[len(values)-20].isoformat() if len(values)>=20 else None,
                         above5=5*values[-1] > sum(values[-5:]) if len(values) >= 5 else None,
                         first20=(values[-1] > max(values[-21:-1]) and values[-2] <= max(values[-22:-2]))
                         if len(values) >= 22 else None,
                         breakout=breakouts(values, days[:len(values)][::-1], support),
                         daily_pct=float((values[-1]/values[-2]-1)*100) if len(values) >= 2 else None,
                         rs20=rs(20), rs60=rs(60), rank=ranks.get(k),
                         status="MISSING" if not row else "RAW_ONLY" if not values else "VERIFIED_ACTIONS",
                         medium=direction(values, *HORIZONS[1])["direction"],
                         long=direction(values, *HORIZONS[2])["direction"]))
    leaders = snapshots[-1]
    sec = participation(series, 50)
    past = participation(series, 50, 20)
    return dict(mode="PREVIEW_ONLY", session=end.isoformat(), source=source, license_id=license_id,
                participation_history={d.isoformat(): dict(sec50=sec, ew20=float(ew) if ew is not None else None)
                                       for d, (sec, ew) in support.items()},
                shadow=shadow_paths(series["SPY"], days[:len(series["SPY"])][::-1], support),
                version=version, rows=rows, sec50=sec, sec50_previous=participation(series, 50, 1),
                sec50_delta=sec-past if sec is not None and past is not None else None,
                sec200=participation(series, 200), leaders=sorted(leaders) if leaders is not None else None,
                entered=sorted(active-before) if leaders is not None and not first else [],
                exited=sorted(before-active) if leaders is not None and not first else [],
                turnover=turnover(leaders, snapshots[-6] if len(snapshots) >= 6 else None))


async def recorded(service, client, day, cutoff):
    """Resolve each ETF session to a single revision visible at the selected cutoff."""
    import asyncio
    from datetime import date, timedelta
    import httpx
    from aegis.domain.macro_release import utc_time
    from aegis.domain.us_cash_calendar import is_cash_session

    try:
        rows = await service._pages(client, "/api/v2/us-risk/observations", dict(
            metric="ETF_CLOSE", frequency="daily", start_date=(day-timedelta(days=440)).isoformat(),
            as_of=cutoff.isoformat(), limit=5000))
        selected = {}
        for row in rows:
            d = date.fromisoformat(row["observation_date"])
            symbol = row["provider_identity"]
            if (d > day or symbol not in ETF_POOL or row["metric"] != "ETF_CLOSE"
                    or row["source"] != "tiingo" or row["frequency"] != "daily"):
                continue
            when = max(utc_time(row["first_seen_at"]), utc_time(row["received_at"]))
            if when > cutoff:
                continue
            if not is_cash_session(d) or row["unit"] != "usd_per_share":
                raise ValueError("Session or unit mismatch")
            raw = row["raw_payload"]["source_row"]
            if raw["currency"] != "USD" or raw["price_type"] != "RAW_CLOSE":
                raise ValueError("Unexpected basis")
            stamp = when, row["observation_id"]
            key = symbol, d
            if key not in selected or stamp > selected[key][0]:
                p, q, cash = [Decimal(str(v)) for v in (row["value"], raw["splitFactor"], raw["divCash"])]
                if not all(v.is_finite() for v in (p, q, cash)) or min(p, q) <= 0 or cash < 0:
                    raise ValueError("Invalid observation")
                selected[key] = stamp, (p, q, cash, when)
        if not selected:
            return {"status": "MISSING"}
        newest = max(d for _, d in selected)
        if newest != day:
            return {"status": "STALE", "session": newest.isoformat()}
        prices = {k: v[1] for k, v in selected.items()}
        result = await asyncio.to_thread(structure, prices, "as-of", "tiingo", "personal")
        result.update(mode="OBSERVED", status="AVAILABLE", evidence={
            k: v[0][1] for (k, d), v in selected.items() if d == day})
        return result
    except (httpx.HTTPError, RuntimeError):
        return {"status": "UNAVAILABLE"}
    except (ValueError, KeyError, TypeError, DecimalException, OverflowError, AttributeError):
        return {"status": "INVALID"}
