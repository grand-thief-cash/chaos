"""Paired P/E experiments on isolated, constant capital. No brokerage data or orders."""
from decimal import Decimal
from math import isfinite
from .us_unit import simulate
from .us_shadow import BPS


def inputs(report, returns):
    ctx=report["context"]
    etf=ctx.get("etf") or {}
    hy=ctx.get("hy") or {}
    targets={}
    for row in etf.get("rows",[]):
        symbol=row["symbol"]
        if symbol not in returns:
            continue
        entry=next((e for e in (row.get("breakout") or {}).get("events",[])
                    if e.get("price_date")==report["session"]),{})
        targets[symbol]=dict(medium=row.get("medium"),line=entry.get("line_ratio"))
    return dict(targets=targets,recovery=report.get("recovery"),sec50=etf.get("sec50"),
                system=ctx.get("system_risk") if (ctx.get("system_review") or {}).get("complete") else None,
                credit=None if hy.get("stale") or ctx.get("hy_error") else hy)


def levels(rows, symbol):
    values=[Decimal(1)]
    for r in rows[1:]:
        pct=r.get("returns",{}).get(symbol)
        if pct is None or not isfinite(pct) or pct<=-100:
            return None
        values.append(values[-1]*(1+Decimal(str(pct))/100))
    return values


def frozen_floor(rows, i, symbol, recovery):
    if not recovery or recovery.get("state")!="RECOVERED":
        return None
    start=next((j for j in range(i,-1,-1) if rows[j]["session"]==recovery["low_day"]),None)
    if start is None or any(r.get("rules")!=rows[i]["rules"] for r in rows[start:i]):
        return None
    path=levels(rows[start:i+1],symbol)
    if not path or symbol not in rows[start].get("returns",{}):
        return None
    return min(path)/path[-1]


def replay(rows,i,symbol,kind):
    row=rows[i]
    recovery=row.get("recovery")
    pull=kind=="PULLBACK"
    n=20 if pull else 60
    window=rows[i:i+n+1]
    if len(window)<=n:
        return dict(status="PENDING",remaining=n+1-len(window))
    missing=dict(status="INSUFFICIENT",due=window[-1]["session"])
    if any(r.get("rules")!=row["rules"] for r in window):
        return missing
    asset=levels(window,symbol)
    benchmark=levels(window,"SPY")
    if asset is None or benchmark is None:
        return missing
    line=(frozen_floor(rows,i,symbol,recovery) if pull else
          row["targets"][symbol].get("line"))
    if line is None or not 0<line<=1:
        return missing
    threshold=Decimal(str(line))
    reason=handoff=None
    steps=[]
    losses=0
    for day in range(n):
        signal=window[day]
        next_day=window[day+1]
        action="BUY" if day==0 else "HOLD"
        if day and not reason:
            medium=signal.get("targets",{}).get(symbol,{}).get("medium")
            if medium not in ("UP","DOWN","TRANSITION"):
                return missing
            if medium=="DOWN":
                reason="TREND_DOWN"
            elif pull and not handoff:
                if signal.get("close") is None:
                    return missing
                if signal["close"]<recovery["low"] or asset[day]<threshold:
                    reason="LOW_BREACH"
                elif signal["close"]>=recovery["high"] and medium=="UP":
                    handoff=signal["session"]
            elif not handoff:
                losses=losses+1 if asset[day]<=threshold else 0
                if losses>=2:
                    reason="LINE_FAILED"
                elif day==20:
                    if medium=="UP":
                        handoff=signal["session"]
                    else:
                        reason="EXPIRED"
            if reason:
                action="EXIT"
        steps.append(dict(signal=signal["session"],session=next_day["session"],action=action,quote=asset[day+1]))
    if pull and not handoff and not reason:
        final=window[-1]
        end_trend=final.get("targets",{}).get(symbol,{}).get("medium")
        if final.get("close") is None or end_trend not in ("UP","DOWN","TRANSITION"):
            return missing
        if end_trend=="DOWN" or final["close"]<recovery["low"] or asset[-1]<threshold:
            reason="TREND_DOWN" if end_trend=="DOWN" else "LOW_BREACH"
        elif final["close"]>=recovery["high"] and end_trend=="UP":
            handoff=final["session"]
        else:
            reason="EXPIRED"
    costs=[]
    for bp in BPS:
        path=simulate(steps,bp,full=True,clock="NEXT_CLOSE")
        fee=Decimal(bp)/10000
        hold=float(100*(asset[-1]/asset[1]/(1+fee)-1))
        spy=float(100*(benchmark[-1]/benchmark[1]/(1+fee)-1))
        net=100*(path["nav"]-1)
        costs.append(dict(bp=bp,net=net,spy=spy,hold=hold,excess=net-spy,vs_hold=net-hold,
                          fees=100*path["costs"],drawdown=path["max_drawdown_pct"],turnover=path["turnover"]))
    exit_day=next((s["session"] for s in steps if s["action"]=="EXIT"),None)
    last=next((j+1 for j,s in enumerate(steps) if s["action"]=="EXIT"),n)
    return dict(status="MATURE",due=window[-1]["session"],entry=window[1]["session"],
                exit=exit_day,reason=reason,handoff=handoff,
                adverse=float(100*(min(asset[1:last+1])/asset[1]-1)),costs=costs)


def experiments(rows,year):
    results=[]
    for i,r in enumerate(rows):
        if int(r["session"][:4])!=year:
            continue
        for (symbol,kind,layer),value in r.get("candidates",{}).items():
            if layer!="P" or kind not in ("PULLBACK","BREAKOUT") or value["state"]!="MET":
                continue
            gate=r["candidates"].get((symbol,kind,"E"),{}).get("state","UNKNOWN")
            result=replay(rows,i,symbol,kind)
            results.append(dict(result,session=r["session"],rules=r["rules"],symbol=symbol,
                                strategy=kind,etf=gate,band=(r.get("recovery") or {}).get("band") if kind=="PULLBACK" else None,
                                snapshot=r["snapshot"]))
    return results
