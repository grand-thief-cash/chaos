"""Research-only cross-source explanations. No free text or licensed numerical series in prompts."""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time

from .us_agent import ENDPOINT, MODEL
from .us_delivery import digest, stamp, project

VERSION = "questions-v1"
PROMPT = """You are the skeptical research editor. Review each independent evidence group.
The tags are observations, never causal claims. A policy announcement is not implementation.
Consider each competing mechanism. Choose a plausible main mechanism and the strongest
different rival, then choose the most discriminating follow-up from checks.
Return only a JSON array in the given order. Echo the id and refs exactly.
Each row must contain only id, refs, main, rival, check. Use exact strings from the row.
No narrative or trading action. /no_think
"""
OPTIONS = {
    "BREADTH": (["CONCENTRATION", "ROTATION", "CATCH_UP"], ["SECTORS", "EQUAL_WEIGHT"]),
    "POLICY": (["TRANSMISSION", "RISK_APPETITE", "REFINANCING"], ["SPREAD", "FACILITY"]),
    "CREDIT": (["TRANSMISSION", "REFINANCING", "RISK_APPETITE"], ["SPREAD", "FACILITY"]),
    "RISK": (["HEDGE", "REFINANCING", "RISK_APPETITE"], ["VOLATILITY", "SPREAD"]),
    "STYLE": (["CONCENTRATION", "ROTATION", "DURATION"], ["RELATIVE", "SECTORS"]),
    "ISSUERS": (["END_DEMAND", "MIX", "TIMING"], ["DISCLOSURES", "ORDERS"]),
}


def collect(entry, filings=None):
    doc = project(entry)
    report = entry["report"]
    day, cutoff = doc["session"], stamp(doc["cutoff"])
    ctx = report["context"]
    etf, hy, fed = ctx["etf"], ctx["hy"], ctx["policy"]
    refs, groups, gaps = {}, [], []
    def add(kind, tags, evidence):
        choices, checks = OPTIONS[kind]
        groups.append(dict(id=kind, tags=tags, refs=evidence, options=choices.copy(), checks=checks.copy()))
    if doc["current"] and doc["trends"].get("50") in ("UP","DOWN","TRANSITION"):
        refs["P"] = report["close"]["id"]
    else:
        gaps.append("SPX")
    rows = {}
    if etf.get("status") == "AVAILABLE" and etf.get("session") == day and etf.get("mode") == "OBSERVED":
        rows = {r["symbol"]:r for r in etf["rows"] if r["status"] == "VERIFIED_ACTIONS"
                and etf.get("evidence",{}).get(r["symbol"])}
    sec, ew = etf.get("sec50"), rows.get("RSP",{}).get("rs20")
    if sec is not None and ew is not None and "SPY" in rows:
        refs["E"] = digest(etf["evidence"])
        tags = ["FEW_SECTORS" if sec <= 6 else "BROAD_SECTORS" if sec >= 8 else "MIXED_SECTORS",
                "EQUAL_LAGS" if ew <= -2 else "EQUAL_LEADS" if ew >= 0 else "EQUAL_MIXED"]
        if "P" in refs:
            tags.append("INDEX_"+doc["trends"]["50"])
        if sec <= 6 or ew <= -2 or (sec >= 8 and "INDEX_DOWN" in tags):
            add("BREADTH",tags,["P","E"] if "P" in refs else ["E"])
        q, small = (rows.get(s,{}).get("rs20") for s in ("QQQ","IWM"))
        if q is not None and small is not None and (q > 0 > small or small > 0 > q):
            add("STYLE",["GROWTH_LEADS" if q>0 else "SMALL_LEADS"],["E"])
    else:
        gaps.append("ETF")
    if (hy.get("id") and not hy.get("stale") and not ctx.get("hy_error")
            and hy.get("delta_bp") is not None and hy["session"] <= day
            and stamp(hy["available_at"]) <= cutoff):
        refs["C"] = hy["id"]
        widening = hy["delta_bp"] > 0
        if (fed.get("status") == "AVAILABLE" and fed.get("action") in ("CUT","HIKE","HOLD")
                and fed.get("lower_observation_id") and fed.get("upper_observation_id")
                and stamp(fed["available_at"]) <= cutoff and stamp(fed["announced_at"]) <= cutoff
                and 0 <= (date.fromisoformat(hy["session"])-stamp(fed["announced_at"]).date()).days <= 45):
            refs["F"] = digest([fed["lower_observation_id"],fed["upper_observation_id"]])
            add("CREDIT",["ANNOUNCED_"+fed["action"],"WIDENING" if widening else "NOT_WIDER"],["F","C"])
        else:
            gaps.append("POLICY_WINDOW")
        vol = report.get("volatility") or {}
        if (report.get("vix") and report["vix"]["session"] == day and vol.get("change5") is not None
                and (widening and vol["change5"]<0 or not widening and vol["change5"]>0)):
            refs["V"] = report["vix"]["id"]
            add("RISK",["WIDENING" if widening else "NOT_WIDER",
                        "VOL_RISING" if vol["change5"]>0 else "VOL_FALLING"],["C","V"])
    else:
        gaps.append("CREDIT")
    if ("F" not in refs and fed.get("status")=="AVAILABLE" and fed.get("action") in ("HIKE","CUT","HOLD")
            and fed.get("lower_observation_id") and fed.get("upper_observation_id")
            and stamp(fed["available_at"])<=cutoff and stamp(fed["announced_at"])<=cutoff
            and 0 <= (date.fromisoformat(day)-stamp(fed["announced_at"]).date()).days <= 45):
        refs["F"] = digest([fed["lower_observation_id"],fed["upper_observation_id"]])
        add("POLICY", ["ANNOUNCED_"+fed["action"],"NO_MATCHED_CREDIT"], ["F"])
    # Issuers are independent leads only. No inference about comparability or aggregate earnings.
    leads = {}
    if filings and stamp(filings["checked"]) <= cutoff:
        for item in filings["items"]:
            if item.get("status")!="REVIEW_REQUIRED" or item.get("extractor")!="sec-leads-v1":
                continue
            if not stamp(item["accepted"]) <= stamp(item["retrieved"]) <= stamp(filings["checked"]):
                continue
            if not 0 <= (cutoff-stamp(item["accepted"])).days <= 60:
                continue
            for lead in item.get("leads") or []:
                if lead["topic"]=="ORDERS" and lead["cue"] in ("DELAY","UP","DOWN"):
                    leads.setdefault(item["symbol"], (lead["cue"],item["digest"],lead["evidence"]))
    if "UP" in [v[0] for v in leads.values()] and any(v[0] in ("DELAY","DOWN") for v in leads.values()):
        names = sorted(leads)
        for key,sign in (("A",True),("B",False)):
            data = next(leads[n] for n in names if (leads[n][0]=="UP")==sign)
            refs[key] = digest(data[1:])
        add("ISSUERS",["OPPOSING_ORDER_CUES","UNVERIFIED"],["A","B"])
    else:
        gaps.append("COMPARABLE_FILINGS")
    groups.sort(key=lambda r: ["CREDIT","RISK","BREADTH","ISSUERS","STYLE","POLICY"].index(r["id"]))
    return groups[:3], refs, gaps, len(groups[3:])

def invoke(prompt, endpoint=ENDPOINT):
    with tempfile.TemporaryDirectory() as work:
        env = dict(US_LOCAL_ENDPOINT=endpoint, HOME=work, HERMES_HOME=work+"/profile", PATH="/usr/local/bin:/usr/bin:/bin",
                   NO_PROXY="*", PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run(["/opt/hermes/.venv/bin/python","-B",str(Path(__file__).with_name("us_agent.py"))],
                                env=env, cwd=work, input=prompt, text=True, check=True,
                                capture_output=True, timeout=72)
        return json.loads(result.stdout)


def research(entry, filings=None, ask=invoke):
    groups, refs, gaps, hidden = collect(entry,filings)
    prompt = PROMPT + json.dumps(groups, sort_keys=True)
    default = [dict(id=g["id"], refs=g["refs"], main=g["options"][0],
                    rival=g["options"][1], check=g["checks"][0]) for g in groups]
    cards = default
    status = "INSUFFICIENT" if not groups else "TEMPLATE"
    audit = {}
    started = time.monotonic()
    if groups and ask:
        try:
            result = ask(prompt)
            rows = result["decisions"]
            if (result["model"] != MODEL or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", result["session"])
                    or not all(type(result[k]) is int and result[k]>0 for k in ("calls","tokens"))
                    or type(rows) is not list or len(rows)!=len(groups)):
                raise ValueError()
            for row,group in zip(rows,groups):
                if (set(row) != {"id","refs","main","rival","check"} or row["id"] != group["id"]
                        or row["refs"] != group["refs"] or row["main"] == row["rival"]
                        or not all(row[k] in group["options"] for k in ("main","rival"))
                        or row["check"] not in group["checks"]):
                    raise ValueError()
            cards, status = rows, "HERMES"
            audit = {k:result[k] for k in ("session","calls","tokens")}
        except (TypeError,ValueError,KeyError,IndexError):
            status = "CONFLICT"
        except (subprocess.SubprocessError,OSError):
            status = "UNAVAILABLE"
    return dict(version=VERSION, snapshot=entry["sha256"], rules=entry["report"]["rules"],
                cutoff=entry["report"]["cutoff"], created=datetime.now(timezone.utc).isoformat(),
                references=refs, gaps=gaps, hidden=hidden, status=status, reviewed=False,
                cards=[dict(row,tags=group["tags"]) for row,group in zip(cards,groups)],
                audit=dict(audit,model=MODEL, prompt=sha256(prompt.encode()).hexdigest(),
                           elapsed_ms=round(1000*(time.monotonic()-started))))

def validate(entry, note):
    doc = project(entry)
    if (note["version"] != VERSION or note["snapshot"] != doc["snapshot"] or note["rules"] != doc["rules"]
            or note["cutoff"] != entry["report"]["cutoff"] or note["reviewed"] is not False
            or not stamp(entry["captured"]) <= stamp(note["created"]) <= datetime.now(timezone.utc)
            or note["status"] not in ("HERMES","CONFLICT","UNAVAILABLE","INSUFFICIENT","TEMPLATE")
            or len(note["cards"])>3):
        raise ValueError("Mismatched research receipt")
    if note["status"]=="HERMES" and (not note["audit"].get("session") or not note["audit"].get("tokens")):
        raise ValueError("Missing agent trace")
    for row in note["cards"]:
        choices,checks=OPTIONS[row["id"]]
        if (row["main"] not in choices or row["rival"] not in choices or row["main"]==row["rival"]
                or row["check"] not in checks or not row["refs"]
                or any(key not in note["references"] for key in row["refs"])):
            raise ValueError("Invalid explanation")
    return note
