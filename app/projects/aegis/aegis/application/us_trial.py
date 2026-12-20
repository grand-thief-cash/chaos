"""Private single-host trial. Saving a late report never makes it on time."""
from datetime import datetime, time, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile

from fastapi.encoders import jsonable_encoder

from aegis.application.us_price_report import price_report
from aegis.application.us_research import ETF_POOL, session_window
from aegis.domain import us_narrowing
from aegis.domain.us_cash_calendar import NY, close_hour, is_cash_session


def home():
    if os.environ.get("AEGIS_US_LOCAL_TRIAL") == "1":
        return Path.home() / ".local/share/chaos/us-research"
    return None


def digest(report):
    raw = json.dumps(report, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def save(path, report):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    record = dict(report=report, sha256=digest(report), captured=datetime.now(timezone.utc).isoformat())
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        try:
            json.dump(record, tmp, allow_nan=False)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name, path)
        except FileExistsError:
            pass
        finally:
            os.unlink(tmp.name)


def read(path):
    entry = json.loads(path.read_text())
    report = entry["report"]
    if digest(report) != entry["sha256"] or path.parent.name != report["session"]:
        raise ValueError("Snapshot mismatch")
    if path.stem != report["edition"] and not (
            report["edition"] == "latest" and path.stem == revision(report)):
        raise ValueError("Edition mismatch")
    return entry


def revision(report):
    return "revision-" + digest({k: v for k, v in report.items() if k not in ("cutoff", "edition", "narrowing")})


def cutoffs(day):
    return {"preliminary": datetime.combine(day, time(close_hour(day)), NY) + timedelta(minutes=30),
            "archive": datetime.combine(day, time(20, 30), NY)}


def report_deadlines(start, end):
    """Only extra local report reads. Regular polling stays on its existing interval."""
    if home() is None:
        return []
    day = start.astimezone(NY).date()
    last = end.astimezone(NY).date()
    result = []
    while day <= last:
        if is_cash_session(day):
            result.extend(t.astimezone(timezone.utc) for t in cutoffs(day).values() if start < t <= end)
        day += timedelta(days=1)
    return result


async def capture(service, at):
    base = home()
    if base is None:
        return
    day = session_window(at, 1)[0]
    folder = base / "reports" / day.isoformat()
    for edition, deadline in cutoffs(day).items():
        if deadline > at:
            return
        path = folder / (edition + ".json")
        if not path.exists():
            report = await price_report(service, day, edition, at)
            if edition == "archive":
                report["narrowing"] = us_narrowing.candidate(report)
            save(path, jsonable_encoder(report))
    # Compare content, not the advancing clock. Do not overwrite either fixed edition.
    archive = read(folder / "archive.json")["report"]
    latest = jsonable_encoder(await price_report(service, day, "latest", at))
    name = revision(latest)
    path = folder / (name + ".json")
    if name != revision(archive) and not path.exists():
        save(path, latest)
    if os.getenv("AEGIS_US_BRIEF") == "1":
        import asyncio
        from aegis.application.us_brief import annotate
        await asyncio.to_thread(annotate, base, read(folder / "archive.json"))
    if (base/"sec/latest.json").is_file():
        import asyncio
        from aegis.application.us_filing_study import research, propose
        record = json.loads((base/"sec/latest.json").read_text())
        await asyncio.to_thread(research, base, record, propose if os.getenv("AEGIS_US_BRIEF") == "1" else None)


def etf_core(report):
    etf = report["context"]["etf"]
    rows = etf.get("rows", [])
    return (etf.get("status") == "AVAILABLE" and etf.get("sec50") is not None
            and len(rows) == len(ETF_POOL) and {r["symbol"] for r in rows} == set(ETF_POOL)
            and all(r["status"] == "VERIFIED_ACTIONS" and r.get("daily_pct") is not None
                    and r.get("rs20") is not None for r in rows))


def price_core(report):
    return (report["daily_current"] and not report.get("errors", {}).get("spx")
            and any(t["period"] == 50 and t["direction"] in ("UP", "DOWN", "TRANSITION")
                    for t in report["price"]["trends"]))


def core(report):
    return price_core(report) and etf_core(report)


def readiness(rows):
    """Report the PRD's rolling denominators without assuming pre-trial availability."""
    due = [row for row in rows if row["archive"]["status"] != "PENDING"][:20]
    saved = [row["archive"] for row in due if row["archive"]["status"] == "SAVED"]
    timely = sum(item["on_minute"] for item in saved)
    same = [item for item in saved if item["same_day"]]
    complete = sum(item["core"] for item in same)
    covered = len(due) == 20 and any(r["archive"]["status"] != "MISSING" for r in due[19:])
    return dict(due=len(due), archived=len(saved), same_day=len(same), on_minute=timely,
                price=sum(item["price"] for item in same), etf=sum(item["etf"] for item in same),
                core=complete, revisions=sum(row["revisions"] > 0 for row in due),
                quantitative="COLLECTING" if not covered else
                "THRESHOLDS_MET" if timely >= 19 and complete >= 18 else "BELOW_TARGET",
                announcements=None, review_minutes=None, release="RESEARCH_ONLY")


def archived_spx(report, due):
    from math import isfinite
    p = report.get("close") or {}
    try:
        if (report["daily_current"] and not report.get("errors", {}).get("spx")
                and p["session"] == report["session"] and p["instrument"] == "SP500"
                and p["source"] == "fred" and datetime.fromisoformat(p["available_at"]) <= due
                and type(p["value"]) in (int,float) and isfinite(p["value"]) and p["value"]>0):
            return p["value"]
    except (TypeError, ValueError, KeyError, OverflowError):
        pass
    return None


def trial(at):
    base = home()
    if base is None:
        return {"enabled": False}
    from aegis.application.us_halts import halt_status
    result = dict(enabled=True, sessions=[], sec=None, halts=halt_status(base, at))
    try:
        record = json.loads((base / "sec/latest.json").read_text())
        checked = datetime.fromisoformat(record["checked"])
        if timedelta(0) <= at - checked <= timedelta(hours=12):
            from aegis.application.us_filing_study import attach
            attach(base, record, at)
            result["sec"] = record
            from aegis.application.us_themes import themes
            record["themes"] = themes(base / "sec", record, at)
    except (OSError, KeyError, ValueError, TypeError):
        pass
    evidence, closes = {}, {}
    for day in session_window(at, 21):
        folder = base / "reports" / day.isoformat()
        row = dict(session=day.isoformat(), revisions=len(list(folder.glob("revision-*.json"))))
        for edition, due in cutoffs(day).items():
            if due > at:
                row[edition] = {"status": "PENDING"}
                continue
            try:
                saved = read(folder / (edition + ".json"))
                delay = (datetime.fromisoformat(saved["captured"]) - due).total_seconds()
                if delay < 0:
                    raise ValueError("Premature capture")
                if datetime.fromisoformat(saved["captured"]) > at:
                    raise ValueError("Future capture")
                row[edition] = dict(status="SAVED", captured=saved["captured"],
                                    on_minute=delay < 60,
                                    same_day=datetime.fromisoformat(saved["captured"]).astimezone(NY).date() == day,
                                    price=price_core(saved["report"]), etf=etf_core(saved["report"]),
                                    delay_seconds=round(delay), core=core(saved["report"]))
                if edition == "archive" and datetime.fromisoformat(saved["captured"]).astimezone(NY).date() == day:
                    report = saved["report"]
                    etf = report["context"]["etf"]
                    ew = next((r["rs20"] for r in etf.get("rows", []) if r["symbol"] == "RSP"), None)
                    if (report.get("mode") != "RESEARCH_ONLY" or
                            datetime.fromisoformat(report["cutoff"]) != due):
                        continue
                    if (etf.get("status") == "AVAILABLE" and etf.get("session")==day.isoformat()
                            and etf.get("mode")=="OBSERVED" and any(r["symbol"]=="RSP"
                            and r.get("status")=="VERIFIED_ACTIONS" for r in etf.get("rows", []))):
                        evidence[day.isoformat()] = (etf.get("sec50"), ew)
                    value = archived_spx(report, due)
                    if value is not None:
                        closes[day.isoformat()] = value
                    if (report.get("narrowing") or {}).get("rule") == us_narrowing.RULE:
                        row["narrowing"] = report["narrowing"]
            except FileNotFoundError:
                row[edition] = {"status": "MISSING"}
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                row[edition] = {"status": "INVALID"}
        result["sessions"].append(row)
    result["readiness"] = readiness(result["sessions"])
    result["sessions"] = result["sessions"][:20]
    window = [row for row in reversed(result["sessions"]) if row["archive"]["status"] != "PENDING"]
    for i, row in enumerate(window):
        if "narrowing" in row:
            observation = row["narrowing"]
            following = window[i+1:i+11]
            observation.update(us_narrowing.evaluate([evidence.get(d["session"]) for d in following]))
            observation.update(elapsed=len(following), spx_pct=None)
            if len(following)==10:
                observation["end"] = following[-1]["session"]
                first, last = closes.get(row["session"]), closes.get(observation["end"])
                if first and last:
                    observation["spx_pct"] = (last/first - 1)*100
    return result
