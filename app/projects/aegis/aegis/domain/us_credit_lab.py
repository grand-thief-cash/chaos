"""Offline credit ablation. All arms share the same calendar, evidence and execution."""
from math import isfinite
from aegis.domain.us_cash_calendar import previous_cash_session
from aegis.domain.us_unit import simulate

ARMS = ("A", "B", "C", "D")


def eligible(row):
    state = row["state"]
    if (not row.get("current") or state not in ("FROZEN", "CAUTION", "NORMAL")
            or type(row.get("system_clear")) is not bool or type(row.get("candidate")) is not bool
            or type(row.get("up")) is not bool or type(row.get("exit")) is not bool
            or type(row.get("relief")) is not bool or type(row.get("participation")) is not bool
            or row.get("delta_bp") is None or not isfinite(row["delta_bp"])):
        return None
    gate = row["system_clear"] and row["candidate"] and not row["exit"]
    normal = state == "NORMAL"
    return dict(A=gate, B=gate and normal,
                C=gate and (normal or (state == "CAUTION" and row["up"] and row["participation"])),
                D=gate and (normal or (state == "FROZEN" and row["relief"]
                                       and row["delta_bp"] <= 0 and row["up"])))


def compare(rows, bp):
    if len(rows) < 2:
        return {"status": "INSUFFICIENT"}
    steps = {key: [] for key in ARMS}
    blocked = {key: [] for key in ARMS}
    for i, (row, after) in enumerate(zip(rows, rows[1:])):
        day, due = row["day"], after["day"]
        opening = eligible(row)
        if (opening is None or previous_cash_session(due) != day or row["rules"] != after["rules"]
                or after.get("quote") is None):
            return dict(status="INSUFFICIENT", gap=day.isoformat())
        for key, passed in opening.items():
            if opening["A"] and not passed:
                blocked[key].append(i)
            action = "EXIT" if row["exit"] else "BUY" if passed else "HOLD"
            steps[key].append(dict(signal=day.isoformat(), session=due.isoformat(),
                                   action=action, quote=after["quote"]))
    results = {}
    for arm in ARMS:
        path = simulate(steps[arm], bp, clock="NEXT_CLOSE")
        path["excluded_days"] = len(blocked[arm])
        results[arm] = path
    for path in results.values():
        path["difference"] = path["nav"]-results["B"]["nav"]
    return dict(status="OFFLINE_ONLY", bp=bp, paths=results, periods=len(rows)-1,
                pressure_days=sum(r["state"] != "NORMAL" for r in rows[:-1]))


def example():
    """A synthetic, independent regression fixture, with explicit system review."""
    from datetime import date
    days = [date(2026, 12, 18)]
    for _ in range(11):
        days.append(previous_cash_session(days[-1]))
    quotes = (100, 98, 99, 105, 106, 104, 100, 98, 96, 100, 99, 101)
    rows = []
    for i, day in enumerate(reversed(days)):
        rows.append(dict(day=day, rules="lab-v1", state="FROZEN" if i<3 else "CAUTION" if i<8 else "NORMAL",
                         current=True, up=True, candidate=i not in (4, 8), exit=i in (4, 8),
                         system_clear=i!=0, relief=i>=2, delta_bp=-5, participation=i>=5, quote=quotes[i]))
    return dict(mode="SIMULATED", studies=[compare(rows, bp) for bp in (2, 5, 10, 20)])
