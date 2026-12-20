"""Read the free Nasdaq Trader trade halt feed. Review only, never a trading permission."""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import re
from xml.etree import ElementTree as ET

import requests

from artemis.services.us_filings import HOME, _save
from artemis.services.us_research_settings import setting
from artemis.services.us_risk_sources import NY

URL = "https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts"
NS = "{http://www.nasdaqtrader.com/}"
CODES = {"MWC0": "CARRY", "MWC1": "LEVEL1", "MWC2": "LEVEL2", "MWC3": "LEVEL3", "MWCQ": "RESUMPTION"}


def parse(body, now):
    if len(body) > 3_000_000 or b"<!DOCTYPE" in body.upper() or b"\0" in body:
        raise ValueError("Invalid XML")
    root = ET.fromstring(body)
    channel = root.find("channel")
    if (root.tag != "rss" or channel is None or channel.findtext("title") != "NASDAQTrader.com"
            or channel.findtext("description") != "NASDAQ Trade Halts"):
        raise ValueError("Unexpected feed")
    published = parsedate_to_datetime(channel.findtext("pubDate"))
    if not published.tzinfo or not -timedelta(minutes=2) <= now-published <= timedelta(hours=2):
        raise ValueError("Check source clock")
    items = channel.findall("item")
    if len(items) != int(channel.findtext(NS+"numItems")):
        raise ValueError("Truncated feed")
    unique = set()
    groups = {}
    incomplete = 0
    for item in items:
        def field(key):
            return (item.findtext(NS+key) or "").strip()
        code = field("ReasonCode")
        symbol = field("IssueSymbol")
        try:
            day = datetime.strptime(field("HaltDate"), "%m/%d/%Y").date()
            clock = datetime.strptime(field("HaltTime").split(".")[0], "%H:%M:%S").time()
            at = datetime.combine(day, clock, NY)
            if (not symbol or not re.fullmatch(r"[A-Z0-9]{1,12}", code)
                    or at > published+timedelta(minutes=2)):
                raise ValueError("Incomplete entry")
        except ValueError:
            incomplete += 1
            continue
        key = (symbol, at, code)
        if key in unique:
            continue
        unique.add(key)
        if code in CODES:
            # One exchange-wide event may appear on many different symbols.
            groups.setdefault((code, at), set()).add(symbol)
    notices = [dict(code=code, kind=CODES[code], halt_at=at.isoformat(), affected=len(symbols))
               for (code, at), symbols in sorted(groups.items(), key=lambda row: row[0][1])]
    return dict(checked=now.isoformat(), published=published.isoformat(), status="PARTIAL" if incomplete
                else "REVIEW_REQUIRED" if notices else "OBSERVED", records=len(unique),
                incomplete=incomplete, notices=notices)


def collect():
    if setting("ARTEMIS_NASDAQ_HALTS") != "pilot":
        return "DISABLED"
    try:
        return refresh()
    except Exception:
        return "UNAVAILABLE"


def refresh():
    import fcntl
    import json
    folder = HOME.parent / "halts"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest = folder / "latest.json"
    with (folder / "poll.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        now = datetime.now(timezone.utc)
        if dest.exists():
            prior = json.loads(dest.read_text())
            cooldown = timedelta(days=1) if prior["status"] == "ACCESS_LIMIT" else timedelta(minutes=5)
            if now-datetime.fromisoformat(prior["checked"]) < cooldown:
                return "RECENT"
        state = dict(checked=now.isoformat(), status="UNAVAILABLE", notices=[])
        try:
            with requests.get(URL, timeout=(4, 8), stream=True, allow_redirects=False,
                              headers={"User-Agent": "ChaosWorkbench/1.0 Personal research RSS reader"}) as r:
                if r.status_code in (401, 402, 403, 429):
                    state["status"] = "ACCESS_LIMIT"
                elif r.status_code == 200:
                    body = bytearray()
                    for block in r.iter_content(65536):
                        body.extend(block)
                        if len(body) > 3_000_000:
                            raise ValueError("Oversize")
                    state = parse(bytes(body), datetime.now(timezone.utc))
        except (ValueError, TypeError, OverflowError, ET.ParseError):
            state["status"] = "INVALID"
        except requests.RequestException:
            pass
        _save(folder / (now.strftime("%Y%m%dT%H%M%S%fZ")+".json"), state)
        _save(dest, state)
        return state["status"]
