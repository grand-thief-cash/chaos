"""One after-close batch per NY weekday, using the existing hourly history poll."""
from datetime import date, timedelta

import requests

from artemis.services.us_research_settings import setting

from artemis.services.cpi_release_sources import utc_now
from artemis.services.us_risk_sources import NY, finite, record

PILOT = ("SPY", "RSP", "XLK")
POOL = PILOT + ("QQQ", "IWM", "XLB", "XLC", "XLE", "XLF", "XLI", "XLP", "XLRE", "XLU", "XLV", "XLY")
STOP = "tiingo:permission-stop"


def parse(symbol, payload, captured, start, end):
    if not isinstance(payload, list):
        raise ValueError("Expected EOD array")
    rows = {}
    for item in payload:
        day = date.fromisoformat(item["date"].split("T")[0])
        if day in rows or not start <= day <= end or day.weekday() >= 5:
            raise ValueError("Unexpected date")
        price, split, cash = [finite(item[k]) for k in ("close", "splitFactor", "divCash")]
        if price <= 0 or split <= 0 or cash < 0:
            raise ValueError("Unsupported action")
        raw = dict(currency="USD", price_type="RAW_CLOSE", divCash=cash, splitFactor=split,
                   source_url=f"https://api.tiingo.com/tiingo/daily/{symbol}/prices")
        rows[day] = record("ETF_CLOSE", "tiingo", symbol, "daily", day.isoformat(),
                           captured, price, "usd_per_share", raw=raw, title="Tiingo EOD")
    return [rows[d] for d in sorted(rows)]


def collect(state, *, clock=utc_now, get=requests.get):
    scope = setting("ARTEMIS_TIINGO_PERSONAL")
    if scope not in ("pilot", "pool"):
        return [], "DISABLED"
    token = setting("TIINGO_API_TOKEN")
    if not token:
        return [], "MISSING_KEY"
    now = clock()
    local = now.astimezone(NY)
    # A six-hour deployment may miss the evening slot during daylight saving.
    # Catch up after midnight without assigning backfilled data an earlier clock.
    end = local.date() if local.hour >= 20 else local.date()-timedelta(days=1)
    if 10 <= local.hour < 20 or end.weekday() >= 5:
        return [], "OUTSIDE_WINDOW"
    if state.get(STOP, now):
        return [], "STOPPED"
    batch = "tiingo:batch"
    if state.get(batch, now) == end.isoformat():
        return [], "ALREADY_ATTEMPTED"
    state.put(batch, end.isoformat(), now, 86400)
    rows, statuses = [], {}
    for symbol in PILOT if scope == "pilot" else POOL:
        previous = state.get("tiingo:stored:"+symbol, now)
        start = end-timedelta(days=440)
        if previous:
            start = max(start, date.fromisoformat(previous)-timedelta(days=7))
        try:
            response = get(f"https://api.tiingo.com/tiingo/daily/{symbol}/prices",
                           params=dict(startDate=start.isoformat(), endDate=end.isoformat()),
                           headers={"Authorization": "Token "+token}, timeout=8, allow_redirects=False)
            if response.status_code in (401, 402, 403, 429):
                reason = "RATE_LIMITED" if response.status_code == 429 else "PERMISSION_STOP"
                state.put(STOP, reason, now, 86400 if reason == "RATE_LIMITED" else None)
                statuses[symbol] = reason
                break
            if response.status_code != 200:
                statuses[symbol] = "HTTP_ERROR"
                break
            values = parse(symbol, response.json(), clock(), start, end)
            rows.extend(values)
            statuses[symbol] = "AVAILABLE" if values and values[-1]["observation_date"] == end.isoformat() else "NO_CURRENT_BAR"
        except requests.RequestException:
            statuses[symbol] = "UNAVAILABLE"
            break
        except (TypeError, KeyError, ValueError, AttributeError, OverflowError):
            statuses[symbol] = "INVALID"
    return rows, statuses


def checkpoint(state, rows):
    now = utc_now()
    for symbol in {r["provider_identity"] for r in rows}:
        last = max(r["observation_date"] for r in rows if r["provider_identity"] == symbol)
        state.put("tiingo:stored:"+symbol, last, now, 86400*400)
