"""R4.2.0-rc1 price facts. Inputs are positive, consecutive Decimal closes, oldest first."""

from math import log, sqrt
from statistics import stdev

HORIZONS = ((20, 5, 5, 3), (50, 10, 7, 5), (200, 20, 15, 10))


def direction(prices, n, lag, window, required):
    def mean(end, length):
        return sum(prices[end-length:end]) / length

    end = len(prices)
    missing = max(0, n + lag + window - 1 - end)
    ma = mean(end, n) if end >= n else None
    prior = mean(end-lag, n) if end >= n + lag else None
    result = dict(period=n, window=window, required=required, missing=missing,
                  direction="UNKNOWN", ma=float(ma) if ma else None,
                  slope_pct=float(100 * (ma / prior - 1)) if prior else None)
    if missing:
        return result

    def sign(i):
        current, past = mean(i, n), mean(i-lag, n)
        close = prices[i-1]
        if close > current > past and (n != 200 or mean(i, 50) > current):
            return 1
        if close < current < past and (n != 200 or mean(i, 50) < current):
            return -1
        return 0

    signs = [sign(i) for i in range(end-window+1, end+1)]
    today = signs[-1]
    confirmed = today and signs.count(today) >= required
    return {**result, "up": signs.count(1), "down": signs.count(-1),
            "direction": ("UP" if today > 0 else "DOWN") if confirmed else "TRANSITION"}


def line_test(dates, prices, above):
    """Track the frozen ten-session boundary. No breadth or portfolio inference."""
    extreme = max if above else min
    outside = (lambda x, k: x > k) if above else (lambda x, k: x < k)
    active = event = None
    for i in range(10, len(prices)):
        line = extreme(prices[i-10:i])
        first = outside(prices[i], line) and (above or (
            i >= 11 and not outside(prices[i-1], extreme(prices[i-11:i-1]))))
        event = None
        if active is None and first:
            active = i, line
        if active is None:
            continue
        start, frozen = active
        count = i - start + 1
        held = outside(prices[i], frozen)
        state = "FAILED" if not held else "WATCH" if count < 3 else "HELD"
        event = dict(start=dates[start], line=float(frozen), day=count, state=state)
        if not held or count == (3 if above else 7):
            active = None
    return event


def momentum(current, previous):
    if current is None or previous is None:
        return "UNKNOWN"
    if current == 0:
        return "FLAT"
    if previous == 0:
        return "POSITIVE" if current > 0 else "NEGATIVE"
    if current == previous:
        return "UNCHANGED"
    if current * previous < 0:
        return "TURNED_POSITIVE" if current > 0 else "TURNED_NEGATIVE"
    if current > 0:
        return "UP_FASTER" if current > previous else "UP_SLOWER"
    return "DOWN_FASTER" if current < previous else "DOWN_SLOWER"


def indicators(dates, prices):
    size = len(prices)
    def change(length, offset=0):
        if size > length + offset:
            return 100 * (prices[-1-offset] / prices[-1-offset-length] - 1)

    v, u = change(20), change(20, 20)
    values = dict(r1=change(1), r20=v, previous_r20=u, r60=change(60),
                  delta_pp=v-u if u is not None else None,
                  d63=100 * (1-prices[-1]/max(prices[-63:])) if size >= 63 else None,
                  h10=max(prices[-11:-1]) if size > 10 else None,
                  l10=min(prices[-11:-1]) if size > 10 else None,
                  l20=min(prices[-21:-1]) if size > 20 else None)
    alerts = []
    for n in (10, 20):
        if (size >= n+2 and prices[-1] < min(prices[-n-1:-1])
                and prices[-2] >= min(prices[-n-2:-2])):
            alerts.append("L"+str(n))
    if size >= 2 and 100*prices[-1] <= 97*prices[-2]:
        alerts.append("DROP")
    strength = None
    if size >= 273:
        strength = 100 * sum(abs(change(20, i)) <= abs(v) for i in range(1, 253)) / 252
    rv20 = None
    if size >= 21:
        rv20 = 100*sqrt(252)*stdev(log(prices[i]/prices[i-1]) for i in range(-20, 0))
    return dict(rv20=rv20, alerts=alerts, strength=strength, count=size, momentum=momentum(v, u), trends=[direction(prices, *h) for h in HORIZONS],
                breakout=line_test(dates, prices, True), breakdown=line_test(dates, prices, False),
                **{k: float(v) if v is not None else None for k, v in values.items()})
