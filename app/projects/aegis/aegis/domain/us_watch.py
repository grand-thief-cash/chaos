"""Observable market facts only. No substitution for constituents or account decisions."""
from aegis.domain.us_price import HORIZONS, direction


def drawdown_band(high, close):
    decline = (high-close)*100
    if decline < 3*high:
        return "NONE"
    if decline < 5*high:
        return "SHALLOW"
    if decline < 12*high:
        return "REGULAR"
    return "OUTSIDE"


def recovery(dates, prices):
    active = last_peak = None
    armed = True
    for i in range(233, len(prices)):
        values = prices[:i+1]
        high = max(values[-63:])
        band = drawdown_band(high, prices[i])
        peak = i-values[-63:][::-1].index(high)
        if band in ("NONE", "OUTSIDE") or last_peak != peak:
            armed = True
        if not active and (not armed or band not in ("SHALLOW", "REGULAR")):
            continue
        eligible = (direction(values, *HORIZONS[2])["direction"] == "UP"
                    and direction(values, *HORIZONS[1])["direction"] != "DOWN")
        if not active and eligible:
            low = min(range(peak+1, i+1), key=prices.__getitem__)
            active = dict(start=dates[i], peak=dates[peak], high=float(high), band=band)
            last_peak, opened, armed = peak, i, False
        if not active:
            continue
        if (not eligible or i-opened > 20 or prices[i]*100 <= 88*prices[last_peak]):
            active = None
            continue
        if prices[i] < prices[low]:
            low = i
        recovered = i-low >= 2 and all(prices[j]*5 > sum(prices[j-4:j+1]) for j in (i-1, i))
        active.update(low=float(prices[low]), low_day=dates[low], elapsed=i-opened,
                      state="RECOVERED" if recovered else "WATCH")
        if recovered and i < len(prices)-1:
            active = None
    return active


def watches(price, context, stale):
    if stale:
        return {"status": "STALE", "quantity": None}
    etf = context.get("etf", {})
    rows = {r["symbol"]: r for r in etf.get("rows", ())}
    sec, delta = etf.get("sec50"), etf.get("sec50_delta")
    ew = rows.get("RSP", {}).get("rs20")
    medium = price["trends"][1]["direction"]
    spy = rows.get("SPY", {}).get("medium", "UNKNOWN")
    supported = None
    if sec is not None and ew is not None and spy != "UNKNOWN":
        supported = spy == "UP" and sec >= 8 and ew > -2
    pressure = None if delta is None or ew is None else delta <= -2 and ew <= -2
    defensive = bool(price["alerts"] or (price["breakdown"] and price["breakdown"]["state"] != "FAILED"))
    return dict(status="RESEARCH_ONLY", quantity=None, sector_count=sec, equal_weight=ew,
                trend=None if medium == "UNKNOWN" else medium == "UP", trend_etf=supported,
                defense=defensive, defense_etf=pressure, constituent="UNKNOWN",
                credit=context.get("hy", {}).get("state", "UNKNOWN"))
