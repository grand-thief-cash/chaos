"""Isolated research capital. Execution input is the next eligible quote, never the trigger."""
from decimal import Decimal

ONE = Decimal(1)
ZERO = Decimal(0)


def simulate(steps, bp, *, full=False, clock="NEXT_OPEN", trace=False):
    if clock not in ("NEXT_OPEN", "NEXT_CLOSE") or bp < 0 or bp >= 10000:
        raise ValueError("Invalid execution setting")
    rate = Decimal(bp)/10000
    cash, shares, peak, worst, costs, turnover = ONE, ZERO, ONE, ZERO, ZERO, ZERO
    events = []
    last = None
    exposure = []
    curve = []
    for step in steps:
        price = step.get("quote")
        action = step["action"]
        when = step["session"]
        if step["signal"] >= when or (last and step["signal"] < last):
            raise ValueError("Overlapping execution")
        last = when
        if action not in ("BUY", "ADD", "REDUCE", "EXIT", "HOLD"):
            raise ValueError("Unknown action")
        if price is None:
            return dict(status="MISSING_QUOTE", session=when, nav=None, events=events)
        price = Decimal(str(price))
        if not price.is_finite() or price <= 0:
            raise ValueError("Invalid quote")
        delta = ZERO
        if step.get("cancelled"):
            events.append(dict(action=action, session=when, signal=step["signal"], status="CANCELLED"))
        elif action == "BUY" and not shares:
            delta = cash/(price*(1+rate)) if full else cash/(price*2)
        elif action == "ADD" and shares and not full and cash > 0:
            delta = cash/(price*(1+rate))
        elif action == "EXIT":
            delta = -shares
        elif action == "REDUCE":
            delta = -shares/2
        if delta:
            fee = abs(delta)*price*rate
            turnover += abs(delta)*price
            costs += fee
            cash -= delta*price+fee
            cash = max(cash, ZERO)
            shares += delta
            events.append(dict(signal=step["signal"], session=when, action=action,
                               status="FILLED", fee=float(fee), shares=float(shares)))
        nav = cash+shares*price
        peak = max(nav, peak)
        worst = min(worst, nav/peak-1)
        if trace:
            curve.append(float(nav))
        exposure.append(shares*price/nav)
    if not exposure:
        return dict(status="INSUFFICIENT", nav=None)
    return dict(**({"curve": curve} if trace else {}), status="RESEARCH_ONLY", clock=clock, bp=bp, full=full, nav=float(nav),
                costs=float(costs), turnover=float(turnover), max_drawdown_pct=float(worst*100),
                exposure_pct=float(sum(exposure)*100/len(exposure)), events=events)


def baseline(steps, bp):
    """SPY trend + ETF participation watch. No account, credit or breadth approval implied."""
    output = []
    for full in (False, True):
        result = simulate(steps, bp, full=full, clock="NEXT_CLOSE")
        result["fills"] = len(result.pop("events"))
        output.append(result)
    return output
