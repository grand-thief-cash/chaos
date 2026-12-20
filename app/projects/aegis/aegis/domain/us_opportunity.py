"""Comparable research decisions. Market qualification, holdings and limits are independent."""
from decimal import Decimal

from aegis.domain.us_layers import layer_rows

PRIORITY = ("CORE", "TREND", "PULLBACK", "BREAKOUT", "REVERSAL", "RANGE", "SECTOR")


def check(value, predicate):
    return None if value is None or value == "UNKNOWN" else predicate(value)


def threshold(value, minimum):
    return check(value, lambda v: v >= minimum)


def either(left, right):
    if left is True or right is True:
        return True
    return None if left is None or right is None else False


def applicable(conditions):
    missing = [k for k, v in conditions.items() if v is None]
    short = [k for k, v in conditions.items() if v is False]
    state = "UNKNOWN" if missing else "MET" if not short else "NEAR" if len(short) == 1 else "WATCH"
    return dict(state=state, missing=missing, unmet=short, met=[k for k, v in conditions.items() if v is True])


def budget(limits, risk_per_unit):
    keys = ("portfolio", "sector", "direction", "single", "overlap")
    if not limits or risk_per_unit is None or risk_per_unit <= 0 or any(limits.get(k) is None for k in keys):
        return None
    remaining = max(0, min(limits[k] for k in keys))
    return int(Decimal(str(remaining)) // Decimal(str(risk_per_unit)))


def assess(m, target, account=None):
    """One target, one close. Account is optional and always simulated."""
    account = account or {}
    b, sec, eq = m.get("b50"), m.get("sec50"), m.get("ew20")
    interim = m.get("medium")
    up = check(interim, lambda v: v == "UP")
    own = check(target.get("medium"), lambda v: v == "UP")
    not_down = check(target.get("medium"), lambda v: v != "DOWN")
    t3_clear = check(m.get("T3"), lambda v: v is False)
    above55 = threshold(b, 55)
    buy = dict(market_up=up, target_up=own, breadth55=above55, t3_clear=t3_clear)
    trend = dict(buy)
    owned = account.get("holdings", {})
    if owned.get("TREND"):
        trend.update(ten_sessions=threshold(target.get("age"), 10),
                     new_high=target.get("first20"),
                     breadth_gain=either(threshold(b,60), threshold(m.get("delta_b50"),10)),
                     credit_easing=check(m.get("hy_delta"), lambda x: x <= 0))
    strong, repaired = None, None
    if all(m.get(k) is not None for k in ("low_b50", "b50", "b200")):
        strong = m["low_b50"] >= 55 and b >= 60 and m["b200"] >= 50
        repaired = b >= 45 and b-m["low_b50"] >= 5 and m["b200"] >= 40
    conditions = dict(
        CORE=dict(rebalance=account.get("core_underweight"), review_due=account.get("core_due")),
        TREND=trend,
        PULLBACK=dict(price_recovery=m.get("recovered"), target_floor=target.get("held20"),
                      not_down=not_down, participation=either(strong,repaired)),
        BREAKOUT=dict(market_support=either(up, m.get("range_breakout")), third_day=target.get("third"),
                      target_up=own, breadth55=above55, sectors6=threshold(sec, 6), t3_clear=t3_clear),
        REVERSAL=dict(bottom=m.get("bottom_entry"), prior_decline=m.get("prior_down"),
                      above5=target.get("above5"), not_blocked=m.get("bottom_clear")),
        RANGE=dict(range_reclaim=m.get("range_reclaim"), not_down=not_down),
        SECTOR=dict(market_up=up, leader=target.get("leader"), sector_breadth=threshold(target.get("sector_b50"), 55)))
    restrictions = []
    if m.get("credit") != "NORMAL":
        restrictions.append("CREDIT_"+(m.get("credit") or "UNKNOWN"))
    if m.get("system_clear") is not True:
        restrictions.append("SYSTEM_REVIEW")
    if target.get("tradable") is not True:
        restrictions.append("TRADABILITY")
    if m.get("defense"):
        restrictions.append("TOP_ACTIVE")
    if not m.get("current"):
        restrictions.append("STALE")
    allowance = budget(account.get("limits"),target.get("unit_risk"))
    constraints = ["NO_BUDGET"] if allowance is None else ["LIMIT"] if allowance == 0 else []
    reduce = sum(v is True for v in (target.get("below50_3"),check(b,lambda v:v<40),
                                     check(eq,lambda v:v<=-3),check(m.get("hy_delta"),lambda v:v>=50))) >= 2
    decisions = []
    for name in PRIORITY:
        if name == "SECTOR" and not target.get("sector"):
            continue
        position = owned.get(name)
        existing = "UNKNOWN" if position is None else "NONE" if not position else "HOLD"
        if position:
            if (account.get("forced") or name in target.get("exits", ()) or
                    (not_down is False and name in ("TREND","BREAKOUT","PULLBACK","RANGE","SECTOR"))):
                existing = "EXIT"
            elif name == "TREND" and reduce and not target.get("reduced"):
                existing = "REDUCE"
            elif name == "CORE" and account.get("core_due") and account.get("core_overweight"):
                existing = "REDUCE"
        result = applicable(conditions[name])
        if not m.get("current"):
            result["state"] = "STALE"
        decisions.append(dict(strategy=name, existing=existing, **result, covered_by=None,
                              risk=restrictions.copy(), account=constraints.copy(), executable=False, quantity=None))
    forced = next((d for op in ("EXIT", "REDUCE") for d in decisions if d["existing"] == op), None)
    winner = None
    for d in decisions:
        if forced:
            d["risk"].append("EXIT_FIRST")
        if d["state"] != "MET":
            d["fresh"] = "PENDING"
        elif d["existing"] == "HOLD" and d["strategy"] not in ("TREND", "CORE"):
            d["fresh"] = "HELD"
        elif d["risk"] or constraints or d["existing"] == "UNKNOWN":
            d["fresh"] = "RESTRICTED"
        elif winner:
            d.update(fresh="DUPLICATE", covered_by=winner)
        else:
            winner = d["strategy"]
            d["fresh"] = "SIMULATED"
    return decisions


def range_reclaim(values, current_market, previous_market):
    if len(values) < 62 or "UNKNOWN" in (current_market, previous_market):
        return None
    prior = values[-62:-2]
    floor, ceiling = min(prior), max(prior)
    cut = (4*floor+ceiling)/5
    return (current_market == previous_market == "RANGE" and values[-3] > cut
            and floor <= values[-2] <= cut < values[-1] <= ceiling)


def opportunities(cycle, ctx, prices, recovery, day):
    view = cycle.get("latest")
    if not view or cycle["stale"]:
        etf = ctx["etf"]
        return [dict(symbol=row["symbol"], decisions=[], trend_support=None,
                     layers=layer_rows(cycle, etf, row, day, None))
                for row in etf.get("rows", []) if row["status"] == "VERIFIED_ACTIONS" and etf.get("session") == day]
    t, b = view["turns"]["T"], view["turns"]["B"]
    evidence = view["evidence"]
    hy = ctx["hy"]
    history = cycle["history"]
    facts = dict(evidence, medium=view["medium"], current=True,
                 T3=t["warnings"]["T3"] if t else None,
                 defense=bool(t and t["peak"] >= 4 and not t["ended"]),
                 bottom_entry=bool(b and b["confirmed"] == day and not b["ended"]),
                 prior_down=b["previous"] if b else None,
                 bottom_clear=bool(b and not b["blocked"] and not b["ended"]),
                 credit=hy.get("state") if not hy.get("stale") else "UNKNOWN",
                 hy_delta=hy.get("delta_bp") if not hy.get("stale") else None,
                 recovered=bool(recovery and recovery["state"] == "RECOVERED"),
                 system_clear=ctx.get("system_risk") == "CLEAR",
                 range_reclaim=range_reclaim(prices,view["market"],
                     history[-2]["market"] if len(history)>1 else "UNKNOWN"))
    etf = ctx["etf"]
    leaders = etf.get("leaders")
    output = []
    for row in etf.get("rows", []):
        symbol = row["symbol"]
        advances = row.get("breakout", {}).get("events", [])
        third = any(e.get("price_date") == day for e in advances)
        if row["count"] < 63:
            third = None
        held = None
        if recovery and row.get("ma20_start") and row["ma20_start"] <= recovery["low_day"]:
            held = row.get("above20")
        target = dict(symbol=symbol, held20=held, medium=row["medium"], sector=symbol.startswith("XL"),
                      third=third, leader=symbol in leaders if leaders is not None else None,
                      above5=row.get("above5"), first20=row.get("first20"))
        output.append(dict(symbol=symbol, decisions=assess(facts, target),
                           layers=layer_rows(cycle, etf, dict(row, held20=held), day, recovery),
                           trend_support=target["medium"] == "UP" if target["medium"] != "UNKNOWN" else None))
    return output


def transition(before, current):
    if before is None:
        return "INITIALIZED"
    if current["state"] == "MET":
        if before["state"] in ("UNKNOWN", "STALE"):
            return "FIRST_VISIBLE"
        if before["state"] != "MET":
            return "NEW"
        if before["fresh"] == "RESTRICTED" and current["fresh"] == "SIMULATED":
            return "RESTORED"
    if before["state"] == "MET" and current["state"] in ("WATCH", "NEAR"):
        return "LAPSED"
    return "UNCHANGED"


def scenario(name):
    """Isolated cases. Do not mix assumed exposure or breadth into a real report."""
    m = dict(current=True, medium="UP", b50=65, b200=58, sec50=9, T3=False, ew20=0,
             credit="NORMAL", system_clear=True, hy_delta=-5, recovered=True, low_b50=58,
             bottom_entry=False, prior_down=False, bottom_clear=True, range_reclaim=False)
    t = dict(medium="UP", third=True, unit_risk=2, tradable=True, held20=True, above5=True,
             sector=True, leader=True, sector_b50=62)
    acc = dict(holdings={k:False for k in PRIORITY},
               limits=dict(portfolio=10, sector=20, direction=15, single=9, overlap=12),
               core_due=False, core_underweight=False)
    if name == "conflict":
        acc["holdings"]["TREND"] = True
        m.update(credit="FROZEN", bottom_entry=True, prior_down=True)
        t.update(medium="DOWN", third=False)
    elif name == "limit":
        acc["limits"]["portfolio"] = 0
    elif name == "restored":
        t.update(third=False)
    elif name != "duplicate":
        raise ValueError("Invalid simulation")
    decisions = assess(m, t, acc)
    previous = assess(dict(m, credit="FROZEN"), dict(t, third=True), acc) if name == "restored" else []
    for i, row in enumerate(decisions):
        row["change"] = transition(previous[i] if previous else None, row)
    return [dict(symbol="DEMO", decisions=decisions)]
