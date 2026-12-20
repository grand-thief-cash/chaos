"""Read-only maturation of sealed questions. No new evidence enters the original card."""
from collections import Counter
from datetime import date

from aegis.domain.us_cash_calendar import previous_cash_session
from aegis.domain.us_narrowing import evaluate
from aegis.domain.us_inquiries import VERSION, after


def usable(row, rules):
    return (row["status"] == "OK" and row["rules"] == rules
            and (row.get("inquiries") or {}).get("version") == VERSION)


def outcome(card, following, rules):
    topic, locked = card["topic"], card["values"]
    tail = [r["inquiries"]["facts"] if usable(r,rules) else {} for r in following]
    end = following[-1]["session"] if following else ""
    pending = dict(state="PENDING")
    missing = dict(state="INSUFFICIENT")
    if topic == "ORDERS":
        return dict(state="REVIEW" if end >= card["due"] else "PENDING")
    if topic in ("CPI_MOM","CPI_YOY","JOBS"):
        for row in following:
            if not usable(row,rules):
                continue
            for p in row["macro"]:
                if p["name"] != topic:
                    continue
                for event in reversed(p["recent"]):
                    if event["period"] > locked[topic]:
                        before, now = [int(x[:4])*12+int(x[5:]) for x in (locked[topic],event["period"])]
                        if now-before != 1 or event["split"] is None:
                            return dict(missing, due=row["session"])
                        return dict(state="SUPPORTED" if event["split"] else "REJECTED", due=row["session"],
                                    evidence=[s[k] for s in event["sides"] for k in ("observation","forecast")])
        return pending
    if topic in ("SUPPORT","CREDIT"):
        last, points, evidence = locked["hy_day"], [], []
        for row, f in zip(following, tail):
            day = f.get("hy_day")
            if day == last:
                continue
            if not day or f.get("hy") is None or previous_cash_session(date.fromisoformat(day)).isoformat() != last:
                deadline = after(locked["hy_day"],20)
                return dict(missing if end >= deadline else pending, due=deadline, observed=len(points))
            points.append(round(100*(f["hy"]-locked["hy"]),6))
            evidence.append(row["snapshot"])
            last = day
            if len(points) == 20:
                state = "SUPPORTED" if points[-1] > 0 else "REJECTED" if points[-1] < 0 else "MIXED"
                return dict(state=state,due=row["session"],bp5=points[4],bp20=points[-1],evidence=evidence)
        return dict(pending, observed=len(points), bp5=points[4] if len(points)>=5 else None)
    if end < card["due"]:
        return pending
    n = card["horizon"]
    if len(tail) < n or following[n-1]["session"] != card["due"]:
        return missing
    if topic == "NARROW":
        return evaluate([(v.get("sec"),v.get("ew")) for v in tail[:n]])
    field = "qqq" if topic == "RATES" else "cuts"
    last = tail[n-1].get(field)
    if last is None:
        return missing
    return dict(state=("SUPPORTED" if (last < 0 if field == "qqq" else last) else "REJECTED"),
                value=last, evidence=[following[n-1]["snapshot"]])


def docket(rows, year):
    cards, months, seen, active = [], {}, set(), {}
    gaps = Counter()
    for i, row in enumerate(rows):
        if not usable(row, row.get("rules")):
            continue
        session, rules = row["session"], row["rules"]
        target = int(session[:4]) == year
        view = row["inquiries"]
        if target:
            gaps.update(g["topic"] for g in view["gaps"])
        for card in view["cards"]:
            topic, subject = card["topic"], card["subject"]
            key = (rules,topic,subject)
            family = key + (tuple(card["refs"]),)
            if family in seen or (active.get(key,"") >= session and topic != "ORDERS"):
                continue
            if topic == "ORDERS" and any(s[:3] == key and s[3][:1] == family[3][:1] for s in seen):
                continue
            seen.add(family)
            path = rows[i+1:]
            result = outcome(card,path,rules)
            due = result.get("due") or card["due"]
            active[key] = due or "9999-12-31"
            if not target:
                continue
            # Retain both versions. A changed premise is a stop, never a retroactive win.
            original = {v["accession"]:v["id"] for v in view["issuers"] if v["id"] in card["refs"]}
            for later in path if original else ():
                if not usable(later,rules):
                    continue
                evidence = later["inquiries"]
                versions = evidence.get("versions", {v["accession"]:v["id"] for v in evidence["issuers"]})
                revised = [versions[k] for k in original if k in versions and versions[k] != original[k]]
                if revised:
                    result = dict(state="DISPUTED", corrected=later["session"], evidence=revised)
                    break
            if topic == "NARROW" and len(path) >= 10 and usable(path[9],rules):
                result["spx"] = 100*(path[9]["close"]/row["close"]-1)
                result["evidence"] = [r.get("snapshot") for r in path[5:10] if usable(r,rules)]
            cards.append(dict(card, session=session, snapshot=row["snapshot"], rules=rules,
                              captured=row["captured"], result=result))
            name = (session[:7], topic, rules)
            months.setdefault(name,Counter())[result["state"]] += 1
    return dict(cards=cards[::-1], gaps=gaps, months=[dict(month=m,topic=t,rules=r,counts=c,total=sum(c.values()))
                                                  for (m,t,r),c in sorted(months.items(),reverse=True)])
