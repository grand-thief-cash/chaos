"""Small public-source adapters. No browser, SDK or currency-conversion dependency."""

from __future__ import annotations
import csv
import io
import math
from datetime import date, datetime, timedelta, timezone
from typing import Any
import requests

UTC = timezone.utc
QUOTE_URL = "https://push2.eastmoney.com/api/qt/ulist.np/get?secids=171.US10Y,112.B00Y&fields=f2,f12,f14,f124,f13,f152,f18,f3&fltt=2"
BRENT_URL = "https://futsseapi.eastmoney.com/list/IPE?orderBy=dm&sort=desc&pageSize=100&pageIndex=0&field=dm,sc,name,p,zsjd,zde,zdf,o,h,l,zjsj,vol,utime&blockName=callback"
YIELD_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPTA_WEB_TREASURYYIELD&columns=ALL&pageSize=25&sortColumns=SOLAR_DATE&sortTypes=-1"
FRED = {
    "CPIAUCSL": "CPI_HEADLINE_SA",
    "CPILFESL": "CPI_CORE_SA",
    "CPIAUCNS": "CPI_HEADLINE_NSA",
    "CPILFENS": "CPI_CORE_NSA",
    "DGS10": "US10Y_DAILY",
    "DCOILBRENTEU": "BRENT_DAILY",
}


def observation(
    code: str,
    source: str,
    at: datetime,
    value: Any,
    unit: str,
    frequency: str,
    metadata: dict,
) -> dict:
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("invalid positive value")
    return dict(
        series_code=code,
        source=source,
        observed_at=at.isoformat(),
        value=value,
        unit=unit,
        frequency=frequency,
        metadata=metadata,
    )


def batch_quotes(data: dict) -> list[dict]:
    rows = data.get("data", {}).get("diff", [])
    if isinstance(rows, dict):
        rows = list(rows.values())
    result = []
    for row in rows:
        code = row.get("f12")
        if code not in ("US10Y", "B00Y"):
            continue
        expected = "美国10年" if code == "US10Y" else "布伦特"
        if expected not in row.get("f14", ""):
            raise ValueError("quote identity changed")
        at = datetime.fromtimestamp(int(row["f124"]), UTC)
        # fltt=2 means values already carry the source decimal precision.
        result.append(
            observation(
                "US10Y_QUOTE" if code == "US10Y" else "BRENT_QUOTE",
                "eastmoney",
                at,
                row["f2"],
                "percent" if code == "US10Y" else "usd_per_barrel",
                "quote",
                dict(
                    instrument=code,
                    name=row["f14"],
                    previous_close=row.get("f18"),
                    baseline_type="previous_close",
                    provider_url="https://quote.eastmoney.com/q/"
                    + str(row["f13"])
                    + "."
                    + code
                    + ".html",
                ),
            )
        )
    return result


def brent_quote(data: dict) -> list[dict]:
    found = [r for r in data.get("list", []) if r.get("dm") == "B00Y"]
    if not found:
        raise ValueError("Brent B00Y missing")
    row = found[0]
    if "布伦特" not in row.get("name", ""):
        raise ValueError("wrong Brent identity")
    return [
        observation(
            "BRENT_QUOTE",
            "eastmoney",
            datetime.fromtimestamp(int(row["utime"]), UTC),
            row["p"],
            "usd_per_barrel",
            "quote",
            dict(
                instrument="B00Y",
                name=row["name"],
                previous_settlement=row.get("zjsj"),
                baseline_type="previous_settlement",
                provider_url="https://quote.eastmoney.com/globalfuture/B00Y.html",
            ),
        )
    ]


def yield_daily(data: dict) -> list[dict]:
    rows = data.get("result", {}).get("data", [])
    out = []
    for row in rows:
        if row.get("EMG00001310") is None:
            continue
        out.append(
            observation(
                "US10Y_DAILY",
                "eastmoney",
                datetime.fromisoformat(row["SOLAR_DATE"]).replace(tzinfo=UTC),
                row["EMG00001310"],
                "percent",
                "daily",
                dict(
                    instrument="US_GOVT_10Y",
                    name="美国10年期国债日值",
                    provider_url="https://data.eastmoney.com/cjsj/zmgzsyl.html",
                ),
            )
        )
    if not out:
        raise ValueError("US 10Y daily missing")
    return out


def fred_rows(text: str, series: str, start: date) -> list[dict]:
    code = FRED[series]
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        raw = row.get(series, "")
        if raw in ("", "."):
            continue
        day = date.fromisoformat(row["observation_date"])
        if day < start:
            continue
        monthly = code.startswith("CPI_")
        out.append(
            observation(
                code,
                "fred",
                datetime.combine(day, datetime.min.time(), UTC),
                raw,
                (
                    "index"
                    if monthly
                    else ("percent" if code == "US10Y_DAILY" else "usd_per_barrel")
                ),
                "monthly" if monthly else "daily",
                dict(
                    instrument=series,
                    reference_period=(
                        day.strftime("%Y-%m") if monthly else day.isoformat()
                    ),
                    name=series,
                    provider_url="https://fred.stlouisfed.org/series/" + series,
                ),
            )
        )
    if not out:
        raise ValueError("empty FRED " + series)
    return out


def collect(scope: str = "full", get=requests.get) -> tuple[list[dict], dict]:
    rows = []
    errors = {}

    def fetch(name, url, parse):
        try:
            r = get(url, timeout=(4, 12))
            r.raise_for_status()
            items = parse(r)
            rows.extend(items)
            return items
        except Exception as exc:
            errors[name] = type(exc).__name__
            return []

    # Reliable international-futures endpoint first; batch quotes supplies intraday yields.
    fetch("brent_list", BRENT_URL, lambda r: brent_quote(r.json()))
    got = fetch("batch_quote", QUOTE_URL, lambda r: batch_quotes(r.json()))
    if not any(r["series_code"] == "US10Y_QUOTE" for r in got):
        fetch("yield_daily", YIELD_URL, lambda r: yield_daily(r.json()))
    if scope == "full":
        for series in FRED:
            start = date.today() - timedelta(
                days=550 if series.startswith("CPI") else 100
            )
            url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd={start.isoformat()}"
            fetch(
                "fred_" + series,
                url,
                lambda r, s=series, d=start: fred_rows(r.text, s, d),
            )
    if not rows:
        raise RuntimeError("all macro sources failed: " + str(errors))
    unique = {}
    for row in rows:
        unique.setdefault((row["series_code"], row["source"], row["observed_at"]), row)
    return list(unique.values()), errors
