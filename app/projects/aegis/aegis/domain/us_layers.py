"""Independent price (P) and ETF (E) evidence. Never substitutes for breadth."""
from aegis.domain.us_turns import vote


def both(*args):
    return vote(list(args), len(args))


def support(value, condition):
    return condition(value) if value is not None and value != "UNKNOWN" else None


def layer_rows(cycle, etf, row, day, recovery):
    if (row["status"] != "VERIFIED_ACTIONS" or etf.get("session") != day
            or row["count"] < 2):
        return []
    view = {} if cycle.get("stale") else cycle.get("latest") or {}
    medium = view.get("medium")
    target = row["medium"]
    up = support(target, lambda x: x == "UP")
    sec = etf.get("sec50")
    equal = next((r.get("rs20") for r in etf["rows"] if r["symbol"] == "RSP"), None)
    ew = support(equal, lambda v: v > -2)
    prior = etf.get("participation_history", {})
    days = sorted(d for d in prior if d <= day)
    counts = [prior[d]["sec50"] for d in days]
    six = support(sec, lambda v: v >= 6)
    own = row["symbol"]
    leaders = etf.get("leaders")
    result = []

    def add(strategy, price, extra):
        result.append(dict(strategy=strategy, price=price, etf=None if price is None else both(price, extra),
                           countertrend=strategy == "SECTOR" and medium == "DOWN"))

    add("TREND", support(medium, lambda v: v == "UP"), both(up, support(sec, lambda v: v >= 8), ew))
    pull = bool(recovery and recovery["state"] == "RECOVERED") if view else None
    rising = None if sec is None or len(counts) < 6 else support(counts[-6], lambda x: sec >= x)
    add("PULLBACK", pull, both(row.get("held20"), support(target, lambda x: x != "DOWN"), six, rising))
    third = any(e["price_date"] == day for e in row.get("breakout", {}).get("events", []))
    add("BREAKOUT", third if row["count"] >= 63 else None, both(up, six, ew))
    if own.startswith("XL"):
        add("SECTOR", up, own in leaders if leaders is not None else None)
    b = view.get("turns", {}).get("B")
    attempts = b["attempts"] if b and not b["ended"] else []
    held = [a for a in attempts if a["formed"] and a["remaining"] is not None and a["remaining"] >= 0]
    improving = (sec >= min(counts[-20:])+2 if sec is not None and len(counts) >= 20
                 and None not in counts[-20:] else None)
    reversal = False if view else None
    if b and not b["ended"]:
        # Eligible price paths survive through d+4, even when the breadth gate expires tonight.
        round_id = "B"+b["start"]
        formed = [a["formed"] for a in held]
        for e in cycle["events"]:
            if e["day"] == day and e["round"] == round_id and e["kind"] in ("NO_BREADTH", "WINDOW_END"):
                formed.append(e["path"]["formed"])
        if b["confirmed"] == day:
            reversal = b["previous"]
        elif formed:
            dates = [r["day"] for r in cycle["history"]]
            i = dates.index(min(formed))
            before = [item["medium"] for item in cycle["history"][max(i-40, 0):i]]
            reversal = True if "DOWN" in before else (False if len(before)==40 and "UNKNOWN" not in before else None)
    add("REVERSAL", reversal, improving)
    narrowing = support(etf.get("sec50_delta"), lambda delta: delta <= -2)
    alerts = view.get("alerts", [])
    add("DEFENSE", bool(set(alerts) & {"L10", "L20", "DROP"}) if view else None, both(narrowing, support(equal, lambda v: v <= -2)))
    return result
