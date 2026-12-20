"""Calendar-year scoring. Only the signal day belongs to the selected cohort."""
from collections import Counter
from datetime import date, timedelta
from math import sqrt

from aegis.application.us_journal import sample, DIRECTIONS
from aegis.application.us_trial import cutoffs, home
from aegis.domain.us_cash_calendar import NY, is_cash_session

STATES = (*DIRECTIONS,"TRANSITION")


def interval(hits, count):
    if not count:
        return None
    z = 1.96
    p = hits/count
    midpoint = (p+z*z/(2*count))/(1+z*z/count)
    radius = z*sqrt(p*(1-p)/count+z*z/(4*count**2))/(1+z*z/count)
    return [max(0,100*(midpoint-radius)),min(100,100*(midpoint+radius))]


def period_rows(base, year, at):
    # Include earlier reference sessions and later outcomes, without reading future files.
    start = date(year,1,1)-timedelta(days=270)
    end = min(date(year,12,31)+timedelta(days=200),at.astimezone(NY).date())
    days = []
    while start <= end:
        if is_cash_session(start) and cutoffs(start)["archive"]<=at:
            days.append(start)
        start += timedelta(days=1)
    return [sample(base,day,at) for day in days]


def comparison(rows, indices, n):
    counts = dict(days=0,hits=0,pending=0,missing=0,matched=0,model=0,average=0,previous=0)
    for i in indices:
        row=rows[i]
        if row["direction"] not in DIRECTIONS:
            continue
        if i+n>=len(rows):
            counts["pending"]+=1
            continue
        following=rows[i+1:i+n+1]
        if any(x["status"]!="OK" or x["rules"]!=row["rules"] for x in following):
            counts["missing"]+=1
            continue
        delta=following[-1]["close"]-row["close"]
        result="UP" if delta>0 else "DOWN" if delta<0 else "FLAT"
        counts["days"]+=1
        counts["hits"]+=int(result==row["direction"])
        prior=rows[i-1] if i else {}
        ma=row.get("ma50")
        if (prior.get("status")=="OK" and prior["rules"]==row["rules"] and
                prior["direction"] in DIRECTIONS and ma is not None and ma!=row["close"]):
            counts["matched"]+=1
            counts["model"]+=int(result==row["direction"])
            counts["average"]+=int(result==("UP" if row["close"]>ma else "DOWN"))
            counts["previous"]+=int(result==prior["direction"])
    return dict(counts,horizon=n)


def transitions(rows,indices):
    table=[]
    for origin in STATES:
        eligible=[i for i in indices if rows[i]["direction"]==origin]
        counts=Counter()
        quarters=[Counter() for _ in range(4)]
        for i in eligible:
            window=rows[i:i+21]
            if (len(window)==21 and all(row["status"]=="OK" and row["rules"]==rows[i]["rules"]
                                         and row["direction"] in STATES for row in window)):
                dest=window[-1]["direction"]
                counts[dest]+=1
                quarters[(int(rows[i]["session"][5:7])-1)//3][dest]+=1
        n=sum(counts.values())
        for dest in STATES:
            table.append(dict(origin=origin,target=dest,count=counts[dest],total=n,excluded=len(eligible)-n,
                              bounds=interval(counts[dest],n),quarters=[[q[dest],sum(q.values())] for q in quarters]))
    return table


def score(rows,year):
    cohort=[i for i,r in enumerate(rows) if int(r["session"][:4])==year]
    coverage=Counter(rows[i]["status"] for i in cohort)
    groups=[]
    for rule in sorted({rows[i]["rules"] for i in cohort if rows[i]["status"]=="OK"}):
        indices=[i for i in cohort if rows[i]["rules"]==rule and rows[i]["status"]=="OK"]
        groups.append(dict(rules=rule,days=len(indices),directions=Counter(rows[i]["direction"] for i in indices),
                           comparisons=[comparison(rows,indices,n) for n in (20,60,120)],
                           matrix=transitions(rows,indices)))
    return dict(year=year,coverage=coverage,expected=len(cohort),groups=groups)


def annual(at,year=None):
    base=home()
    if not base:
        return {"enabled":False}
    current=at.astimezone(NY).year
    available={current}
    for folder in (base/"reports").glob("*/archive.json"):
        try:
            y=date.fromisoformat(folder.parent.name).year
            if 1990<=y<=current:
                available.add(y)
        except ValueError:
            continue
    selected=current if year is None else year
    if selected not in available:
        raise ValueError("No trial year")
    rows=period_rows(base,selected,at)
    from aegis.domain.us_replay import experiments
    from aegis.domain.us_credit_lab import archive_credit
    from aegis.domain.us_followup import docket
    from aegis.domain.us_validation import validation
    from aegis.domain.us_paths import comparisons
    from aegis.application.us_research import ETF_POOL
    return dict(enabled=True,paths=comparisons(rows,selected,ETF_POOL[4:]),validation=validation(rows,selected),docket=docket(rows,selected),warnings=warning_cost(rows,selected),credit=archive_credit(rows,selected),experiments=experiments(rows,selected),years=sorted(available,reverse=True),**score(rows,selected))


def warning_cost(rows, year):
    groups={}
    for i,row in enumerate(rows):
        if i==0 or int(row["session"][:4])!=year or row["status"]!="OK":
            continue
        prev=rows[i-1]
        if prev.get("rules")!=row["rules"] or prev.get("status")!="OK":
            continue
        key=(row["rules"],prev.get("market") or "UNKNOWN")
        g=groups.setdefault(key,dict(rules=key[0],market=key[1],days=0,original=0,expanded=0,
                                     extra=0,seen=0,recovered=0,lead1=0,lead2=0,windows=[]))
        g["days"]+=1
        def tags(r):
            return {e["kind"] for e in r.get("signals",[]) if e["layer"]=="PRICE"}
        old=bool(tags(row)&{"L20","DROP"})
        new="L10" in tags(row)
        g["original"]+=int(old)
        g["expanded"]+=int(old or new)
        if not new or old:
            continue
        g["extra"]+=1
        def ready(n):
            return i+n<len(rows) and all(x["status"]=="OK" and x.get("rules")==key[0] for x in rows[i+1:i+n+1])
        if ready(2) and row.get("floor") is not None:
            g["seen"]+=1
            g["recovered"]+=int(max(rows[i+1]["close"],rows[i+2]["close"])>=row["floor"])
            for lag in (1,2):
                if tags(rows[i+lag])&{"L20","DROP"}:
                    g["lead"+str(lag)]+=1
                    break
        g["windows"].append(dict(session=row["session"],worst=[
            100*(min(x["close"] for x in rows[i+1:i+n+1])/row["close"]-1) if ready(n) else None for n in (5,20)]))
    return [g for g in groups.values() if g["expanded"]]
