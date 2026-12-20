"""Joint market and turn replay. Inputs must be the vintage visible at the cutoff."""
from datetime import date

from aegis.domain.us_cash_calendar import previous_cash_session
from aegis.domain.us_breadth import health
from aegis.domain.us_context import market
from aegis.domain.us_price import HORIZONS, direction
from aegis.domain.us_turns import Round, test, vote, streak


def window(rows, key, n, offset=0):
    seq = rows[len(rows)-offset-n:len(rows)-offset]
    values = [x.get(key) for x in seq]
    return values if len(values) == n and None not in values else []


def five(rows, key):
    if len(rows) >= 5:
        return vote([r[key] for r in rows[-5:]], 3, today=True)


def participation(rows):
    r = rows[-1]
    b, long, sec, ew = [r.get(k) for k in ("b50", "b200", "sec50", "ew20")]
    r["health"] = health(b, long, sec)
    past = window(rows, "b50", 20)
    r["rise"] = b-min(past) if past else None
    r["fall"] = max(past)-b if past else None
    r["plus"] = test(lambda v: b >= 35 and v >= 10, r["rise"])
    r["minus"] = test(lambda v: b <= 55 and v >= 10, r["fall"])
    for key in ("b50", "b200"):
        series = window(rows, key, 21)
        r["delta_"+key] = series[-1]-series[0] if series else None
    r["weak_bottom"] = test(lambda x: x < 40, b)
    r["weak_top"] = test(lambda x: x > 60, b)
    r["b5"] = test(lambda x, y: x >= 55 and y >= 6, b, sec)
    r["t5"] = test(lambda x, y: x <= 45 and y <= 5, b, sec)
    r["fifth_bottom"], r["fifth_top"] = five(rows, "b5"), five(rows, "t5")
    r["sixth_bottom"] = test(lambda x, y: x >= 55 and y >= 8, long, sec)
    r["sixth_top"] = test(lambda x, y: x <= 45 and y <= 3, long, sec)
    r["broad"] = test(lambda x, y, z: x >= 60 and y >= 55 and z >= 8, b, long, sec)
    r["narrow"] = test(lambda x, y: x < 50 and y <= -2, b, ew)
    r["weak"] = test(lambda x, y: x <= -10 and y <= -2, r["delta_b50"], ew)
    r["selling"] = test(lambda x, y: x >= 5 and x > 2*y, r.get("nl"), r.get("nh"))
    r["T3"] = five(rows, "weak")
    r["divergence"] = test(lambda x, y: x*y < 0 and min(abs(x), abs(y)) >= 10,
                           r["delta_b50"], r["delta_b200"])


def early(rows, bottom):
    r = rows[-1]
    i = len(rows)-1
    c, b = r["close"], r.get("b50")
    r["B1"] = vote([r.get("deep"), test(lambda v: v < 25, b)], 1)
    nl, nh = window(rows, "nl", 20, 1), window(rows, "nh", 20, 1)
    down = r["new_low"]
    a1 = test(lambda x, y: down and y >= 5 and x*10 <= y*7, r.get("nl"), max(nl, default=None))
    a2 = test(lambda x, y: x-y >= 10 and c <= rows[-6]["close"], b,
              rows[-6].get("b50") if i >= 5 else None)
    vol = window(rows, "vix", 20)
    p = i-bottom.extreme >= 3 if bottom else False
    r["A"] = vote([a1, a2], 1)
    r["V"] = max(vol) >= 30 and vol[-1]*5 <= max(vol)*4 if vol else None
    r["P"] = r["above5"] if p else False
    r["B2"] = vote([r["A"], r["V"], r["P"]], 2)
    r["B3"] = streak(rows, 2, lambda x: x["above5"]) if p else False
    crowd = vote([test(lambda v: v >= 75, b), test(lambda v: v >= 2, r.get("position_z"))], 1)
    r["T1"] = crowd if r["hot"] else r["hot"]
    r["T2"] = test(lambda x, y: y >= 5 and x*10 < y*7, r.get("nh"), max(nh, default=None)) if r["new_high"] else False


def labels(rows, active):
    r = rows[-1]
    up, down = r["medium"] == "UP", r["medium"] == "DOWN"
    hy = r.get("credit")
    b, t = active["B"], active["T"]
    def valid(item):
        return item and item.peak >= 4 and not item.ended
    weak = test(lambda x: x <= -10, r["delta_b50"])
    earnings = r.get("earnings")
    risk = vote([weak, earnings == "NEGATIVE" if earnings else None,
                 hy in ("CAUTION", "FROZEN") if hy in ("NORMAL", "CAUTION", "FROZEN") else None,
                 vote([r["T1"], test(lambda v: v >= 2, r.get("position_z"))], 1)], 2)
    selling = vote([v["selling"] for v in rows[-5:]], 3) if len(rows) >= 5 else None
    r["repair"] = down and test(lambda v: v >= 10, r["rise"])
    flags = [up and five(rows, "broad") and weak is False and earnings == "POSITIVE" and hy == "NORMAL",
             up and five(rows, "narrow"), up and risk, r["market"] == "RANGE" and r.get("rotation"),
             r["long"] == "UP" and r.get("pullback") and hy == "NORMAL" and not valid(t),
             down and r["weak_bottom"] and selling, down and b and r["B2"],
             r.get("high_pressure") or r.get("incident"),
             valid(b) and b.peak == 4 and b.before and not b.blocked,
             b and b.ended == "B6", up and r.get("jobs_risk"), down and r.get("economic_repair"),
             test(lambda pe, v: pe >= 90 and v < 20, r.get("pe_percentile"), r.get("vix")),
             (up or down) and test(lambda v: v >= 25, r.get("vix"))]
    return [f"R{i:02}" for i, value in enumerate(flags, 1) if value]


def facts(dates, values, i, extra):
    p = values[:i+1]
    c = p[-1]
    trends = [direction(p, *h) for h in HORIZONS]
    r = dict(extra, close=c, day=dates[i], market=market(p, dict(trends=trends)),
             above5=c*5 > sum(p[-5:]) if i >= 4 else None,
             hot=c*20000 >= 115*sum(p[-200:]) if i >= 199 else None,
             deep=c*100 <= 90*max(p[-63:]) if i >= 62 else None)
    r["short"], r["medium"], r["long"] = [t["direction"] for t in trends]
    for name, fn in (("low", min), ("high", max)):
        for n in (10, 20):
            r[name+str(n)] = fn(p[-n-1:-1]) if i >= n else None
    r["new_high"] = i >= 20 and c > r["high20"]
    r["new_low"] = i >= 20 and c < r["low20"]
    r["first10"] = i >= 11 and c < r["low10"] and p[-2] >= min(p[-12:-2])
    r["drop"] = i > 0 and c*100 <= 97*p[-2]
    r["alerts"] = [code for code, on in (
        ("L10", r["first10"]), ("L20", i >= 21 and r["new_low"] and p[-2] >= min(p[-22:-2])),
        ("DROP", r["drop"]), ("H20", i >= 21 and r["new_high"] and p[-2] <= max(p[-22:-2])),
        ("SURGE", i > 0 and c*100 >= 103*p[-2])) if on]
    return r


def replay(days, prices, features=None):
    if not prices:
        return {"status": "MISSING", "events": [], "history": []}
    sessions = list(map(date.fromisoformat, days))
    if len(days) != len(prices) or any(previous_cash_session(y) != x for x, y in zip(sessions, sessions[1:])):
        return {"status": "GAP", "events": [], "history": []}
    rows, history, events = [], [], []
    active = {"B": None, "T": None}
    last_open, retired = {}, {}
    durations = {}
    for i, day in enumerate(days):
        r = facts(days, prices, i, (features or {}).get(day, {}))
        rows.append(r)
        participation(rows)
        for key in ("market", "short", "medium", "long"):
            durations[key] = durations[key]+1 if i and rows[-2][key] == r[key] else 1
        opening = {
            "B": ((i >= 62 and 100*r["close"] <= 95*max(prices[i-62:i+1]))
                  or (r["new_low"] and any(p["medium"] == "DOWN" for p in rows[-11:-1]))
                  or r["drop"]),
            "T": (any(p["medium"] == "UP" for p in rows[-41:-1]) or r["first10"]
                  or r["new_high"] or r["new_low"] or r["drop"])}
        start = len(events)
        for side, bottom in (("B", True), ("T", False)):
            new = r["new_low" if bottom else "new_high"]
            after_failure = retired.get(side) == side+"F"
            if active[side] is None and (after_failure or (opening[side] and
                    (side not in retired or not last_open[side] or new))):
                index = i if bottom else max(range(max(0, i-19), i+1), key=prices.__getitem__)
                if after_failure and ((prices[i-1] <= prices[index]) if bottom else (prices[i-1] >= prices[index])):
                    index = i-1
                active[side] = Round(bottom, i, prices[index], index)
                events.append(dict(kind="OPEN", round=side+day, day=day, anchor=float(prices[index])))
            item = active[side]
            if item:
                direct = (i >= 10 and prices[i] > r["high10"]) if bottom else r["first10"]
                events.extend(item.update(rows, days, opening[side], direct))
        last_open = opening
        early(rows, active["B"])
        tags = labels(rows, active)
        snapshot = dict(day=day, market=r["market"], tags=tags, duration=durations.copy(),
                        short=r["short"], medium=r["medium"], long=r["long"], alerts=r["alerts"],
                        turns={}, health=r["health"], repair=r["repair"], divergence=r["divergence"],
                        evidence={k: r.get(k) for k in ("b50", "b200", "sec50", "ew20", "delta_b50",
                            "delta_b200", "plus", "minus", "rise", "fall", "A", "V", "P")})
        for side, item in active.items():
            warnings = {side+str(n): r[side+str(n)] for n in (1, 2, 3)}
            if item:
                for code, value in warnings.items():
                    if value and (i == item.opened or not rows[-2].get(code)):
                        events.append(dict(day=day, round=side+days[item.opened], kind=code))
                view = item.view(days, i)
                view["warnings"] = warnings
                snapshot["turns"][side] = view
                if item.ended:
                    retired[side] = item.ended
                    active[side] = None
            else:
                snapshot["turns"][side] = None
        snapshot["events"] = [e["kind"] for e in events[start:]]
        history.append(snapshot)
    return dict(status="REPLAY", first=days[0], latest=history[-1], history=history[-60:], events=events)
