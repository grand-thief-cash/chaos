"""Frozen, descriptive experiments on first editions only. Never select a winning rule."""
from collections import Counter
from datetime import datetime
from statistics import median
from random import Random

PLAN = "risk-20-v1"
GRID = dict(window=(5,10,20), hold=(2,3,5), recovery=(5,10,15), breadth=(50,55,60), credit=(25,50,75))
LAYERS = ("PRICE", "BREADTH_CREDIT", "EVENT", "ALL", "NO_BREADTH", "NO_CREDIT", "NO_SECTOR", "NO_VIX")


def features(row):
    return (row.get("inquiries") or {}).get("facts", {})


def contiguous(window):
    return bool(window) and all(r["status"] == "OK" and r["rules"] == window[0]["rules"] for r in window)


def layers(row):
    # Unknown points are never coerced to False. The common set requires all five fields.
    f = features(row)
    b, sec, hy, vix = f.get("b50"), row.get("sec50"), row.get("credit"), row.get("vix")
    if (b is None or sec is None or not hy or hy.get("state") not in ("NORMAL","FROZEN","CAUTION")
            or vix is None or row.get("system") not in ("CLEAR","CONFIRMED") or not row.get("review_at")
            or row.get("direction") not in ("UP","TRANSITION","DOWN")):
        return None
    price = row["direction"] == "DOWN" or any(s["kind"] == "L10" for s in row["signals"])
    breadth, credit = b < 40, hy["state"] != "NORMAL"
    event, sector, volatile = row["system"] == "CONFIRMED", sec <= 4, vix >= 30
    return dict(PRICE=price, BREADTH_CREDIT=price or breadth or credit,
                EVENT=price or breadth or credit or event, ALL=price or breadth or credit or event or sector or volatile,
                NO_BREADTH=price or credit or event or sector or volatile,
                NO_CREDIT=price or breadth or event or sector or volatile,
                NO_SECTOR=price or breadth or credit or event or volatile,
                NO_VIX=price or breadth or credit or event or sector)


def uncertainty(blocks):
    # Resample independent episodes, retaining paired arms and the number of sessions per episode.
    if len(blocks) < 5:
        return None
    rng = Random(42)
    samples = sorted(sum(rng.choices(blocks,k=len(blocks)))/len(blocks) for _ in range(1000))
    return [samples[24],samples[974]]


def stats(events):
    rows = []
    for key in LAYERS:
        signals = [e for e in events if e["alarms"][key] is not None]
        hits = [e for e in signals if e["breach"] is not None]
        misses = sum(e["breach"] is not None for e in events)-len(hits)
        correct = [int((e["alarms"][key] is not None)==(e["breach"] is not None)) for e in events]
        diffs = [100*(v-int((e["alarms"]["PRICE"] is not None)==(e["breach"] is not None)))
                 for v,e in zip(correct,events)]
        rows.append(dict(layer=key, alarms=len(signals), hits=len(hits),misses=misses,
                         false=len(signals)-len(hits), lead=median([e["breach"]-e["alarms"][key] for e in hits]) if hits else None,
                         delta=sum(diffs)/len(diffs) if diffs else None,interval=uncertainty(diffs)))
    return rows


def episodes(rows, year):
    gaps, cases = Counter(), []
    selected = [i for i,r in enumerate(rows) if int(r["session"][:4]) == year]
    for i in selected[::20]:
        window = rows[i:i+21]
        if len(window) != 21:
            gaps["PENDING"] += 1
            continue
        if not contiguous(window):
            gaps["PRICE"] += 1
            continue
        signals = [layers(r) for r in window[:-1]]
        if any(x is None for x in signals):
            gaps["COMMON"] += 1
            continue
        breach = next((j for j in range(1,21) if window[j]["close"] <= window[0]["close"]*.95), None)
        alarms = {k:next((j for j,s in enumerate(signals[:breach]) if s[k]),None) for k in LAYERS}
        lag = [(datetime.fromisoformat(r["review_at"])-datetime.fromisoformat(r["event_known"])).total_seconds()
               for r in window[:-1] if r.get("event_known") and r["system"] == "CONFIRMED"]
        cases.append(dict(start=window[0]["session"],end=window[-1]["session"],rules=window[0]["rules"],
                          breach=breach,alarms=alarms,delay=median(lag) if lag else None,
                          source_changes=sum(a.get("source") != b.get("source") for a,b in zip(window,window[1:])),
                          snapshot=window[0]["snapshot"]))
    groups = []
    for rules in sorted({r["rules"] for r in cases}):
        cohort = [r for r in cases if r["rules"] == rules]
        groups.append(dict(rules=rules,cases=cohort,metrics=stats(cohort)))
    return dict(plan=PLAN,expected=len(selected[::20]),gaps=gaps,groups=groups)


def splits(rows, year):
    # Fixed rolling origin. The training tag requires 20 future closes strictly before validation.
    # A frozen majority sign and MA50 are comparators, not tuned strategy parameters.
    indices = [i for i,r in enumerate(rows) if int(r["session"][:4]) == year]
    if not indices:
        return []
    result = []
    for pos in range(0,min(252,len(indices)),63):
        start = indices[pos]
        stop = indices[-1]+1 if pos==189 else min(start+63,indices[-1]+1)
        training = rows[max(0,start-146):start]
        block = rows[start:stop]
        def examples(points):
            for i in range(len(points)-20):
                r = points[i]
                if (contiguous(points[i:i+21]) and r.get("ma50") is not None and r["ma50"] != r["close"]
                        and r["direction"] in ("UP","DOWN") and points[i+20]["close"] != r["close"]):
                    yield r, points[i+20]["close"] > r["close"]
        test = list(examples(block))
        train = list(examples(training))
        for rules in sorted({r["rules"] for r in block if r["status"]=="OK"}) or [None]:
            a = [x for r,x in train if r["rules"]==rules]
            b = [(r,x) for r,x in test if r["rules"]==rules]
            prior = sum(a)*2 >= len(a) if a else None
            result.append(dict(rules=rules,start=block[0]["session"],end=block[-1]["session"],
                               train=len(a),test=len(b),purged=min(20,len(training)),
                               excluded=len(block)-len(b),holdout=pos==189,blind=False,
                               majority=sum(x==prior for _,x in b) if prior is not None else None,
                               trend=sum((r["direction"]=="UP")==x for r,x in b),
                               ma=sum((r["close"]>r["ma50"])==x for r,x in b)))
    return result


def sensitivity(rows,year):
    # All variants of one family see the same candidate starts, including the longest warm-up.
    base = {key:values[1] for key,values in GRID.items()}
    attempts = []
    for parameter, values in GRID.items():
        for setting in values:
            args = {**base,parameter:setting}
            by_rule = {}
            for i,r in enumerate(rows):
                if int(r["session"][:4]) != year or r["status"] != "OK":
                    continue
                group = by_rule.setdefault(r["rules"],dict(eligible=0,signals=0,mature=0,failed=0,pending=0,
                                                             missing=0,skipped=0,last=-100))
                if i<25 or not contiguous(rows[i-25:i+1]):
                    group["missing"]+=1
                    continue
                # The breakout line is frozen before the first close of the hold window.
                j = i-args["hold"]+1
                line = max(v["close"] for v in rows[j-args["window"]:j])
                passed = min(v["close"] for v in rows[j:i+1]) > line
                if parameter in ("recovery","breadth"):
                    breadth = [features(v).get("b50") for v in rows[i-19:i+1]]
                    if None in breadth:
                        group["missing"]+=1
                        continue
                    passed = passed and breadth[-1]>=args["breadth"] and breadth[-1]-min(breadth)>=args["recovery"]
                if parameter == "credit":
                    credit = r.get("credit") or {}
                    if credit.get("delta_bp") is None or credit.get("value") is None:
                        group["missing"]+=1
                        continue
                    passed = (passed and credit["delta_bp"] < args["credit"] and credit["value"] < 5.5
                              and credit.get("state") != "FROZEN")
                group["eligible"]+=1
                if not passed:
                    continue
                if i-group["last"]<=60:
                    group["skipped"]+=1
                    continue
                group["last"]=i
                group["signals"]+=1
                if i+60 >= len(rows):
                    group["pending"]+=1
                elif contiguous(rows[i:i+61]):
                    group["mature"]+=1
                    group["failed"]+=int(any(v["close"] < line for v in rows[i+1:i+61]))
            for g in by_rule.values():
                del g["last"]
            attempts.append(dict(parameter=parameter,value=setting,baseline=setting==base[parameter],groups=by_rule))
    return attempts


def validation(rows,year):
    return dict(events=episodes(rows,year),folds=splits(rows,year),attempts=sensitivity(rows,year),
                release="RESEARCH_ONLY")
