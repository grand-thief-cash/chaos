"""Isolated SPY and sector studies. All actions execute on the next observed close."""
from statistics import mean, pstdev
from math import sqrt

from aegis.domain.us_opportunity import range_reclaim
from aegis.domain.us_replay import levels
from aegis.domain.us_shadow import BPS
from aegis.domain.us_unit import simulate
from aegis.domain.us_validation import contiguous


def signal(row, kind, symbol="SPY"):
    value = row.get("candidates", {}).get((symbol,kind,"E"),{}).get("state")
    return {"MET":True,"WATCH":False}.get(value)


def paths(rows, symbol, kind, bounds=None):
    prices = levels(rows,symbol)
    if not prices:
        return None
    actions = []
    reason = midpoint = None
    for i,(r,nxt) in enumerate(zip(rows,rows[1:])):
        action = "BUY" if not i else "HOLD"
        own = r.get("targets",{}).get(symbol,{}).get("medium")
        if kind == "MA":
            if r.get("ma50") is None:
                return None
            action = "BUY" if r["close"] > r["ma50"] else "EXIT"
        elif kind in ("TREND","SECTOR"):
            met = signal(r,kind,symbol)
            if met is None or own not in ("UP","DOWN","TRANSITION"):
                return None
            action = "EXIT" if own == "DOWN" or r["direction"] == "DOWN" else "BUY" if met else "HOLD"
        elif kind == "DEFENSE":
            defend = signal(r,kind)
            if defend is None:
                return None
            action = "EXIT" if defend else "BUY"
        elif kind == "RANGE" and i and not reason:
            low, high = bounds
            if own not in ("UP","DOWN","TRANSITION") or r["market"]=="UNKNOWN":
                return None
            if r["close"] >= high:
                reason = "UPPER"
            elif r["close"] < low:
                reason = "LOWER"
            elif own == "DOWN" or r["market"]!="RANGE":
                reason = "REGIME"
            elif i == 10:
                reason = "TIME"
            elif not midpoint and r["close"] >= (low+high)/2:
                midpoint = r["session"]
            if reason:
                action = "EXIT"
        actions.append(dict(signal=r["session"],session=nxt["session"],action=action,quote=prices[i+1]))
    return dict(steps=actions,midpoint=midpoint,reason=reason)


def metrics(steps,bp):
    run = simulate(steps,bp,full=True,clock="NEXT_CLOSE",trace=True)
    series = [1]+run["curve"]
    returns = [b/a-1 for a,b in zip(series,series[1:])]
    vol = pstdev(returns)*sqrt(252)
    downside = sqrt(mean(min(x,0)**2 for x in returns)*252)
    peak = 1
    longest = duration = 0
    for point in series:
        peak = max(point,peak)
        duration = 0 if point >= peak else duration+1
        longest = max(longest,duration)
    exits = [e["session"] for e in run["events"] if e["action"]=="EXIT"]
    premature = eligible = 0
    for i,step in enumerate(steps[:-5]):
        if step["session"] in exits:
            eligible += 1
            premature += int(steps[i+5]["quote"] > step["quote"])
    return dict(net=100*(run["nav"]-1),drawdown=run["max_drawdown_pct"],cost=100*run["costs"],
                exposure=run["exposure_pct"],turnover=run["turnover"],vol=100*vol,underwater=longest,
                sharpe=mean(returns)*252/vol if vol else None,sortino=mean(returns)*252/downside if downside else None,
                tail=100*sorted(returns)[int(.05*len(returns))],exits=eligible,early=premature)


def study(window,kind,sectors,bounds):
    horizon = 11 if kind=="RANGE" else 60
    if len(window)<=horizon:
        return dict(status="PENDING",remaining=horizon+1-len(window))
    window=window[:horizon+1]
    if not contiguous(window):
        return dict(status="INSUFFICIENT")
    symbols = [s for s in sectors if signal(window[0],"SECTOR",s)] if kind=="SECTOR" else ["SPY"]
    if not symbols or (kind=="SECTOR" and any(signal(window[0],kind,s) is None for s in sectors)):
        return dict(status="INSUFFICIENT")
    portfolio=[paths(window,s,kind,bounds) for s in symbols]
    bench=[paths(window,"SPY","HOLD"),paths(window,"SPY","MA")]
    if kind=="SECTOR":
        bench.extend(paths(window,s,"HOLD") for s in sectors)
    if not all(portfolio+bench):
        return dict(status="INSUFFICIENT")
    costs=[]
    for bp in BPS:
        runs=[metrics(p["steps"],bp) for p in portfolio]
        spy,ma,*all_sector=[metrics(p["steps"],bp) for p in bench]
        net=mean(r["net"] for r in runs)
        base=mean(r["net"] for r in all_sector) if all_sector else ma["net"] if kind=="TREND" else spy["net"]
        costs.append(dict(bp=bp,net=net,base=base,excess=net-base,spy=spy["net"],ma=ma["net"],
                          avoided=runs[0]["drawdown"]-spy["drawdown"] if kind=="DEFENSE" else None,
                          constituents=runs))
    return dict(status="MATURE",end=window[-1]["session"],symbols=symbols,reason=portfolio[0]["reason"],
                midpoint=portfolio[0]["midpoint"],costs=costs)


def ex_ante(history):
    """Scale down only. Freeze weights before the signal, away from the evaluation period."""
    if len(history) != 61 or not contiguous(history):
        return None
    vols = []
    for kind in ("TREND", "MA"):
        path = paths(history, "SPY", kind)
        if not path:
            return None
        vol = metrics(path["steps"], 0)["vol"]
        if vol < 1e-8:
            return None
        vols.append(vol)
    target = min(vols)
    return dict(start=history[0]["session"],end=history[-1]["session"],annual=target,
                trend=target/vols[0],ma=target/vols[1])


def comparisons(rows,year,sectors):
    events=[]
    until={}
    for i,r in enumerate(rows):
        if r["status"]!="OK":
            continue
        prior=rows[i-1] if i and rows[i-1]["rules"]==r["rules"] and rows[i-1]["status"]=="OK" else {}
        selected=int(r["session"][:4])==year
        for kind in ("TREND","DEFENSE","SECTOR","RANGE"):
            bounds=None
            if kind=="RANGE":
                if i<61 or not contiguous(rows[i-61:i+1]):
                    continue
                values=[p["close"] for p in rows[i-61:i+1]]
                if (not range_reclaim(values,r["market"],prior["market"])
                        or r.get("targets",{}).get("SPY",{}).get("medium") not in ("UP","TRANSITION")):
                    continue
                bounds=(min(values[:-2]),max(values[:-2]))
            else:
                assets=sectors if kind=="SECTOR" else ["SPY"]
                if not any(signal(r,kind,s) and signal(prior,kind,s) is False for s in assets):
                    continue
            key=(r["rules"],kind)
            if i<=until.get(key,-1):
                continue
            until[key]=i+(10 if kind=="RANGE" else 59)
            if selected:
                result=study(rows[i:i+61],kind,sectors,bounds)
                if kind == "TREND" and result["status"] == "MATURE":
                    history = rows[max(0,i-61):i]
                    risk = ex_ante(history) if history and history[-1]["rules"] == r["rules"] else None
                    result["risk"] = risk
                    if risk:
                        for cost in result["costs"]:
                            cost["risk_excess"] = cost["net"]*risk["trend"] - cost["ma"]*risk["ma"]
                events.append(dict(result,kind=kind,start=r["session"],rules=r["rules"],bounds=bounds,
                                   snapshot=r["snapshot"]))
    return events
