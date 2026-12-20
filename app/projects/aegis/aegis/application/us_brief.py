"""Append-only research annotations. Neither model output nor hindsight enters the report."""
from datetime import date, datetime
import json
import os
import subprocess
import sys

from aegis.application.us_trial import read, save

VERSION = "checks-v1"
MODEL = "Qwen3.6-35B-A3B-UD-Q2_K_XL"


def evidence(report):
    cutoff = datetime.fromisoformat(report["cutoff"])
    session = date.fromisoformat(report["session"])
    refs = {}
    for key, feed in (("close", ("fred", "SP500")), ("vix", ("cboe", "VIX"))):
        point = report.get(key)
        if not point:
            continue
        if ((point["source"], point["instrument"]) != feed or not point["id"]
                or datetime.fromisoformat(point["available_at"]) > cutoff
                or date.fromisoformat(point["session"]) > session):
            raise ValueError("Invalid citation")
        refs[key] = point["id"]
    fresh = bool("close" in refs and report["close"]["session"] == session.isoformat())
    if fresh != report["daily_current"] or report["mode"] != "RESEARCH_ONLY":
        raise ValueError("Inconsistent evidence")
    direction = next((t["direction"] for t in report["price"]["trends"]
                      if fresh and t["period"] == 50), "UNKNOWN")
    if direction not in ("UP", "DOWN", "UNKNOWN", "TRANSITION"):
        raise ValueError("Invalid trend")
    checks = {}
    if not fresh:
        checks["STALE"] = [refs["close"]] if refs.get("close") else []
    latest = (report.get("cycle") or {}).get("latest") or {}
    if fresh and latest.get("day") == report["session"] and set(latest["events"]) & {"TF", "BF"}:
        checks["INVALIDATED"] = [refs["close"]]
    if "close" in refs:
        checks["TREND"] = [refs["close"]]
        checks["PARTICIPATION"] = [refs["close"]]
    if "vix" in refs:
        checks["VOLATILITY"] = [refs["vix"]]
    return direction, checks


def rank(payload):
    # Fixed executable and module. No shell, source material, project credentials or model tools.
    result = subprocess.run([sys.executable, "-B", "-m", "hermes_research.us_brief"],
                            input=json.dumps(payload), text=True, check=True, timeout=32,
                            capture_output=True, env={"PYTHONPATH": os.getenv("PYTHONPATH", "")})
    return json.loads(result.stdout)


def valid(data, direction, checks):
    order = data["checks"]
    urgent = [k for k in checks if k in ("STALE", "INVALIDATED")]
    return (data["direction"] == direction and type(order) is list and sorted(order) == sorted(checks)
            and order[:len(urgent)] == urgent and data["model"] == MODEL
            and data["status"] in ("VERIFIED", "CONFLICT", "UNAVAILABLE")
            and (data["status"] == "VERIFIED" or order == list(checks))
            and type(data["elapsed_ms"]) is int and data["elapsed_ms"] >= 0)


def location(base, entry):
    report = entry["report"]
    return base / "briefs" / report["session"] / (VERSION+"-"+entry["sha256"]+".json")


def annotate(base, entry, ask=rank):
    path = location(base, entry)
    if path.exists():
        return
    direction, checks = evidence(entry["report"])
    result = dict(direction=direction, checks=list(checks), status="UNAVAILABLE",
                  elapsed_ms=0, model=MODEL)
    try:
        reply = ask(dict(direction=direction, checks=list(checks)))
        if valid(reply, direction, checks):
            result = {key: reply[key] for key in result}
        else:
            result["status"] = "CONFLICT"
    except (ValueError, KeyError, TypeError):
        result["status"] = "CONFLICT"
    except (subprocess.SubprocessError, OSError):
        pass
    save(path, dict(session=entry["report"]["session"], edition=path.stem,
                    snapshot=entry["sha256"], **result))


def with_brief(base, entry):
    """Re-resolve all references and rules at display time. Fail closed on the overlay only."""
    try:
        direction, checks = evidence(entry["report"])
    except (ValueError, TypeError, KeyError):
        return dict(entry, brief=None)
    meta = dict(status="OFF", created=None)
    order = list(checks)
    try:
        note = read(location(base, entry))
        data = note["report"]
        if (data["snapshot"] != entry["sha256"] or not valid(data, direction, checks)
                or datetime.fromisoformat(note["captured"]) < datetime.fromisoformat(entry["captured"])):
            raise ValueError("Invalid annotation")
        order = data["checks"]
        meta = dict(created=note["captured"], status=data["status"], model=MODEL,
                    elapsed_ms=data["elapsed_ms"])
    except FileNotFoundError:
        pass
    except (ValueError, TypeError, KeyError, OSError):
        meta["status"] = "INVALID"
    cards = [dict(code=key, refs=checks[key]) for key in order]
    return dict(entry, brief=dict(version=VERSION, direction=direction, cards=cards, **meta))
