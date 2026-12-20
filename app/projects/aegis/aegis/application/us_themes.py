"""As-of SEC pilot. One latest result per issuer, independent of human approval."""
from datetime import datetime
import json
import re

from aegis.application.us_filing_study import identity, CUES, ALLOWED
from aegis.domain.us_cash_calendar import NY


def previous(folder, checked, item):
    # Older polls are for provenance only. Never fill a failed/withdrawn result.
    current = identity(item)
    for path in sorted(folder.glob("20*T*Z.json"), reverse=True):
        try:
            record = json.loads(path.read_text())
            if datetime.fromisoformat(record["checked"]) >= checked:
                continue
            for old in record["items"]:
                if old.get("symbol") != item["symbol"] or old.get("status") != "REVIEW_REQUIRED":
                    continue
                seen = datetime.fromisoformat(old["retrieved"])
                if not datetime.fromisoformat(old["accepted"]) <= seen <= datetime.fromisoformat(record["checked"]):
                    continue
                if identity(old) != current:
                    return dict(change="DOCUMENT_CHANGED" if old["accession"] == item["accession"]
                                else "AMENDMENT" if item["form"].endswith("/A") else "DIFFERENT_FILING",
                                digest=old["digest"], accession=old["accession"], retrieved=old["retrieved"])
        except (KeyError, ValueError, TypeError, OSError, AttributeError):
            continue
    return None


def classify(item, checked, day):
    if item.get("status") != "REVIEW_REQUIRED":
        return "FAILED"
    identity(item)
    accepted = datetime.fromisoformat(item["accepted"])
    if not accepted <= datetime.fromisoformat(item["retrieved"]) <= checked:
        return "INVALID"
    if not 0 <= (day - accepted.astimezone(NY).date()).days < 28:
        return "EXPIRED"
    if item.get("extractor") != "sec-leads-v1" or not isinstance(item.get("leads"), list):
        return "INVALID"
    for lead in item["leads"]:
        if (lead["topic"] not in ALLOWED or lead["cue"] not in CUES
                or not re.fullmatch(r"block [0-9]+, sentence [0-9]+", lead["locator"])
                or not re.fullmatch(r"[0-9a-f]{64}", lead["evidence"])):
            return "INVALID"
    return "PARSED"


def themes(folder, record, at):
    checked = datetime.fromisoformat(record["checked"])
    if checked > at:
        raise ValueError("Future poll")
    members = {}
    for item in record["items"]:
        members.setdefault(item["symbol"], []).append(item)
    counts = dict(PARSED=0, EXPIRED=0, FAILED=0, INVALID=0)
    parsed = []
    for group in members.values():
        item = group[0]
        try:
            state = classify(item, checked, at.astimezone(NY).date())
            if any(candidate != item for candidate in group[1:]):
                state = "INVALID"
            if state == "PARSED":
                item["prior_version"] = previous(folder, checked, item)
                parsed.append(item)
        except (ValueError, TypeError, KeyError, AttributeError):
            state = "INVALID"
        counts[state] += 1
    rows = []
    for topic, target in (("ORDERS", "DOWN"), ("CAPEX", "UP"), ("MARGIN", "DOWN"), ("GUIDANCE", "WITHDRAWAL")):
        cases = []
        for item in parsed:
            leads = [lead for lead in item["leads"] if lead["topic"] == topic]
            if not leads:
                continue
            cue = leads[0]["cue"] if len({lead["cue"] for lead in leads}) == 1 else "MIXED"
            cases.append(dict(symbol=item["symbol"], cue=cue, refs=[lead["locator"] for lead in leads]))
        hits = sum(c["cue"] == target for c in cases)
        rows.append(dict(topic=topic, target=target, hits=hits, silent=len(parsed)-len(cases), cases=cases,
                         percent=round(100*hits/len(parsed), 2) if parsed else None))
    return dict(counts=counts, size=len(members), rows=rows)
