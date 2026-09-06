#!/usr/bin/env python3
"""Falsify, rather than cosmetically tune, the domestic-market warning model.

The tool has no PhoenixA write path.  It downloads GET responses into a local,
resumable cache and evaluates the deployed S/F scores and raw candidate axes
against an independently declared structural-stress event.

Typical development-home run::

    python tools/evaluate_domestic_market_signals.py \
      --config config/config.yaml --environment development-home \
      --start-date 2010-01-01 --end-date 2026-09-03 \
      --cache-dir /tmp/aegis-market-falsification-cache \
      --output-dir /tmp/aegis-market-falsification

Production is read only.  Derived reports are files in ``output-dir`` and are
never persisted as business assessments.
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import statistics
import sys
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from aegis.config import AppConfig, load_config
from aegis.domain.domestic_market import DomesticMarketRuleEngine, ResolvedIndexSeries
from aegis.models import (
    DailyBar,
    IndexSecurity,
    IndustryCategory,
    IndustryDailyRow,
    IndustryMarketSeries,
    IndustrySeries,
    MarginMarketSeries,
    MarginSummaryRow,
    MarketBreadthRow,
    MarketBreadthSeries,
)


PRIMARY_KEY = "SH.000300"
SIMPLE_BASELINES = {
    "BASELINE_TRAILING_DRAWDOWN_20D",
    "BASELINE_NEGATIVE_RETURN_20D",
    "BASELINE_REALIZED_VOLATILITY_20D",
    "BASELINE_PARTICIPATION_WEAKNESS",
}
LEADING_SIGNAL_CODES = (
    "BASELINE_TRAILING_DRAWDOWN_20D",
    "BASELINE_NEGATIVE_RETURN_20D",
    "BASELINE_REALIZED_VOLATILITY_20D",
    "BASELINE_PARTICIPATION_WEAKNESS",
    "BREADTH_DETERIORATION_5D",
    "BREADTH_DETERIORATION_20D",
    "POSITIVE_PRICE_BREADTH_DIVERGENCE_20D",
    "CAP_VS_MEDIAN_DIVERGENCE_20D",
    "NEW_LOW_RATIO_20D",
    "NEW_LOW_ACCELERATION_5D",
    "MARKET_CORRELATION_20D",
    "CORRELATION_ACCELERATION_20D",
    "TURNOVER_NARROWING_INTERACTION",
    "CROSS_INDEX_DISPERSION_20D",
    "INDUSTRY_AMOUNT_HHI",
    "INDUSTRY_RETURN_DISPERSION_20D",
    "INDUSTRY_LEADERSHIP_TOP5_SHARE",
    "INDUSTRY_VALUATION_TAIL_SHARE",
    "MARGIN_TO_MARKET_CAP",
    "MARGIN_RATIO_GROWTH_20D",
)


@dataclass(slots=True)
class FetchStats:
    network_requests: int = 0
    cache_hits: int = 0
    retries: int = 0
    network_seconds: float = 0.0


@dataclass(slots=True)
class Episode:
    onset_date: date
    end_date: date
    peak_drawdown_20d: float
    minimum_above_ma20_ratio: float
    maximum_new_low_ratio: float
    maximum_volatility_ratio: float


@dataclass(slots=True)
class Sample:
    trade_date: date
    features: dict[str, float | None]
    stress_active: bool
    forward_event_20d: bool = False


def _finite(value: Any) -> float | None:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _mean(values: Iterable[float | None]) -> float | None:
    observed = [value for item in values if (value := _finite(item)) is not None]
    return statistics.fmean(observed) if observed else None


def _pstdev(values: Iterable[float | None]) -> float | None:
    observed = [value for item in values if (value := _finite(item)) is not None]
    return statistics.pstdev(observed) if len(observed) >= 2 else None


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return numerator / denominator


def _period_return(values: Sequence[float], position: int, days: int) -> float | None:
    if position < days or values[position - days] <= 0:
        return None
    return values[position] / values[position - days] - 1.0


def _drawdown(values: Sequence[float], position: int, days: int) -> float | None:
    if position < 1:
        return None
    window = values[max(0, position - days + 1) : position + 1]
    peak = max(window)
    return values[position] / peak - 1.0 if peak > 0 else None


def _realized_volatility(
    values: Sequence[float], position: int, days: int
) -> float | None:
    if position < days:
        return None
    returns = [
        values[index] / values[index - 1] - 1.0
        for index in range(position - days + 1, position + 1)
        if values[index - 1] > 0
    ]
    return statistics.pstdev(returns) * math.sqrt(252) if len(returns) == days else None


def _compounded(values: Sequence[float | None]) -> float | None:
    observed = [_finite(value) for value in values]
    if not observed or any(value is None for value in observed):
        return None
    result = 1.0
    for value in observed:
        result *= 1.0 + float(value)
    return result - 1.0


def percentile(values: Sequence[float], q: float) -> float | None:
    observed = sorted(value for value in values if math.isfinite(value))
    if not observed:
        return None
    if len(observed) == 1:
        return observed[0]
    location = min(1.0, max(0.0, q)) * (len(observed) - 1)
    lower = math.floor(location)
    upper = math.ceil(location)
    if lower == upper:
        return observed[lower]
    weight = location - lower
    return observed[lower] * (1.0 - weight) + observed[upper] * weight


def roc_auc(labels: Sequence[bool], scores: Sequence[float]) -> float | None:
    """Return tie-aware ROC AUC using the Mann-Whitney rank identity."""
    if len(labels) != len(scores) or not labels:
        return None
    positives = sum(labels)
    negatives = len(labels) - positives
    if positives == 0 or negatives == 0:
        return None
    ordered = sorted(zip(scores, labels), key=lambda item: item[0])
    positive_rank_sum = 0.0
    position = 0
    while position < len(ordered):
        end = position + 1
        while end < len(ordered) and ordered[end][0] == ordered[position][0]:
            end += 1
        average_rank = ((position + 1) + end) / 2.0
        positive_rank_sum += average_rank * sum(
            1 for _, label in ordered[position:end] if label
        )
        position = end
    return (
        positive_rank_sum - positives * (positives + 1) / 2.0
    ) / (positives * negatives)


def _round(value: float | None, digits: int = 4) -> float | None:
    return round(value, digits) if value is not None and math.isfinite(value) else None


class ReadOnlyPhoenixA:
    """GET-only client with durable cache, pacing and retry/backoff."""

    def __init__(
        self,
        *,
        base_url: str,
        cache_dir: Path,
        timeout_seconds: float,
        min_interval_seconds: float,
        max_retries: int,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.timeout_seconds = timeout_seconds
        self.min_interval_seconds = min_interval_seconds
        self.max_retries = max_retries
        self.stats = FetchStats()
        self._last_request_finished_at = 0.0

    @staticmethod
    def _cache_name(path: str, params: dict[str, Any]) -> str:
        canonical = json.dumps([path, sorted(params.items())], ensure_ascii=True)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        label = path.strip("/").replace("/", "-") or "root"
        return f"{label}-{digest}.json"

    def get_envelope(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        cache_path = self.cache_dir / self._cache_name(path, params)
        if cache_path.exists():
            self.stats.cache_hits += 1
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                return payload
            raise RuntimeError(f"invalid cached envelope: {cache_path}")

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            elapsed = time.monotonic() - self._last_request_finished_at
            if elapsed < self.min_interval_seconds:
                time.sleep(self.min_interval_seconds - elapsed)
            started = time.monotonic()
            try:
                with httpx.Client(
                    base_url=self.base_url,
                    timeout=self.timeout_seconds,
                    follow_redirects=True,
                    headers={"User-Agent": "aegis-market-falsification/1.0"},
                ) as client:
                    response = client.get(path, params=params)
                    response.raise_for_status()
                    payload = response.json()
                if not isinstance(payload, dict):
                    raise RuntimeError(f"PhoenixA GET {path} returned a non-object")
                temporary = cache_path.with_suffix(".json.tmp")
                temporary.write_text(
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                    encoding="utf-8",
                )
                temporary.replace(cache_path)
                self.stats.network_requests += 1
                self.stats.network_seconds += time.monotonic() - started
                self._last_request_finished_at = time.monotonic()
                return payload
            except (httpx.HTTPError, ValueError, RuntimeError) as exc:
                last_error = exc
                self.stats.retries += 1
                self._last_request_finished_at = time.monotonic()
                if attempt < self.max_retries:
                    time.sleep(min(30.0, 4.0 * 2**attempt))
        raise RuntimeError(f"PhoenixA GET {path} failed: {last_error}") from last_error

    def get_data(self, path: str, params: dict[str, Any]) -> Any:
        payload = self.get_envelope(path, params)
        if "data" not in payload:
            raise RuntimeError(f"PhoenixA GET {path} returned no data envelope")
        return payload["data"]


def _parse_date(value: str | date) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    # PhoenixA bar and breadth endpoints return YYYY-MM-DD, while the
    # taxonomy endpoint currently serializes the same trading date at UTC
    # midnight.  Calendar-date semantics are intentional for both shapes.
    return date.fromisoformat(value[:10])


def collect_dataset(
    client: ReadOnlyPhoenixA,
    config: AppConfig,
    *,
    start_date: date,
    end_date: date,
    breadth_chunk_days: int,
    include_industry: bool,
) -> dict[str, Any]:
    security_payload = client.get_data(
        "/api/v2/securities",
        {"asset_type": "index", "market": "zh_a", "limit": 1000, "offset": 0},
    )
    security_items = (
        security_payload.get("items", [])
        if isinstance(security_payload, dict)
        else security_payload
    )
    identities = {
        (str(item.get("exchange", "")).upper(), str(item.get("symbol", ""))): item
        for item in security_items
        if isinstance(item, dict)
    }

    indices: dict[str, list[dict[str, Any]]] = {}
    securities: dict[str, dict[str, Any]] = {}
    for spec in config.domestic_market.indices:
        key = f"{spec.exchange}.{spec.symbol}"
        security = identities.get((spec.exchange, spec.symbol))
        if security is None:
            indices[key] = []
            continue
        securities[key] = security
        rows = client.get_data(
            "/api/v2/bars/index/zh_a",
            {
                "security_id": int(security["security_id"]),
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "period": "daily",
                "adjust": "nf",
                "limit": 5000,
            },
        )
        indices[key] = sorted(rows, key=lambda item: item["trade_date"])

    breadth_by_date: dict[str, dict[str, Any]] = {}
    cursor = end_date
    while cursor >= start_date:
        payload = client.get_data(
            "/api/v2/market-risk-inputs/zh-a/daily",
            {
                "as_of_date": cursor.isoformat(),
                "lookback_days": breadth_chunk_days,
            },
        )
        if not isinstance(payload, dict):
            raise RuntimeError("PhoenixA breadth response is not an object")
        rows = payload.get("rows") or []
        if not rows:
            break
        for row in rows:
            row_date = _parse_date(row["trade_date"])
            if start_date <= row_date <= end_date:
                breadth_by_date[row["trade_date"]] = row
        first_date = min(_parse_date(row["trade_date"]) for row in rows)
        print(
            f"breadth chunk {first_date.isoformat()}..{cursor.isoformat()} "
            f"rows={len(rows)} total={len(breadth_by_date)}",
            flush=True,
        )
        if first_date <= start_date or len(rows) < breadth_chunk_days:
            break
        next_cursor = first_date - timedelta(days=1)
        if next_cursor >= cursor:
            raise RuntimeError("breadth pagination did not move backwards")
        cursor = next_cursor

    industries: list[dict[str, Any]] = []
    if include_industry:
        categories_envelope = client.get_envelope(
            "/api/v2/taxonomy/amazing_data/swhy/zh_a/categories",
            {"level": 1, "page": 1, "page_size": 1000},
        )
        categories = categories_envelope.get("list") or []
        for position, category in enumerate(categories, start=1):
            rows = client.get_data(
                "/api/v2/taxonomy/amazing_data/swhy/zh_a/industry-daily",
                {
                    "category_id": int(category["id"]),
                    "start_date": start_date.isoformat(),
                    "end_date": end_date.isoformat(),
                    "limit": 5000,
                },
            )
            industries.append(
                {"category": category, "rows": sorted(rows, key=lambda item: item["trade_date"])}
            )
            print(
                f"industry {position}/{len(categories)} {category.get('name')} rows={len(rows)}",
                flush=True,
            )

    margin_rows = client.get_data(
        "/api/v2/capital-flows/margin-summary",
        {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "limit": 5000,
        },
    )
    return {
        "schema_version": "aegis-market-falsification-input-v1",
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "source": f"{client.base_url}/api/v2 GET only",
        "requested_start_date": start_date.isoformat(),
        "requested_end_date": end_date.isoformat(),
        "breadth_chunk_days": breadth_chunk_days,
        "securities": securities,
        "indices": indices,
        "breadth": {
            "market": "zh_a",
            "asset_type": "stock",
            "exchanges": ["SH", "SZ"],
            "requested_as_of_date": end_date.isoformat(),
            "as_of_date": max(breadth_by_date) if breadth_by_date else None,
            "lookback_days": min(500, max(1, len(breadth_by_date))),
            "breadth_scope": "FULL_SH_SZ_STOCK_UNIVERSE",
            "methodology_version": "phoenixA-merged-chunks",
            "source_table": "market_bars",
            "correlation_method": "provided_by_phoenixA",
            "cached": False,
            "cache_ttl_seconds": 0,
            "rows": [breadth_by_date[key] for key in sorted(breadth_by_date)],
        },
        "industries": industries,
        "margin": sorted(margin_rows, key=lambda item: item["trade_date"]),
        "fetch_stats": asdict(client.stats),
    }


def _rolling_percentile_ranks(
    rows: list[dict[str, Any]], field: str, window: int = 1250
) -> list[float | None]:
    result: list[float | None] = []
    sorted_window: list[float] = []
    queued: list[float | None] = []
    for row in rows:
        current = _finite(row.get(field))
        current = current if current is not None and current > 0 else None
        queued.append(current)
        if current is not None:
            bisect.insort(sorted_window, current)
        if len(queued) > window:
            expired = queued[-window - 1]
            if expired is not None:
                sorted_window.pop(bisect.bisect_left(sorted_window, expired))
        if current is None or len(sorted_window) < 253:
            result.append(None)
            continue
        left = bisect.bisect_left(sorted_window, current)
        right = bisect.bisect_right(sorted_window, current)
        result.append((left + 0.5 * (right - left)) / len(sorted_window))
    return result


def _industry_features(dataset: dict[str, Any]) -> dict[date, dict[str, float | None]]:
    cross_section: dict[date, list[dict[str, float | None]]] = {}
    for item in dataset.get("industries", []):
        rows = item.get("rows", [])
        pe_ranks = _rolling_percentile_ranks(rows, "pe")
        pb_ranks = _rolling_percentile_ranks(rows, "pb")
        closes = [_finite(row.get("close")) or 0.0 for row in rows]
        for position, row in enumerate(rows):
            if position < 20 or closes[position - 20] <= 0 or closes[position] <= 0:
                continue
            pe_rank = pe_ranks[position]
            pb_rank = pb_ranks[position]
            valuation_rank = _mean((pe_rank, pb_rank))
            cross_section.setdefault(_parse_date(row["trade_date"]), []).append(
                {
                    "return_20d": closes[position] / closes[position - 20] - 1.0,
                    "above_ma20": (
                        closes[position]
                        > statistics.fmean(closes[position - 19 : position + 1])
                    ),
                    "new_low_20d": (
                        closes[position]
                        <= min(closes[position - 19 : position + 1])
                    ),
                    "amount": _finite(row.get("amount")),
                    "valuation_rank": valuation_rank,
                    "total_cap": _finite(row.get("total_cap")),
                }
            )

    result: dict[date, dict[str, float | None]] = {}
    for current_date, values in cross_section.items():
        if len(values) < 20:
            continue
        returns = [float(item["return_20d"]) for item in values]
        amounts = [float(item["amount"]) for item in values if item["amount"]]
        total_amount = sum(amounts)
        shares = sorted((value / total_amount for value in amounts), reverse=True) if total_amount else []
        median_return = statistics.median(returns)
        leadership = sorted((max(value - median_return, 0.0) for value in returns), reverse=True)
        leadership_total = sum(leadership)
        valuation = [
            float(item["valuation_rank"])
            for item in values
            if item["valuation_rank"] is not None
        ]
        caps = [float(item["total_cap"]) for item in values if item["total_cap"]]
        result[current_date] = {
            "INDUSTRY_AMOUNT_HHI": sum(value * value for value in shares) if shares else None,
            "industry_amount_top5_share": sum(shares[:5]) if shares else None,
            "INDUSTRY_RETURN_DISPERSION_20D": statistics.pstdev(returns),
            "INDUSTRY_LEADERSHIP_TOP5_SHARE": (
                sum(leadership[:5]) / leadership_total if leadership_total > 0 else None
            ),
            "INDUSTRY_VALUATION_TAIL_SHARE": (
                sum(value >= 0.80 for value in valuation) / len(valuation)
                if len(valuation) >= 20
                else None
            ),
            # These two cross-sectional ratios define the independent event
            # label. They do not reuse the stock-breadth candidate fields.
            "industry_above_ma20_ratio": sum(
                bool(item["above_ma20"]) for item in values
            )
            / len(values),
            "industry_new_low_20d_ratio": sum(
                bool(item["new_low_20d"]) for item in values
            )
            / len(values),
            "industry_total_cap": sum(caps) * 10_000 if len(caps) >= 20 else None,
        }
    return result


def build_samples(dataset: dict[str, Any]) -> list[Sample]:
    primary_rows = dataset["indices"].get(PRIMARY_KEY, [])
    if not primary_rows:
        raise RuntimeError(f"primary index {PRIMARY_KEY} is missing")
    dates = [_parse_date(row["trade_date"]) for row in primary_rows]
    closes = [_finite(row.get("close")) or 0.0 for row in primary_rows]
    position_by_date = {value: position for position, value in enumerate(dates)}
    breadth = {
        _parse_date(row["trade_date"]): row
        for row in dataset["breadth"].get("rows", [])
    }
    industry = _industry_features(dataset)

    index_closes: dict[str, dict[date, float]] = {}
    for key, rows in dataset["indices"].items():
        index_closes[key] = {
            _parse_date(row["trade_date"]): float(row["close"])
            for row in rows
            if _finite(row.get("close")) is not None
        }

    margin_by_date = {
        _parse_date(row["trade_date"]): _finite(row.get("margin_total_balance"))
        for row in dataset.get("margin", [])
    }
    margin_ratio_by_date: dict[date, float] = {}
    for current_date, margin_value in margin_by_date.items():
        cap = (industry.get(current_date) or {}).get("industry_total_cap")
        if margin_value is not None and cap is not None and cap > 0:
            margin_ratio_by_date[current_date] = margin_value / cap
    margin_dates = sorted(margin_ratio_by_date)
    margin_position = {value: position for position, value in enumerate(margin_dates)}

    samples: list[Sample] = []
    for current_date in sorted(set(dates) & set(breadth)):
        position = position_by_date[current_date]
        if position < 60:
            continue
        row = breadth[current_date]
        historical_dates = dates[max(0, position - 60) : position + 1]
        historical_breadth = [breadth.get(value) for value in historical_dates]

        def breadth_value(offset: int, field: str) -> float | None:
            target = position - offset
            if target < 0:
                return None
            item = breadth.get(dates[target])
            return _finite(item.get(field)) if item else None

        above_ma20 = _finite(row.get("above_ma20_ratio"))
        above_ma20_5 = breadth_value(5, "above_ma20_ratio")
        above_ma20_20 = breadth_value(20, "above_ma20_ratio")
        new_low = _finite(row.get("new_low_20_ratio"))
        new_low_5 = breadth_value(5, "new_low_20_ratio")
        correlation = _finite(row.get("mean_market_correlation_20d"))
        correlation_20 = breadth_value(20, "mean_market_correlation_20d")
        return_20 = _period_return(closes, position, 20)
        drawdown_20 = _drawdown(closes, position, 20)
        volatility_5 = _realized_volatility(closes, position, 5)
        volatility_20 = _realized_volatility(closes, position, 20)
        volatility_ratio = _ratio(volatility_5, volatility_20)
        median_returns = [
            _finite(item.get("median_return")) if item else None
            for item in historical_breadth[-20:]
        ]
        median_market_return_20 = _compounded(median_returns)
        recent_amount = _mean(
            _finite(item.get("total_amount")) if item else None
            for item in historical_breadth[-5:]
        )
        amount_history = [
            value
            for item in historical_breadth
            if item and (value := _finite(item.get("total_amount"))) is not None and value > 0
        ]
        amount_ratio = (
            recent_amount / statistics.median(amount_history)
            if recent_amount is not None and len(amount_history) >= 30
            else None
        )

        cross_index_returns = []
        for values_by_date in index_closes.values():
            current = values_by_date.get(current_date)
            prior_date = dates[position - 20]
            prior = values_by_date.get(prior_date)
            if current is not None and prior is not None and prior > 0:
                cross_index_returns.append(current / prior - 1.0)
        industry_values = industry.get(current_date, {})
        industry_above_ma20 = industry_values.get("industry_above_ma20_ratio")
        prior_industry_values = industry.get(dates[position - 20], {})
        prior_industry_above_ma20 = prior_industry_values.get(
            "industry_above_ma20_ratio"
        )
        industry_ma20_drop_20 = (
            max(prior_industry_above_ma20 - industry_above_ma20, 0.0)
            if industry_above_ma20 is not None
            and prior_industry_above_ma20 is not None
            else None
        )
        industry_new_low = industry_values.get("industry_new_low_20d_ratio")

        margin_ratio = margin_ratio_by_date.get(current_date)
        margin_growth_20 = None
        if current_date in margin_position:
            margin_index = margin_position[current_date]
            if margin_index >= 20:
                prior_ratio = margin_ratio_by_date[margin_dates[margin_index - 20]]
                margin_growth_20 = margin_ratio / prior_ratio - 1 if prior_ratio > 0 else None

        ma20_drop_5 = (
            max(above_ma20_5 - above_ma20, 0.0)
            if above_ma20 is not None and above_ma20_5 is not None
            else None
        )
        ma20_drop_20 = (
            max(above_ma20_20 - above_ma20, 0.0)
            if above_ma20 is not None and above_ma20_20 is not None
            else None
        )
        features: dict[str, float | None] = {
            "BASELINE_TRAILING_DRAWDOWN_20D": max(-(drawdown_20 or 0.0), 0.0),
            "BASELINE_NEGATIVE_RETURN_20D": max(-(return_20 or 0.0), 0.0),
            "BASELINE_REALIZED_VOLATILITY_20D": volatility_20,
            "BASELINE_PARTICIPATION_WEAKNESS": (
                1.0 - above_ma20 if above_ma20 is not None else None
            ),
            "BREADTH_DETERIORATION_5D": ma20_drop_5,
            "BREADTH_DETERIORATION_20D": ma20_drop_20,
            "POSITIVE_PRICE_BREADTH_DIVERGENCE_20D": (
                max(return_20, 0.0) * ma20_drop_20
                if return_20 is not None and ma20_drop_20 is not None
                else None
            ),
            "CAP_VS_MEDIAN_DIVERGENCE_20D": (
                max(return_20 - median_market_return_20, 0.0)
                if return_20 is not None and median_market_return_20 is not None
                else None
            ),
            "NEW_LOW_RATIO_20D": new_low,
            "NEW_LOW_ACCELERATION_5D": (
                max(new_low - new_low_5, 0.0)
                if new_low is not None and new_low_5 is not None
                else None
            ),
            "MARKET_CORRELATION_20D": correlation,
            "CORRELATION_ACCELERATION_20D": (
                max(correlation - correlation_20, 0.0)
                if correlation is not None and correlation_20 is not None
                else None
            ),
            "TURNOVER_NARROWING_INTERACTION": (
                max(amount_ratio - 1.0, 0.0) * ma20_drop_20
                if amount_ratio is not None and ma20_drop_20 is not None
                else None
            ),
            "CROSS_INDEX_DISPERSION_20D": _pstdev(cross_index_returns),
            "INDUSTRY_AMOUNT_HHI": industry_values.get("INDUSTRY_AMOUNT_HHI"),
            "INDUSTRY_RETURN_DISPERSION_20D": industry_values.get(
                "INDUSTRY_RETURN_DISPERSION_20D"
            ),
            "INDUSTRY_LEADERSHIP_TOP5_SHARE": industry_values.get(
                "INDUSTRY_LEADERSHIP_TOP5_SHARE"
            ),
            "INDUSTRY_VALUATION_TAIL_SHARE": industry_values.get(
                "INDUSTRY_VALUATION_TAIL_SHARE"
            ),
            "MARGIN_TO_MARKET_CAP": margin_ratio,
            "MARGIN_RATIO_GROWTH_20D": max(margin_growth_20 or 0.0, 0.0),
            "_drawdown_20d": drawdown_20,
            "_event_above_ma20_ratio": industry_above_ma20,
            "_event_above_ma20_drop_20d": industry_ma20_drop_20,
            "_event_new_low_ratio": industry_new_low,
            "_volatility_ratio": volatility_ratio,
            "_stock_breadth_quality_valid": (
                1.0 if row.get("quality_status") == "VALID" else 0.0
            ),
        }
        stress = bool(
            drawdown_20 is not None
            and drawdown_20 <= -0.07
            and (
                (industry_above_ma20 is not None and industry_above_ma20 <= 0.35)
                or (
                    industry_ma20_drop_20 is not None
                    and industry_ma20_drop_20 >= 0.15
                )
            )
            and (
                (industry_new_low is not None and industry_new_low >= 0.20)
                or (volatility_ratio is not None and volatility_ratio >= 1.25)
            )
        )
        samples.append(Sample(current_date, features, stress))
    return samples


def identify_episodes(samples: list[Sample], cooldown_days: int = 20) -> list[Episode]:
    active_positions = [position for position, item in enumerate(samples) if item.stress_active]
    if not active_positions:
        return []
    groups: list[list[int]] = [[active_positions[0]]]
    for position in active_positions[1:]:
        if position - groups[-1][-1] <= cooldown_days:
            groups[-1].append(position)
        else:
            groups.append([position])
    episodes: list[Episode] = []
    for positions in groups:
        items = [samples[position] for position in positions]
        episodes.append(
            Episode(
                onset_date=items[0].trade_date,
                end_date=items[-1].trade_date,
                peak_drawdown_20d=min(
                    float(item.features["_drawdown_20d"]) for item in items
                ),
                minimum_above_ma20_ratio=min(
                    float(item.features["_event_above_ma20_ratio"])
                    for item in items
                    if item.features["_event_above_ma20_ratio"] is not None
                ),
                maximum_new_low_ratio=max(
                    float(item.features["_event_new_low_ratio"] or 0.0)
                    for item in items
                ),
                maximum_volatility_ratio=max(
                    float(item.features["_volatility_ratio"] or 0.0) for item in items
                ),
            )
        )
    onset_positions = [
        next(position for position, sample in enumerate(samples) if sample.trade_date == episode.onset_date)
        for episode in episodes
    ]
    for position, sample in enumerate(samples):
        sample.forward_event_20d = any(
            position < onset <= position + 20 for onset in onset_positions
        )
    return episodes


def _period_name(current_date: date) -> str:
    if current_date.year <= 2018:
        return "TRAIN_2010_2018"
    if current_date.year <= 2022:
        return "VALIDATE_2019_2022"
    return "TEST_2023_2026"


def _auc_for(rows: list[tuple[Sample, float]]) -> float | None:
    return roc_auc(
        [sample.forward_event_20d for sample, _ in rows],
        [score for _, score in rows],
    )


def evaluate_signal(
    samples: list[Sample], episodes: list[Episode], signal_code: str
) -> dict[str, Any]:
    observed = [
        (sample, float(value))
        for sample in samples
        if (value := sample.features.get(signal_code)) is not None
        and math.isfinite(float(value))
    ]
    by_period = {
        period: [item for item in observed if _period_name(item[0].trade_date) == period]
        for period in ("TRAIN_2010_2018", "VALIDATE_2019_2022", "TEST_2023_2026")
    }
    train_values = [score for _, score in by_period["TRAIN_2010_2018"]]
    threshold_source = "TRAIN_2010_2018"
    if len(train_values) < 252:
        cutoff = max(1, math.floor(len(observed) * 0.60))
        train_values = [score for _, score in observed[:cutoff]]
        threshold_source = "EARLIEST_60_PERCENT_FALLBACK"
    threshold = percentile(train_values, 0.80)
    out_of_sample = [
        item for item in observed if _period_name(item[0].trade_date) != "TRAIN_2010_2018"
    ]
    alerts = [item for item in out_of_sample if threshold is not None and item[1] >= threshold]
    base_rate = (
        sum(sample.forward_event_20d for sample, _ in out_of_sample) / len(out_of_sample)
        if out_of_sample
        else None
    )
    alert_rate = (
        sum(sample.forward_event_20d for sample, _ in alerts) / len(alerts)
        if alerts
        else None
    )
    episode_details = []
    observed_by_date = {sample.trade_date: score for sample, score in observed}
    sample_dates = [sample.trade_date for sample in samples]
    position_by_date = {value: position for position, value in enumerate(sample_dates)}
    for episode in episodes:
        onset_position = position_by_date[episode.onset_date]
        window = sample_dates[max(0, onset_position - 20) : onset_position]
        hits = [
            value
            for value in window
            if value in observed_by_date
            and threshold is not None
            and observed_by_date[value] >= threshold
        ]
        episode_details.append(
            {
                "onset_date": episode.onset_date.isoformat(),
                "captured": bool(hits),
                "lead_trading_days": (
                    onset_position - position_by_date[hits[0]] if hits else None
                ),
            }
        )
    captured = sum(item["captured"] for item in episode_details)
    return {
        "signal_code": signal_code,
        "kind": "SIMPLE_BASELINE" if signal_code in SIMPLE_BASELINES else "CANDIDATE",
        "observations": len(observed),
        "coverage_ratio": _round(len(observed) / len(samples) if samples else None),
        "positive_labels": sum(sample.forward_event_20d for sample, _ in observed),
        "auc_full": _round(_auc_for(observed)),
        "auc_train": _round(_auc_for(by_period["TRAIN_2010_2018"])),
        "auc_validate": _round(_auc_for(by_period["VALIDATE_2019_2022"])),
        "auc_test": _round(_auc_for(by_period["TEST_2023_2026"])),
        "alert_threshold": _round(threshold, 8),
        "threshold_source": threshold_source,
        "oos_base_event_rate": _round(base_rate),
        "oos_alert_event_rate": _round(alert_rate),
        "oos_event_rate_lift": _round(
            alert_rate / base_rate
            if alert_rate is not None and base_rate is not None and base_rate > 0
            else None
        ),
        "oos_alert_time_share": _round(len(alerts) / len(out_of_sample) if out_of_sample else None),
        "oos_false_alert_share": _round(
            sum(not sample.forward_event_20d for sample, _ in alerts) / len(alerts)
            if alerts
            else None
        ),
        "episode_recall_20d": _round(captured / len(episode_details) if episode_details else None),
        "episodes": episode_details,
    }


def _build_engine_inputs(
    dataset: dict[str, Any], config: AppConfig
) -> tuple[
    list[ResolvedIndexSeries], MarketBreadthSeries, IndustryMarketSeries | None, MarginMarketSeries
]:
    resolved: list[ResolvedIndexSeries] = []
    for spec in config.domestic_market.indices:
        key = f"{spec.exchange}.{spec.symbol}"
        security_payload = dataset.get("securities", {}).get(key)
        security = IndexSecurity.model_validate(security_payload) if security_payload else None
        bars = tuple(DailyBar.model_validate(item) for item in dataset["indices"].get(key, []))
        resolved.append(ResolvedIndexSeries(spec, security, bars))
    breadth = MarketBreadthSeries.model_validate(dataset["breadth"])
    industry_series = [
        IndustrySeries(
            category=IndustryCategory.model_validate(item["category"]),
            rows=[IndustryDailyRow.model_validate(row) for row in item["rows"]],
        )
        for item in dataset.get("industries", [])
        if item.get("rows")
    ]
    industries = (
        IndustryMarketSeries(rows_by_industry=industry_series) if industry_series else None
    )
    margin = MarginMarketSeries(
        rows=[MarginSummaryRow.model_validate(item) for item in dataset.get("margin", [])]
    )
    return resolved, breadth, industries, margin


def _summarize_deployed_scores(
    scores: list[dict[str, Any]], samples: list[Sample], stride: int
) -> dict[str, Any]:
    by_date = {sample.trade_date: sample for sample in samples}
    for item in scores:
        current = by_date[_parse_date(item["trade_date"])]
        current.features["DEPLOYED_STRUCTURAL_FRAGILITY"] = float(
            item["structural_fragility"]
        )
        current.features["DEPLOYED_STRUCTURAL_VELOCITY"] = float(
            item["structural_velocity"]
        )
    episodes = identify_episodes(samples)
    leading = [
        evaluate_signal(samples, episodes, "DEPLOYED_STRUCTURAL_FRAGILITY"),
        evaluate_signal(samples, episodes, "DEPLOYED_STRUCTURAL_VELOCITY"),
    ]
    stress_by_date = {sample.trade_date: sample.stress_active for sample in samples}
    confirmation_rows = [
        item for item in scores if _parse_date(item["trade_date"]) in stress_by_date
    ]
    confirmation = []
    for code, field in (
        ("DEPLOYED_FRACTURE_SIGNAL", "fracture_signal"),
        ("DEPLOYED_FRACTURE_CONFIRMATION", "fracture_confirmation"),
    ):
        labels = [stress_by_date[_parse_date(item["trade_date"])] for item in confirmation_rows]
        values = [float(item[field]) for item in confirmation_rows]
        confirmation.append(
            {
                "signal_code": code,
                "observations": len(values),
                "stress_observations": sum(labels),
                "contemporaneous_stress_auc": _round(roc_auc(labels, values)),
            }
        )
    score_dates = {_parse_date(item["trade_date"]) for item in scores}
    matched_leading_baselines = []
    for signal_code in sorted(SIMPLE_BASELINES):
        observed = [
            (sample, float(value))
            for sample in samples
            if sample.trade_date in score_dates
            and (value := sample.features.get(signal_code)) is not None
        ]
        by_period = {
            period: [
                item
                for item in observed
                if _period_name(item[0].trade_date) == period
            ]
            for period in (
                "TRAIN_2010_2018",
                "VALIDATE_2019_2022",
                "TEST_2023_2026",
            )
        }
        matched_leading_baselines.append(
            {
                "signal_code": signal_code,
                "observations": len(observed),
                "auc_full": _round(_auc_for(observed)),
                "auc_validate": _round(
                    _auc_for(by_period["VALIDATE_2019_2022"])
                ),
                "auc_test": _round(_auc_for(by_period["TEST_2023_2026"])),
            }
        )
    return {
        "stride": stride,
        "scores": scores,
        "leading": leading,
        "matched_leading_baselines": matched_leading_baselines,
        "confirmation": confirmation,
    }


def evaluate_deployed_scores(
    dataset: dict[str, Any], config: AppConfig, samples: list[Sample], stride: int
) -> dict[str, Any]:
    resolved, breadth, industries, margin = _build_engine_inputs(dataset, config)
    engine = DomesticMarketRuleEngine(config.domestic_market, "phoenixa-read-api")
    dates = [sample.trade_date for sample in samples][:: max(1, stride)]
    scores: list[dict[str, Any]] = []
    for position, current_date in enumerate(dates, start=1):
        sliced = [
            ResolvedIndexSeries(
                item.spec,
                item.security,
                tuple(bar for bar in item.bars if bar.trade_date <= current_date),
            )
            for item in resolved
        ]
        assessment = engine.assess(
            sliced,
            breadth=breadth,
            industries=industries,
            margin=margin,
            full_lineage=False,
        )
        if assessment.as_of_date == current_date and assessment.early_warning is not None:
            warning = assessment.early_warning
            scores.append(
                {
                    "trade_date": current_date.isoformat(),
                    "structural_fragility": warning.structural_fragility_score,
                    "structural_velocity": warning.structural_velocity_score,
                    "fracture_signal": warning.fracture_signal_score,
                    "fracture_confirmation": warning.fracture_confirmation_score,
                    "state": warning.state.value,
                    "status": assessment.status.value,
                }
            )
        if position % 50 == 0:
            print(f"deployed-score replay {position}/{len(dates)}", flush=True)
    return _summarize_deployed_scores(scores, samples, stride)


def evaluate_confirmation_baselines(
    samples: list[Sample], allowed_dates: set[date] | None = None
) -> list[dict[str, Any]]:
    metrics: list[dict[str, Any]] = []
    for signal_code in sorted(SIMPLE_BASELINES):
        observed = [
            (sample.stress_active, float(value))
            for sample in samples
            if (allowed_dates is None or sample.trade_date in allowed_dates)
            and (value := sample.features.get(signal_code)) is not None
        ]
        metrics.append(
            {
                "signal_code": signal_code,
                "observations": len(observed),
                "stress_observations": sum(label for label, _ in observed),
                "contemporaneous_stress_auc": _round(
                    roc_auc(
                        [label for label, _ in observed],
                        [score for _, score in observed],
                    )
                ),
            }
        )
    return metrics


def decide_model(
    metrics: list[dict[str, Any]],
    deployed: dict[str, Any],
    confirmation_baselines: list[dict[str, Any]],
    episode_count: int,
) -> dict[str, Any]:
    if episode_count < 5:
        return {
            "decision": "INSUFFICIENT_EVENT_HISTORY",
            "reason": f"Only {episode_count} independent stress episodes were observed; at least 5 are required.",
        }
    baselines = deployed.get("matched_leading_baselines", [])
    baseline_test = max(
        (item["auc_test"] for item in baselines if item["auc_test"] is not None),
        default=None,
    )
    structural = next(
        (
            item
            for item in deployed.get("leading", [])
            if item["signal_code"] == "DEPLOYED_STRUCTURAL_FRAGILITY"
        ),
        None,
    )
    if baseline_test is None or structural is None or structural.get("auc_test") is None:
        return {
            "decision": "INSUFFICIENT_COMPARABLE_COVERAGE",
            "reason": "A deployed structural score and a simple baseline could not both be tested out of sample.",
        }
    delta = structural["auc_test"] - baseline_test
    stable = (
        structural.get("auc_validate") is not None
        and structural["auc_validate"] >= 0.55
        and structural["auc_test"] >= 0.55
    )
    incremental = delta >= 0.03
    if stable and incremental:
        decision = "KEEP_MARKET_COMPOSITE_FOR_NEXT_VALIDATION"
        reason = "The deployed structural score is stable out of sample and exceeds the best simple baseline by at least 0.03 AUC."
    else:
        decision = "STOP_MARKET_COMPOSITE"
        reason = (
            "The deployed structural score is not both stable in validation/test and at least 0.03 AUC better than the best simple baseline. "
            "Do not continue weight or threshold tuning; retain only individually robust raw axes."
        )
    fracture = next(
        (
            item
            for item in deployed.get("confirmation", [])
            if item["signal_code"] == "DEPLOYED_FRACTURE_SIGNAL"
        ),
        None,
    )
    best_confirmation = max(
        (
            item
            for item in confirmation_baselines
            if item["contemporaneous_stress_auc"] is not None
        ),
        key=lambda item: item["contemporaneous_stress_auc"],
        default=None,
    )
    fracture_delta = (
        fracture["contemporaneous_stress_auc"]
        - best_confirmation["contemporaneous_stress_auc"]
        if fracture is not None and best_confirmation is not None
        else None
    )
    fracture_decision = (
        "KEEP_FRACTURE_CONFIRMATION"
        if fracture_delta is not None and fracture_delta >= 0.03
        else "REPLACE_F_WITH_TRANSPARENT_CONFIRMATION_BASELINES"
    )
    return {
        "decision": decision,
        "reason": reason,
        "best_simple_baseline_test_auc": baseline_test,
        "deployed_structural_test_auc": structural["auc_test"],
        "incremental_test_auc": _round(delta),
        "required_incremental_auc": 0.03,
        "fracture_signal_decision": fracture_decision,
        "best_confirmation_baseline": (
            best_confirmation["signal_code"] if best_confirmation else None
        ),
        "best_confirmation_baseline_auc": (
            best_confirmation["contemporaneous_stress_auc"]
            if best_confirmation
            else None
        ),
        "deployed_fracture_auc": (
            fracture["contemporaneous_stress_auc"] if fracture else None
        ),
        "fracture_incremental_auc": _round(fracture_delta),
    }


def _coverage(dataset: dict[str, Any]) -> dict[str, Any]:
    def bounds(rows: list[dict[str, Any]]) -> dict[str, Any]:
        dates = sorted(row["trade_date"] for row in rows)
        return {
            "rows": len(rows),
            "first_date": dates[0] if dates else None,
            "last_date": dates[-1] if dates else None,
        }

    breadth_rows = dataset["breadth"].get("rows", [])
    quality_counts: dict[str, int] = {}
    warning_counts: dict[str, int] = {}
    for row in breadth_rows:
        status = str(row.get("quality_status") or "UNKNOWN")
        quality_counts[status] = quality_counts.get(status, 0) + 1
        for warning in row.get("quality_warnings") or []:
            warning_counts[warning] = warning_counts.get(warning, 0) + 1
    return {
        "indices": {key: bounds(rows) for key, rows in dataset["indices"].items()},
        "breadth": {
            **bounds(breadth_rows),
            "quality_counts": quality_counts,
            "warning_counts": warning_counts,
        },
        "industries": {
            "series": len(dataset.get("industries", [])),
            "rows": sum(len(item.get("rows", [])) for item in dataset.get("industries", [])),
            "first_date": min(
                (item["rows"][0]["trade_date"] for item in dataset.get("industries", []) if item.get("rows")),
                default=None,
            ),
            "last_date": max(
                (item["rows"][-1]["trade_date"] for item in dataset.get("industries", []) if item.get("rows")),
                default=None,
            ),
        },
        "margin": bounds(dataset.get("margin", [])),
    }


def render_markdown(report: dict[str, Any]) -> str:
    coverage = report["coverage"]
    lines = [
        "# A股大盘结构风险模型离线证伪报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 输入来源：{report['input_source']}",
        f"- 判定：**{report['model_decision']['decision']}**",
        f"- 原因：{report['model_decision']['reason']}",
        "",
        "## 数据覆盖",
        "",
        f"- 全市场广度：{coverage['breadth']['first_date']} 至 {coverage['breadth']['last_date']}，{coverage['breadth']['rows']} 个交易日；质量分布 {coverage['breadth']['quality_counts']}。",
        f"- 申万一级行业：{coverage['industries']['series']} 个序列，{coverage['industries']['rows']} 行。",
        f"- 两融汇总：{coverage['margin']['first_date']} 至 {coverage['margin']['last_date']}，{coverage['margin']['rows']} 行。",
        f"- 有效样本：{report['sample_count']}；独立结构压力事件：{len(report['episodes'])}。",
        "",
        "## 预先声明的事件定义",
        "",
        "某交易日同时满足以下条件时为结构压力日：CSI300 20日窗口回撤不低于7%；31个申万一级行业的MA20覆盖不高于35%或20日下降不少于15个百分点；行业20日新低占比不少于20%或CSI300 5日/20日实现波动率不低于1.25。相距不超过20个交易日的压力日合并为同一事件。事件标签不复用待检的个股广度字段；领先检验只问信号后20个交易日内是否出现新事件起点。",
        "",
        "## 简单基线与原始候选因子",
        "",
        "|信号|类型|覆盖|AUC全样本|AUC验证|AUC测试|样本外提升|样本外报警占比|事件召回|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    ordered = sorted(
        report["leading_metrics"],
        key=lambda item: item["auc_test"] if item["auc_test"] is not None else -1,
        reverse=True,
    )
    for item in ordered:
        lines.append(
            "|{signal_code}|{kind}|{coverage_ratio}|{auc_full}|{auc_validate}|{auc_test}|{oos_event_rate_lift}|{oos_alert_time_share}|{episode_recall_20d}|".format(
                **{key: ("-" if value is None else value) for key, value in item.items()}
            )
        )
    lines.extend(
        [
            "",
            "## 当前已部署模型",
            "",
            "S只按时间顺序检验未来20日新事件；F只检验同期结构压力确认，不把确认能力包装成预测能力。为控制复算成本，当前模型按固定交易日步长抽样，原始候选因子仍按日评估。",
            "",
            "|信号|AUC验证|AUC测试|样本外提升|事件召回|",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for item in report["deployed_scores"]["leading"]:
        lines.append(
            f"|{item['signal_code']}|{item['auc_validate'] or '-'}|{item['auc_test'] or '-'}|{item['oos_event_rate_lift'] or '-'}|{item['episode_recall_20d'] or '-'}|"
        )
    lines.extend(
        [
            "",
            "以下简单基线使用与部署分数完全相同的抽样日期，供增量门禁直接比较：",
            "",
            "|同频率简单基线|AUC验证|AUC测试|样本数|",
            "|---|---:|---:|---:|",
        ]
    )
    for item in report["deployed_scores"]["matched_leading_baselines"]:
        lines.append(
            f"|{item['signal_code']}|{item['auc_validate'] or '-'}|{item['auc_test'] or '-'}|{item['observations']}|"
        )
    lines.extend(["", "|确认信号|同期结构压力AUC|样本数|压力样本|", "|---|---:|---:|---:|"])
    for item in (
        report["deployed_scores"]["confirmation"]
        + report["confirmation_baselines"]
    ):
        lines.append(
            f"|{item['signal_code']}|{item['contemporaneous_stress_auc'] or '-'}|{item['observations']}|{item['stress_observations']}|"
        )
    lines.extend(["", "## 事件清单", "", "|起点|结束|峰值20日回撤|最低MA20覆盖|最高新低占比|最高波动率比|", "|---|---|---:|---:|---:|---:|"])
    for item in report["episodes"]:
        lines.append(
            f"|{item['onset_date']}|{item['end_date']}|{item['peak_drawdown_20d']:.4f}|{item['minimum_above_ma20_ratio']:.4f}|{item['maximum_new_low_ratio']:.4f}|{item['maximum_volatility_ratio']:.4f}|"
        )
    lines.extend(
        [
            "",
            "## 使用边界",
            "",
            "本报告不是回测收益、下跌概率或交易信号。AUC 0.5 表示与随机排序无异；测试期结果必须同时具备跨期稳定性和相对简单基线的增量，才允许保留综合大盘预警。未通过时应删除综合分，而不是继续调权重让历史曲线更好看。2010–2021 的个股广度因证券注册表 list_date 缺失导致 SECURITY_BAR_COVERAGE_LOW；这些字段只能作为敏感性候选，不能被改标为 VALID。事件标签因此使用完整申万一级行业横截面。",
            "",
        ]
    )
    return "\n".join(lines)


def evaluate_dataset(
    dataset: dict[str, Any],
    config: AppConfig,
    deployed_stride: int,
    reused_deployed_scores: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    samples = build_samples(dataset)
    episodes = identify_episodes(samples)
    metrics = [evaluate_signal(samples, episodes, code) for code in LEADING_SIGNAL_CODES]
    deployed = (
        _summarize_deployed_scores(
            reused_deployed_scores, samples, max(1, deployed_stride)
        )
        if reused_deployed_scores is not None
        else evaluate_deployed_scores(
            dataset, config, samples, max(1, deployed_stride)
        )
    )
    deployed_dates = {
        _parse_date(item["trade_date"]) for item in deployed.get("scores", [])
    }
    confirmation_baselines = evaluate_confirmation_baselines(
        samples, deployed_dates
    )
    return {
        "schema_version": "aegis-market-falsification-report-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_source": dataset["source"],
        "coverage": _coverage(dataset),
        "sample_count": len(samples),
        "event_definition": {
            "trailing_drawdown_20d_lte": -0.07,
            "breadth_gate": "SW_L1_above_ma20_ratio <= 0.35 OR 20d drop >= 0.15",
            "confirmation_gate": "SW_L1_new_low_20_ratio >= 0.20 OR CSI300_realized_vol_5d/20d >= 1.25",
            "episode_cooldown_trading_days": 20,
            "leading_horizon_trading_days": 20,
        },
        "episodes": [
            {
                **asdict(item),
                "onset_date": item.onset_date.isoformat(),
                "end_date": item.end_date.isoformat(),
            }
            for item in episodes
        ],
        "leading_metrics": metrics,
        "deployed_scores": deployed,
        "confirmation_baselines": confirmation_baselines,
        "model_decision": decide_model(
            metrics,
            deployed,
            confirmation_baselines,
            len(episodes),
        ),
    }


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config/config.yaml")
    parser.add_argument("--environment", default="development-home")
    parser.add_argument("--start-date", type=date.fromisoformat, default=date(2010, 1, 1))
    parser.add_argument("--end-date", type=date.fromisoformat, default=date.today())
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--breadth-chunk-days", type=int, default=120)
    parser.add_argument("--request-interval-seconds", type=float, default=3.0)
    parser.add_argument("--request-timeout-seconds", type=float, default=75.0)
    parser.add_argument("--max-retries", type=int, default=2)
    parser.add_argument("--deployed-stride", type=int, default=5)
    parser.add_argument("--include-industry", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--collection-only", action="store_true")
    parser.add_argument("--evaluation-only", action="store_true")
    parser.add_argument(
        "--reuse-deployed-scores",
        action="store_true",
        help="reuse score rows from the existing report after a reporting-only change",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    if args.collection_only and args.evaluation_only:
        raise SystemExit("--collection-only and --evaluation-only are mutually exclusive")
    if not 60 <= args.breadth_chunk_days <= 120:
        raise SystemExit("--breadth-chunk-days must be between 60 and 120")
    config = load_config(args.config, args.environment)
    if not config.input_phoenixa.read_only:
        raise SystemExit("input_phoenixa must be read_only")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    dataset_path = args.output_dir / "market-falsification-input.json"
    if args.evaluation_only:
        dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    else:
        client = ReadOnlyPhoenixA(
            base_url=config.input_phoenixa.base_url,
            cache_dir=args.cache_dir,
            timeout_seconds=args.request_timeout_seconds,
            min_interval_seconds=args.request_interval_seconds,
            max_retries=args.max_retries,
        )
        dataset = collect_dataset(
            client,
            config,
            start_date=args.start_date,
            end_date=args.end_date,
            breadth_chunk_days=args.breadth_chunk_days,
            include_industry=args.include_industry,
        )
        dataset_path.write_text(
            json.dumps(dataset, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"input written: {dataset_path}", flush=True)
    if args.collection_only:
        return 0
    report_path = args.output_dir / "market-falsification-report.json"
    markdown_path = args.output_dir / "market-falsification-report.md"
    reused_scores = None
    if args.reuse_deployed_scores and report_path.exists():
        previous_report = json.loads(report_path.read_text(encoding="utf-8"))
        reused_scores = previous_report.get("deployed_scores", {}).get("scores")
        if not isinstance(reused_scores, list) or not reused_scores:
            raise SystemExit("existing report has no reusable deployed score rows")
    report = evaluate_dataset(
        dataset,
        config,
        args.deployed_stride,
        reused_deployed_scores=reused_scores,
    )
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    print(f"report written: {report_path}", flush=True)
    print(f"markdown written: {markdown_path}", flush=True)
    print(json.dumps(report["model_decision"], ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
