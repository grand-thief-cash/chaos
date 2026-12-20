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
        fills={e["session"] for e in path["events"] if e["action"]=="BUY"}
        # A blocked signal while already invested is not a missed new entry.
        held=False
        by_day={event["session"]:event["action"] for event in path["events"]}
        path["blocks"]=[]
        for i,step in enumerate(steps[arm]):
            if i in blocked[arm] and not held:
                path["blocks"].append(cost_of_block(rows,i,bp,fills))
            if step["session"] in by_day:
                held=by_day[step["session"]]=="BUY"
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


def cost_of_block(rows, i, bp, fills):
    # Independent one-unit opportunity. Ignore entry-day performance and include round trip costs.
    start=i+1
    quote=rows[start]["quote"]
    fee=bp/10000
    windows={}
    before={}
    for n in (5,20,60):
        # Prior window ends at the signal close, never at the following execution.
        if i >= n:
            base=rows[i-n]["quote"]
            history=[float(r["quote"]/base) for r in rows[i-n+1:i+1]]
            before[str(n)]=dict(start=rows[i-n]["day"].isoformat(), change=100*(history[-1]-1),
                                adverse=min(0,100*(min(history)-1)))
        else:
            before[str(n)]=None
        if start+n>=len(rows):
            windows[str(n)]=dict(status="PENDING",remaining=start+n-len(rows)+1)
            continue
        path=[float(r["quote"]/quote) for r in rows[start+1:start+n+1]]
        net=100*(path[-1]*(1-fee)/(1+fee)-1)
        windows[str(n)]=dict(status="MATURE",due=rows[start+n]["day"].isoformat(),
                             missed=max(net,0),avoided=max(-net,0),adverse=min(0,100*(min(path)-1)))
    release=next((j for j in range(i+1,len(rows)) if rows[j]["state"]=="NORMAL" and rows[j]["system_clear"]),None)
    reentry=next((j for j in range(start+1,len(rows)) if rows[j]["day"].isoformat() in fills),None)
    return dict(signal=rows[i]["day"].isoformat(),entry=rows[start]["day"].isoformat(),
                state=rows[i]["state"],before=before,windows=windows,
                release=rows[release]["day"].isoformat() if release is not None else None,
                reentry=rows[reentry]["day"].isoformat() if reentry is not None else None,
                delay=None if release is None or (reentry is not None and reentry<=release)
                else (reentry if reentry is not None else len(rows)-1)-release)


def archive_credit(rows,year):
    """Only complete contiguous SPY stretches enter the four-arm comparisons."""
    from collections import Counter
    from datetime import date
    from aegis.domain.us_shadow import BPS
    missing=Counter()
    stretches=[]
    segment=[]
    for i,row in enumerate(rows):
        if int(row["session"][:4])!=year:
            continue
        checked=row.get("system")
        hy=row.get("credit") or {}
        target=row.get("targets",{}).get("SPY",{})
        candidate=row.get("candidates",{}).get(("SPY","TREND","E"),{}).get("state")
        prior=rows[max(i-2,0):i+1]
        pct=row.get("returns",{}).get("SPY")
        gap=None
        if row["status"]!="OK" or pct is None or target.get("medium") not in ("UP","DOWN","TRANSITION"):
            gap="PRICE"
        elif checked not in ("CLEAR","CONFIRMED"):
            gap="REVIEW"
        elif len(prior)!=3 or any(r.get("sec50") is None or r.get("rules")!=row["rules"] for r in prior):
            gap="PARTICIPATION"
        elif candidate not in ("MET","WATCH"):
            gap="SIGNAL"
        else:
            point=dict(day=date.fromisoformat(row["session"]),rules=row["rules"],current=True,
                       state=hy.get("state"),system_clear=checked=="CLEAR",candidate=candidate=="MET",
                       exit=target["medium"]=="DOWN" or row["direction"]=="DOWN",
                       up=target["medium"]=="UP",participation=all(x["sec50"]>=8 for x in prior),
                       delta_bp=hy.get("delta_bp"),relief=hy.get("relief"))
            if eligible(point) is None:
                gap="CREDIT"
        discontinuous = segment and not gap and (row["rules"] != segment[-1]["rules"]
                         or previous_cash_session(point["day"]) != segment[-1]["day"])
        if gap or discontinuous:
            segment=[]
        if gap:
            missing[gap]+=1
            continue
        if not segment:
            stretches.append(segment)
        value=segment[-1]["quote"]*(1+pct/100) if segment else 100
        segment.append(dict(point,quote=value))
    segments=[]
    timeline={r["session"]:i for i,r in enumerate(rows)}
    for stretch in stretches:
        if len(stretch)<2:
            continue
        studies=[compare(stretch,cost) for cost in BPS]
        for study in studies:
            for arm in study["paths"].values():
                for block in arm["blocks"]:
                    for n,outcome in block["windows"].items():
                        index=timeline[block["entry"]]+int(n)
                        if outcome["status"]=="PENDING" and index<len(rows):
                            block["windows"][n]=dict(status="INSUFFICIENT",due=rows[index]["session"])
        segments.append(dict(start=stretch[0]["day"].isoformat(),end=stretch[-1]["day"].isoformat(),
                             rules=stretch[0]["rules"],studies=studies))
    return dict(missing=missing,segments=segments,isolated=sum(len(s)==1 for s in stretches))
