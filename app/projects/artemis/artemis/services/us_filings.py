"""Optional personal watch list. The attachments stay at SEC, never in a prompt."""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time

from bs4 import BeautifulSoup
import requests

from artemis.services.us_research_settings import setting
from artemis.services import us_filing_leads

WATCH = {"PFE": 78003, "MSFT": 789019, "AAPL": 320193, "JPM": 19617, "WMT": 104169}
HOME = Path.home() / ".local/share/chaos/us-research/sec"
SEC = "https://www.sec.gov"


class Blocked(Exception):
    pass


def _fetcher(contact):
    client = requests.Session()
    client.trust_env = False
    client.headers.update({"User-Agent": "Chaos Workbench Personal Research " + contact})

    def fetch(url):
        time.sleep(.6)
        with client.get(url, timeout=(4, 8), allow_redirects=False, stream=True) as response:
            if response.status_code in (403, 429):
                raise Blocked()
            if response.status_code != 200:
                raise ValueError("Source unavailable")
            body = bytearray()
            for chunk in response.iter_content(65536):
                body.extend(chunk)
                if len(body) > 6_000_000:
                    raise ValueError("Oversize")
            return bytes(body)
    return fetch


def watchlist(mode):
    if mode == "pilot":
        return WATCH.copy()
    if mode != "extended":
        return {}
    from artemis.core.config_manager import cfg_mgr
    companies = cfg_mgr.task_variant("OPPORTUNITY_US_CAPEX", {}).get("companies")
    if not companies:
        raise ValueError("Missing SEC company configuration")
    result = WATCH.copy()
    for company in companies:
        symbol, number = company["symbol"], str(company["cik"])
        if not re.fullmatch(r"[A-Z][A-Z.-]{0,9}", symbol) or not re.fullmatch(r"[0-9]{1,10}", number):
            raise ValueError("Invalid issuer")
        cik = int(number)
        if not cik or result.setdefault(symbol, cik) != cik or list(result.values()).count(cik) != 1:
            raise ValueError("Ambiguous issuer")
    return result


def filing(payload, symbol, watch=None):
    data = json.loads(payload)
    if int(data["cik"]) != (WATCH if watch is None else watch)[symbol] or symbol not in data["tickers"]:
        raise ValueError("Issuer mismatch")
    rows = data["filings"]["recent"]
    for i, form in enumerate(rows["form"]):
        if form not in ("8-K", "8-K/A") or "2.02" not in rows["items"][i].replace(" ", "").split(","):
            continue
        acc = rows["accessionNumber"][i]
        if not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", acc):
            raise ValueError("Invalid accession")
        at = datetime.fromisoformat(rows["acceptanceDateTime"][i].replace("Z", "+00:00"))
        if at.tzinfo is None or at > datetime.now(timezone.utc):
            raise ValueError("Invalid filing time")
        return dict(symbol=symbol, accession=acc, form=form, accepted=at.isoformat())
    raise ValueError("No current filing")


def exhibit(index, directory):
    for row in BeautifulSoup(index, "html.parser").select("table.tableFile tr"):
        cells = row.find_all("td")
        if len(cells) < 4 or not re.fullmatch(r"EX-99(?:\.0?1)?", cells[3].get_text(strip=True)):
            continue
        for link in cells[2].select("a[href]"):
            path = link["href"]
            if re.fullmatch(re.escape(directory) + r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*\.html?", path):
                return SEC + path
    raise ValueError("No supported exhibit")


def guidance(html):
    # Only paired ranges on one row or two adjacent rows. No inference from single figures.
    numbers = r"\$([0-9]+(?:\.[0-9]+)?) (?:to|[-–]) \$([0-9]+(?:\.[0-9]+)?)"
    claims = {}
    for i, table in enumerate(BeautifulSoup(html, "html.parser").find_all("table"), 1):
        rows = [" ".join(" ".join(row.stripped_strings).split()) for row in table.find_all("tr")]
        for j, text in enumerate(rows, 1):
            locator = f"table {i}, row {j}"
            if j < len(rows) and rows[j].lower().startswith("(previously "):
                text += " " + rows[j]
                locator += f"-{j + 1}"
            for label, unit, suffix in [
                (r"(?:Revenues?|Net sales)", "USD billion", " billion"),
                (r"(?:Revenues?|Net sales)", "USD million", " million"),
                (r"Adjusted(?: \([0-9]+\))? (?:Diluted )?EPS", "USD/share non-GAAP", "")
            ]:
                match = re.fullmatch(label + " " + numbers + suffix +
                                     r" \(previously " + numbers + suffix + r"\)", text, re.I)
                if not match:
                    continue
                low, high, old_low, old_high = map(Decimal, match.groups())
                if low > high or old_low > old_high or any(u.split()[0] == unit.split()[0] for u in claims):
                    return []
                claims[unit] = dict(locator=locator, unit=unit,
                                    current=[str(low), str(high)], prior=[str(old_low), str(old_high)],
                                    delta=str((low + high - old_low - old_high) / 2))
    return list(claims.values())


def _save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
        json.dump(data, tmp, allow_nan=False)
    os.replace(tmp.name, path)


def refresh(fetch, folder, now, *, watch=None):
    watch = WATCH if watch is None else watch
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    last = folder / "latest.json"
    prior = json.loads(last.read_text()) if last.exists() else {}
    if prior and (now - datetime.fromisoformat(prior["started"])).total_seconds() < 3300:
        return "RECENT"
    items = []
    blocked = False
    for symbol, cik in watch.items():
        item = dict(symbol=symbol, status="NOT_POLLED" if blocked else "UNAVAILABLE")
        items.append(item)
        if blocked:
            continue
        try:
            item.update(filing(fetch(f"https://data.sec.gov/submissions/CIK{cik:010}.json"), symbol, watch))
            acc = item["accession"]
            directory = f"/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
            item["index"] = SEC + directory + acc + "-index.html"
            item["status"] = "INDEX_ONLY"
            cached = next((row for row in prior.get("items", []) if row.get("accession") == acc
                           and row.get("symbol") == symbol and row.get("status") == "REVIEW_REQUIRED"), None)
            if cached and cached.get("ranges") == "paired-v2" and "signals" in cached and (now - datetime.fromisoformat(cached["retrieved"])).total_seconds() < 86400:
                item.update(cached)
                continue
            url = exhibit(fetch(item["index"]), directory)
            body = fetch(url)
            if b"<html" not in body[:4096].lower():
                raise ValueError("Not HTML")
            try:
                signals = us_filing_leads.signals(body)
                leads = us_filing_leads.shortlist(signals)
            except (ValueError, TypeError, RecursionError):
                signals = leads = None
            item.update(signals=signals, ranges="paired-v2", leads=leads, extractor=us_filing_leads.VERSION, source=url, retrieved=datetime.now(timezone.utc).isoformat(),
                        digest=hashlib.sha256(body).hexdigest(), status="REVIEW_REQUIRED",
                        claims=guidance(body))
        except Blocked:
            item["status"] = "ACCESS_LIMIT"
            blocked = True
        except (ValueError, KeyError, IndexError, TypeError, requests.RequestException):
            continue
    record = dict(started=now.isoformat(), checked=datetime.now(timezone.utc).isoformat(), items=items)
    _save(folder / (now.strftime("%Y%m%dT%H%M%S%fZ") + ".json"), record)
    _save(last, record)
    if blocked:
        return "ACCESS_LIMIT"
    return "REVIEW_REQUIRED" if all(i["status"] == "REVIEW_REQUIRED" for i in items) else "PARTIAL"


def collect():
    mode = setting("ARTEMIS_SEC_WATCH")
    if mode not in ("pilot", "extended"):
        return "DISABLED"
    contact = setting("SEC_CONTACT")
    if not contact or not re.fullmatch(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", contact):
        return "MISSING_CONTACT"
    try:
        return refresh(_fetcher(contact), HOME, datetime.now(timezone.utc), watch=watchlist(mode))
    except Exception:
        # A bad archive or optional parser must not stop risk observations.
        return "UNAVAILABLE"
