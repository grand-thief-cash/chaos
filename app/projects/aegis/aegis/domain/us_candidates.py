"""Score target returns independently of SPX. Only a sealed, observed ETF path is eligible."""
from math import isfinite

from aegis.domain.us_opportunity import transition


def observations(report):
    etf = report.get("context", {}).get("etf", {})
    if (etf.get("mode") != "OBSERVED" or etf.get("session") != report["session"]
            or etf.get("status") != "AVAILABLE"):
        return {}, {}
    returns = {}
    for row in etf["rows"]:
        symbol = row["symbol"]
        if row["status"] != "VERIFIED_ACTIONS" or not etf.get("evidence", {}).get(symbol):
            continue
        pct = row.get("daily_pct")
        if pct is not None and isfinite(pct) and pct > -100:
            returns[symbol] = pct
    candidates = {}
    for target in report.get("opportunities", []):
        if target["symbol"] not in returns:
            continue
        for decision in target["decisions"]:
            candidates[(target["symbol"], decision["strategy"], "C")] = decision
        for observation in target.get("layers", []):
            for layer, field in (("P", "price"), ("E", "etf")):
                value = observation[field]
                state = "UNKNOWN" if value is None else "MET" if value else "WATCH"
                candidates[(target["symbol"], observation["strategy"], layer)] = dict(
                    state=state, fresh="OBSERVE", risk=[], account=[])
    return returns, candidates


def outcome(rows, start, n, symbol):
    window = rows[start+1:start+1+n]
    if len(window) < n:
        return dict(status="PENDING", remaining=n-len(window))
    due = window[-1]["session"]
    path = []
    value = 1
    for row in window:
        daily = row.get("returns", {}).get(symbol)
        if daily is None:
            return dict(status="INSUFFICIENT", due=due)
        value *= 1+daily/100
        path.append(100*(value-1))
    return dict(status="MATURE", due=due, return_pct=path[-1],
                best_pct=max(path), worst_pct=min(path))


def track(rows, index):
    current = rows[index]
    prior = rows[index-1] if index else {}
    previous = prior.get("candidates", {}) if prior.get("rules") == current["rules"] else {}
    events = []
    for key, decision in current.get("candidates", {}).items():
        symbol, strategy, layer = key
        before = previous.get(key)
        change = transition(before, decision)
        if before and before["state"] == decision["state"] == "MET":
            if before["fresh"] != decision["fresh"] and change == "UNCHANGED":
                change = "REVIEW"
            elif before["risk"] != decision["risk"] or before["account"] != decision["account"]:
                if change == "UNCHANGED":
                    change = "REVIEW"
        if change == "UNCHANGED" or (decision["state"] != "MET" and change != "LAPSED"):
            continue
        events.append(dict(kind=strategy, layer=layer, symbol=symbol,
                           change=change, decision=decision["fresh"],
                           blockers=decision["risk"]+decision["account"],
                           session=current["session"], rules=current["rules"],
                           snapshot=current["snapshot"],
                           windows={str(n): outcome(rows, index, n, symbol) for n in (5, 20, 60)}))
    return events
