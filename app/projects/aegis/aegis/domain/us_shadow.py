"""Exploratory, single-ETF total-return replay. No positions or account input."""
from decimal import Decimal
from math import prod

from aegis.domain.us_unit import baseline
from aegis.domain.us_price import HORIZONS, direction

ONE = Decimal(1)
ZERO = Decimal(0)
BPS = (2, 5, 10, 20)


def compound(values):
    return prod((1+v for v in values), start=ONE)-1


def capture(pairs, positive):
    subset = [(p, b) for p, b in pairs if (b > 0 if positive else b < 0)]
    p = compound(x for x, _ in subset)
    b = compound(x for _, x in subset)
    return dict(days=len(subset), strategy_pct=float(100*p) if subset else None,
                benchmark_pct=float(100*b) if subset else None,
                ratio_pct=float(100*p/b) if b else None)


def path(samples, bp, omit=None):
    """A close decision is filled at the following close, after that day's return."""
    fee = Decimal(bp)/10000
    invested = False
    equity = peak = ONE
    worst = ZERO
    pairs, idle = [], []
    changes = 0
    for observed, trend, blocks in samples:
        gross = observed if invested else ZERO
        if not invested:
            idle.append(observed)
        target = trend and not blocks.difference({omit})
        change = target != invested
        realized = (1+gross)*(1-fee if change else ONE)-1
        equity *= 1+realized
        peak = max(peak, equity)
        worst = min(worst, equity/peak-1)
        changes += int(change)
        invested = target
        pairs.append((realized, observed))
    return dict(nav=equity*100, max_drawdown_pct=float(worst*100), changes=changes,
                up=capture(pairs, True), down=capture(pairs, False),
                idle_days=len(idle), idle_pct=float(compound(idle)*100) if idle else None)


def compare(samples, bp):
    actual = path(samples, bp)
    output = dict(actual, bp=bp, nav=float(actual["nav"]), comparisons=[])
    for flag in ("participation", "equal_weight"):
        alternative = path(samples, bp, omit=flag)
        difference = alternative["nav"]-actual["nav"]
        output["comparisons"].append(dict(omitted=flag, nav=float(alternative["nav"]),
                                          difference=float(difference),
                                          drawdown_pct=alternative["max_drawdown_pct"],
                                          blocked=sum(t and flag in flags for _, t, flags in samples)))
    return output


def evaluate(values, dates, support):
    # Only the latest uninterrupted comparable stretch is eligible. The D+1
    # close is used solely for valuation and execution, never for the D signal.
    samples, steps = [], []
    for i in range(len(values)-2, 64, -1):
        sec, ew = support[dates[i]]
        if sec is None or ew is None:
            break
        trend = direction(values[:i+1], *HORIZONS[1])["direction"]
        if trend == "UNKNOWN":
            break
        flags = set()
        if sec < 8:
            flags.add("participation")
        if ew <= -2:
            flags.add("equal_weight")
        action = "EXIT" if trend == "DOWN" else "BUY" if trend == "UP" and not flags else "HOLD"
        steps.append(dict(signal=dates[i], session=dates[i+1], quote=values[i+1], action=action))
        samples.append((values[i+1]/values[i]-1, trend == "UP", flags))
    if not samples:
        return dict(status="INSUFFICIENT")
    samples.reverse()
    steps.reverse()
    return dict(status="EXPLORATORY", start=dates[-1-len(samples)].isoformat(),
                end=dates[-1].isoformat(), periods=len(samples),
                benchmark_nav=float(100*(1+compound(r for r, _, _ in samples))),
                costs=[dict(compare(samples, cost), unit=baseline(steps, cost)) for cost in BPS])
