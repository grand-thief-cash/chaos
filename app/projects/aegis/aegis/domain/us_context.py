"""Daily evidence, independent of any portfolio or model output."""
from decimal import Decimal
from datetime import timedelta

from aegis.domain.us_cash_calendar import is_cash_session, previous_cash_session
from aegis.domain.us_price import indicators


def market(prices, price):
    short, medium, _ = [t["direction"] for t in price["trends"]]
    if medium == "UNKNOWN":
        return "UNKNOWN"
    if medium == "UP":
        return "PULLBACK" if short == "DOWN" else "UP"
    if medium == "DOWN":
        return "REBOUND" if short == "UP" else "DOWN"
    if len(prices) >= 110:
        prior = crossings = 0
        for i in range(50, len(prices)+1):
            diff = prices[i-1]*50 - sum(prices[i-50:i])
            if diff:
                if i > len(prices)-60 and prior*diff < 0:
                    crossings += 1
                prior = diff
        if (crossings >= 4 and abs(prices[-1]-prices[-61])*20 < prices[-61]
                and 100*max(prices[-60:]) <= 115*min(prices[-60:])):
            return "RANGE"
    return "TRANSITION"


def scenarios(dates, prices, day, current):
    if not prices or dates[-1] != day.isoformat():
        return None
    tomorrow = day + timedelta(days=1)
    while not is_cash_session(tomorrow):
        tomorrow += timedelta(days=1)
    values = prices + [prices[-1]]
    flat = indicators(dates+[tomorrow.isoformat()], values)
    return dict(session=tomorrow.isoformat(), market=market(values, flat),
                directions=[t["direction"] for t in flat["trends"]],
                leaving=[dates[-n] if len(dates) >= n else None for n in (20, 50, 200)],
                breakout=flat["breakout"], breakdown=flat["breakdown"],
                h10=flat["h10"], l10=flat["l10"], d63=flat["d63"])


def credit(points):
    # Input contains at most one visible revision per distinct observation day.
    known = frozen = False
    clear = 0
    relief = 0
    prior_day = None
    p = []
    result = dict(state="UNKNOWN", progress=0, count=0)
    for day, level in sorted(points.items()):
        if prior_day is not None and prior_day != previous_cash_session(day):
            p.clear()
            relief = 0
            clear = 0
            known = frozen
        prior_day = day
        p.append(level)
        gap = (max(p[-20:])-level)*100 if len(p)>=20 else None
        relief = min(5, relief+1) if gap is not None and gap>=50 else 0
        delta = (level-p[-21])*100 if len(p) >= 21 else None
        if level >= 7 or (delta is not None and (delta >= 100 or (level >= Decimal("5.5") and delta >= 50))):
            known = frozen = True
            clear = 0
        elif delta is not None:
            clear = min(5, clear+1) if level < 6 and delta <= 0 else 0
            if clear == 5:
                known, frozen = True, False
        state = "FROZEN" if frozen else "UNKNOWN" if not known else (
            "CAUTION" if level >= Decimal("5.5") or delta >= 50 else "NORMAL")
        result = dict(state=state, relief=relief==5 if len(p)>=24 else None, relief_days=relief,
                      peak_gap_bp=float(gap) if gap is not None else None, progress=clear, session=day.isoformat(), count=len(p),
                      value=float(level), delta_bp=float(delta) if delta is not None else None)
    return result


def volatility(values):
    if not values:
        return None
    latest = values[0]
    return dict(level="EXTREME" if latest >= 30 else "HIGH" if latest >= 25 else
                "ELEVATED" if latest >= 20 else "NORMAL",
                change5=float(latest-values[5]) if len(values) >= 6 else None,
                from_peak_pct=float(100*(1-latest/max(values[:20]))) if len(values) >= 20 else None)


def highlights(price, changes, errors, stale):
    notes = []
    if errors:
        notes.append("FEED")
    if stale:
        notes.append("STALE")
        return notes
    for name in ("breakdown", "breakout"):
        event = price[name]
        if event and event["state"] == "FAILED":
            notes.append(name.upper()+"_FAILED")
    if changes:
        notes.append("DIRECTION")
    for name in ("breakdown", "breakout"):
        event = price[name]
        if event and event["day"] == 3 and event["state"] == "HELD":
            notes.append(name.upper()+"_HELD")
    if price.get("alerts"):
        notes.append("SUPPORT")
    if price["breakout"] and price["breakout"]["day"] == 1:
        notes.append("BREAKOUT")
    return notes[:3]
