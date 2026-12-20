"""Personal SEC review leads. Never modifies a sealed report or a trading gate."""
from datetime import datetime, timezone
import json
import os
import re
import subprocess
import sys

from aegis.application.us_trial import read, save, digest

VERSION = "filing-v1"
ALLOWED = dict(ORDERS=("TIMING", "END_DEMAND", "SUPPLY"), REVENUE=("VOLUME", "PRICING", "MIX"),
               MARGIN=("INPUT_COST", "MIX", "PRICING"), GUIDANCE=("ASSUMPTIONS", "END_DEMAND", "TIMING"),
               CAPEX=("TIMING", "CAPACITY", "INPUT_COST"))
CUES = ("WITHDRAWAL", "DELAY", "NEGATED", "CONDITIONAL", "MIXED", "DOWN", "UP", "OUTLOOK", "MENTION")


def identity(item):
    if (item["status"] != "REVIEW_REQUIRED" or not re.fullmatch("[0-9a-f]{64}", item["digest"])
            or not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", item["accession"])
            or not re.fullmatch(r"https://www\.sec\.gov/Archives/edgar/data/[0-9]+/"
                                + item["accession"].replace("-", "") + r"/[\w.\-]+", item["source"])):
        raise ValueError("Untrusted filing")
    return digest([item[k] for k in ("symbol","source","accession","digest")])


def location(base, item):
    return base/"filing-review"/identity(item)/(VERSION+".json")


def candidate(item, at):
    when = datetime.fromisoformat(item["retrieved"])
    if not datetime.fromisoformat(item["accepted"]) <= when <= at:
        return None
    if item.get("extractor") != "sec-leads-v1" or not item.get("leads"):
        return None
    valid = [lead for lead in item["leads"] if lead["topic"] in ALLOWED and lead["cue"] in CUES
             and re.fullmatch(r"block [0-9]+, sentence [0-9]+", lead["locator"])
             and re.fullmatch(r"[0-9a-f]{64}", lead["evidence"])]
    if not valid:
        return None
    lead = min(valid, key=lambda x: CUES.index(x["cue"]))
    return {k: lead[k] for k in ("topic", "cue", "locator", "evidence")}


def propose(markers):
    child = subprocess.run([sys.executable, "-B", "-m", "hermes_research.us_debate"],
                           input=json.dumps(markers), text=True, capture_output=True, timeout=32,
                           check=True, env={"PYTHONPATH":os.getenv("PYTHONPATH", "")})
    return json.loads(child.stdout)


def matches(pair, topic):
    return (pair["main"] in ALLOWED[topic] and pair["rival"] in ALLOWED[topic]
            and pair["main"] != pair["rival"])


def research(base, record, ask=propose):
    now = datetime.now(timezone.utc)
    if datetime.fromisoformat(record["checked"]) > now:
        return
    work = {}
    for item in record["items"]:
        try:
            path = location(base, item)
            lead = candidate(item, now)
            if lead and not path.exists():
                work[path] = (lead, item)
        except (ValueError, KeyError, TypeError):
            continue
    batch = sorted(work.items(), key=lambda x: (CUES.index(x[1][0]["cue"]),x[1][1]["accepted"]))[:3]
    if not batch:
        return
    markers = [dict(topic=lead["topic"], cue=lead["cue"]) for _,(lead,_) in batch]
    status, elapsed, model = "OFF", None, None
    pairs = [dict(main=ALLOWED[m["topic"]][0], rival=ALLOWED[m["topic"]][1]) for m in markers]
    if ask:
        try:
            output = ask(markers)
            status = output["status"]
            if (status not in ("MATCHED","UNAVAILABLE","CONFLICT")
                    or len(output["pairs"]) != len(batch) or not all(
                        row["ref"] == f"E{i+1}" and matches(row, markers[i]["topic"])
                        for i,row in enumerate(output["pairs"]))
                    or not re.fullmatch("[a-zA-Z0-9._-]{1,100}", output["model"])
                    or type(output["elapsed_ms"]) is not int or output["elapsed_ms"] < 0):
                raise ValueError()
            model, elapsed = output["model"], output["elapsed_ms"]
            if status == "MATCHED":
                pairs = output["pairs"]
        except (ValueError, KeyError, IndexError, TypeError):
            status = "CONFLICT"
        except (OSError, subprocess.SubprocessError):
            status = "UNAVAILABLE"
    for (path,(lead,item)), pair in zip(batch,pairs):
        save(path, dict(session=path.parent.name, edition=VERSION, **lead, status=status,
                        reviewed=False, model=model, batch_ms=elapsed, main=pair["main"], rival=pair["rival"],
                        source=item["source"], accession=item["accession"], filing=item["digest"],
                        retrieved=item["retrieved"], accepted=item["accepted"], symbol=item["symbol"]))


def attach(base, record, at):
    notes = []
    for item in record["items"]:
        try:
            path = location(base,item)
            entry = read(path)
            note = entry["report"]
            if (note["filing"] != item["digest"] or note["accession"] != item["accession"]
                    or note["source"] != item["source"] or note["symbol"] != item["symbol"]
                    or not matches(note, note["topic"]) or note["cue"] not in CUES
                    or not datetime.fromisoformat(note["retrieved"]) <= datetime.fromisoformat(entry["captured"]) <= at):
                continue
            notes.append((item,dict(note,created=entry["captured"])))
        except (ValueError, KeyError, TypeError, OSError):
            continue
    notes.sort(key=lambda x: (CUES.index(x[1]["cue"]),x[1]["accepted"]))
    for item,note in notes[:3]:
        item["research"] = note
    record["backlog"] = max(0,len(notes)-3)
