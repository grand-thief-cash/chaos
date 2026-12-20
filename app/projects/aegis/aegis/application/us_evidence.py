"""Optional, reviewed market context. Always use receipt time, never a backdated file."""
from datetime import datetime, timedelta, timezone
import json
from math import isfinite
import sys

from aegis.domain.us_cash_calendar import NY, is_cash_session
from aegis.domain.us_inquiries import identify, code


def validate(item, session, cutoff):
    key, value = item["field"], item["value"]
    if key in ("support", "cuts"):
        if type(value) is not bool:
            raise ValueError("Expected a reviewed boolean")
    elif key in ("real20", "b50"):
        if type(value) not in (int, float) or not isfinite(value) or (key == "b50" and not 0 <= value <= 100):
            raise ValueError("Invalid numeric observation")
    else:
        raise ValueError("Unknown field")
    if (item["session"] != session or item["reviewed"] is not True or not item["source"].startswith("https://")
            or not all(isinstance(item[k], str) and item[k].strip() and len(item[k]) <= 500
                       for k in ("basis", "source", "locator", "reviewer"))):
        raise ValueError("Review and reference required")
    published, effective = (datetime.fromisoformat(item[k]) for k in ("published", "effective"))
    if (published > cutoff or effective > cutoff or effective.astimezone(NY).date().isoformat() > session
            or key == "b50" and (item.get("historical_members") is not True or item.get("coverage_ok") is not True)):
        raise ValueError("Unavailable evidence")
    return dict(value=value, id=code(item), source=item["source"], locator=item["locator"],
                basis=item["basis"], effective=item["effective"], published=item["published"])


def register(base, item):
    from aegis.application.us_trial import save, read
    now = datetime.now(timezone.utc)
    day = now.astimezone(NY).date()
    if not base or not is_cash_session(day):
        raise ValueError("Local trial on a cash session required")
    validate(item, day.isoformat(), now)
    path = base/"reviewed"/day.isoformat()/(item["field"]+".json")
    payload = dict(session=day.isoformat(), edition=item["field"], item=item)
    save(path, payload)
    if read(path)["report"] != payload:
        raise ValueError("An existing review cannot be replaced")


def supplemental(base, session, cutoff):
    from aegis.application.us_trial import read
    result = {}
    for key in ("support", "cuts", "real20", "b50"):
        try:
            entry = read(base/"reviewed"/session/(key+".json"))
            when = datetime.fromisoformat(entry["captured"])
            item = entry["report"]["item"]
            if item["field"] == key and when <= cutoff and when.astimezone(NY).date().isoformat() == session:
                result[key] = dict(validate(item, session, when), received=entry["captured"])
        except (KeyError, ValueError, TypeError, OSError, AttributeError, OverflowError):
            continue
    return result


def orders(base, cutoff, versions):
    from aegis.application.us_themes import classify
    from aegis.application.us_filing_study import identity
    for path in sorted((base/"sec").glob("20*T*Z.json"), reverse=True):
        record = json.loads(path.read_text())
        checked = datetime.fromisoformat(record["checked"])
        if checked > cutoff:
            continue
        if cutoff - checked > timedelta(hours=12):
            break
        result = {}
        for item in record["items"]:
            if classify(item, checked, cutoff.astimezone(NY).date()) != "PARSED":
                continue
            versions[item["accession"]] = identity(item)
            leads = [v for v in item.get("signals", item["leads"]) if v["topic"] == "ORDERS"]
            if len(leads) == 1 and leads[0]["cue"] in ("UP","DOWN","DELAY"):
                result[item["symbol"]] = dict(symbol=item["symbol"], id=identity(item), source=item["source"],
                    accession=item["accession"], retrieved=item["retrieved"], **leads[0])
        return list(result.values())
    return []


def research(report, base, cutoff):
    extra = supplemental(base, report["session"], cutoff) if base else {}
    versions = {}
    try:
        issuers = orders(base, cutoff, versions) if base else []
    except (ValueError, TypeError, KeyError, OSError, AttributeError):
        issuers = []
    return dict(identify(report, extra, issuers), versions=versions)


if __name__ == "__main__":
    from aegis.application.us_trial import home
    register(home(), json.load(sys.stdin))
