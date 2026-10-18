"""Transparent pressure rules; no inferred trading probabilities."""

from __future__ import annotations
from datetime import datetime, timedelta, timezone
import hashlib, json

VERSION = "macro-risk-v1.0.0"
RANK = {"UNKNOWN": -1, "NORMAL": 0, "WATCH": 1, "ELEVATED": 2, "HIGH": 3}


def stamp(row):
    return datetime.fromisoformat(row["observed_at"].replace("Z", "+00:00"))


def ordered(rows, code):
    candidates = {}
    for row in rows:
        if row["series_code"] != code:
            continue
        key = (row["source"], row["observed_at"])
        if key not in candidates or row.get("received_at", "") > candidates[key].get(
            "received_at", ""
        ):
            candidates[key] = row
    groups = {}
    for row in candidates.values():
        groups.setdefault(row["source"], []).append(row)
    for group in groups.values():
        group.sort(key=stamp)
    return max(groups.values(), key=lambda g: stamp(g[-1])) if groups else []


def metric(name, value, unit, watch=None, elevated=None):
    level = "NORMAL"
    if value is not None and watch is not None:
        if value >= elevated:
            level = "ELEVATED"
        elif value >= watch:
            level = "WATCH"
    return dict(
        name=name,
        value=round(value, 4) if value is not None else None,
        unit=unit,
        level=level,
        watch=watch,
        elevated=elevated,
    )


def price_factor(rows, code, title, quote_code, daily_code):
    quotes = ordered(rows, quote_code)
    daily = ordered(rows, daily_code)
    latest = quotes[-1] if quotes else (daily[-1] if daily else None)
    if daily and latest and stamp(daily[-1]).date() > stamp(latest).date():
        latest = daily[-1]
    if not latest:
        return dict(
            code=code,
            title=title,
            value=None,
            unit="%",
            level="UNKNOWN",
            metrics=[],
            reason="正在补充来源",
            observed_at=None,
            source="",
        )
    rate = code == "US10Y"
    unit = "bp" if rate else "%"
    metrics = []

    def change(a, b):
        return 100 * (a - b) if rate else 100 * (a / b - 1)

    if latest["frequency"] == "quote":
        meta = latest.get("metadata") or {}
        base = meta.get("previous_close") or meta.get("previous_settlement")
        if base:
            label = "较昨收" if meta.get("previous_close") else "较昨结"
            metrics.append(
                metric(
                    label,
                    change(latest["value"], float(base)),
                    unit,
                    10 if rate else 3,
                    15 if rate else 5,
                )
            )
        target = stamp(latest) - timedelta(hours=1)
        baseline = [
            x
            for x in quotes
            if stamp(x) <= target and target - stamp(x) <= timedelta(minutes=7.5)
        ]
        if (
            baseline
            and len([q for q in quotes if target <= stamp(q) <= stamp(latest)]) >= 10
        ):
            metrics.append(
                metric(
                    "60分钟",
                    change(latest["value"], baseline[-1]["value"]),
                    unit,
                    5 if rate else 1.5,
                    10 if rate else 3,
                )
            )
    # Daily trends are calculated inside their own source and instrument, never spliced to a quote.
    for days, watch, elevated in [
        (1, 10 if rate else 3, 15 if rate else 5),
        (5, 20 if rate else 7, 35 if rate else 12),
        (20, 35 if rate else 10, 60 if rate else 20),
    ]:
        if len(daily) > days:
            label = f"{days}日" if rate else f"现货{days}日"
            metrics.append(
                metric(
                    label,
                    change(daily[-1]["value"], daily[-1 - days]["value"]),
                    unit,
                    watch,
                    elevated,
                )
            )
    level = max((m["level"] for m in metrics), key=lambda x: RANK[x], default="NORMAL")
    triggers = [
        f"{m['name']} {m['value']:+.2f}{m['unit']}"
        for m in metrics
        if m["level"] != "NORMAL"
    ]
    return dict(
        code=code,
        title=title,
        value=latest["value"],
        unit="%" if rate else "美元/桶",
        level=level,
        metrics=metrics,
        reason="；".join(triggers) if triggers else "未触发上升压力规则",
        source=latest["source"],
        observed_at=latest["observed_at"],
        frequency=latest["frequency"],
        instrument=(latest.get("metadata") or {}).get("name", ""),
        provider_url=(latest.get("metadata") or {}).get("provider_url", ""),
    )


def cpi_factor(rows):
    def monthly(code):
        return {stamp(x).strftime("%Y-%m"): x for x in ordered(rows, code)}

    sa = monthly("CPI_HEADLINE_SA")
    core = monthly("CPI_CORE_SA")
    nsa = monthly("CPI_HEADLINE_NSA")
    cnsa = monthly("CPI_CORE_NSA")
    common = sorted(sa.keys() & core.keys() & nsa.keys() & cnsa.keys())
    if not common:
        return dict(
            code="CPI",
            title="美国 CPI",
            value=None,
            unit="%",
            level="UNKNOWN",
            metrics=[],
            reason="正在补充来源",
            source="fred",
            observed_at=None,
        )
    period = common[-1]
    year, month = map(int, period.split("-"))

    def key(back):
        total = year * 12 + month - 1 - back
        return f"{total//12:04d}-{total%12+1:02d}"

    def delta(data, back, annual=False):
        if key(back) not in data:
            return None
        ratio = data[period]["value"] / data[key(back)]["value"]
        return 100 * (ratio**4 - 1) if annual else 100 * (ratio - 1)

    metrics = [
        metric("总 CPI 同比", delta(nsa, 12), "%"),
        metric("核心同比", delta(cnsa, 12), "%"),
        metric("总 CPI 环比", delta(sa, 1), "%"),
        metric("核心环比", delta(core, 1), "%", 0.3, 0.4),
        metric("核心3月年化", delta(core, 3, True), "%"),
    ]
    level = metrics[3]["level"]
    value = metrics[0]["value"]
    return dict(
        code="CPI",
        title="美国 CPI",
        value=value,
        unit="%",
        level=level,
        metrics=metrics,
        reason=(
            "核心环比 " + str(metrics[3]["value"]) + "%"
            if level != "NORMAL"
            else "核心环比未触发上升压力规则"
        ),
        source="fred / BLS",
        observed_at=core[period]["observed_at"],
        reference_period=period,
        frequency="monthly",
        instrument="美国总 CPI / 核心 CPI",
        provider_url="https://fred.stlouisfed.org/series/CPIAUCSL",
    )


def evaluate(rows, now=None):
    now = now or datetime.now(timezone.utc)
    factors = [
        price_factor(rows, "BRENT", "Brent 原油", "BRENT_QUOTE", "BRENT_DAILY"),
        price_factor(rows, "US10Y", "美国10年国债收益率", "US10Y_QUOTE", "US10Y_DAILY"),
        cpi_factor(rows),
    ]
    known = [f["level"] for f in factors if f["level"] != "UNKNOWN"]
    level = max(known, key=lambda x: RANK[x], default="UNKNOWN")
    if sum(x == "ELEVATED" for x in known) >= 2:
        level = "HIGH"
    if len(known) < 3 and level == "NORMAL":
        level = "UNKNOWN"
    # Include content, not retrieval time: retries and restarts do not create new snapshots/events.
    digest = hashlib.sha256(
        json.dumps(
            {"rules": VERSION, "factors": factors}, sort_keys=True, ensure_ascii=False
        ).encode()
    ).hexdigest()
    return dict(
        snapshot_id=digest,
        evaluated_at=now.isoformat(),
        ruleset_version=VERSION,
        level=level,
        factors=factors,
    )


def chart_series(rows):
    result = {}
    for code in [
        "BRENT_QUOTE",
        "BRENT_DAILY",
        "US10Y_QUOTE",
        "US10Y_DAILY",
        "CPI_HEADLINE_SA",
        "CPI_CORE_SA",
    ]:
        result[code] = [
            {"time": r["observed_at"], "value": r["value"]}
            for r in ordered(rows, code)[-600:]
        ]
    return result
