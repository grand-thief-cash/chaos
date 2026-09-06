from __future__ import annotations

import hashlib
import json
import math
import statistics
from dataclasses import dataclass
from datetime import date, datetime, time
from itertools import combinations
from typing import Iterable
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from aegis import __version__
from aegis.config import DomesticMarketConfig, IndexConfig
from aegis.models import (
    AssessmentLineage,
    AssessmentStatus,
    DailyBar,
    DataQuality,
    DomesticMarketAssessment,
    EarlyWarningAssessment,
    EarlyWarningLevel,
    EarlyWarningState,
    HorizonAssessment,
    IndexCoverage,
    IndexSecurity,
    MarketBreadthSeries,
    RiskComponent,
    RiskDriver,
    RiskLevel,
    SnapshotType,
)


_HORIZONS = (1, 5, 20, 60)
_MINIMUM_BREADTH_HISTORY = max(_HORIZONS)
_COMPONENT_WEIGHTS = {
    "TREND_DRAWDOWN": 0.30,
    "BREADTH": 0.20,
    "VOLATILITY": 0.20,
    "LIQUIDITY": 0.10,
    "CORRELATION": 0.10,
    "CONCENTRATION": 0.10,
}
_COMPONENT_LABELS = {
    "TREND_DRAWDOWN": "趋势与回撤",
    "BREADTH": "市场广度",
    "VOLATILITY": "波动扩张",
    "LIQUIDITY": "流动性",
    "CORRELATION": "相关性传染",
    "CONCENTRATION": "集中与分化",
}
_STRUCTURAL_WEIGHTS = {
    "BREADTH_DIVERGENCE": 0.35,
    "LEADERSHIP_CONCENTRATION": 0.30,
    "TURNOVER_CROWDING": 0.20,
    "CORRELATION_FRAGILITY": 0.15,
}
_FRACTURE_WEIGHTS = {
    "PRICE_BREAK": 0.30,
    "BREADTH_BREAK": 0.30,
    "VOLATILITY_ACCELERATION": 0.20,
    "LIQUIDITY_WITHDRAWAL": 0.10,
    "CONTAGION_TRIGGER": 0.10,
}


@dataclass(frozen=True, slots=True)
class ResolvedIndexSeries:
    spec: IndexConfig
    security: IndexSecurity | None
    bars: tuple[DailyBar, ...]


def _clip(value: float, lower: float = 0.0, upper: float = 100.0) -> float:
    return min(upper, max(lower, value))


def _round(value: float | None, digits: int = 4) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, digits)


def _mean(values: Iterable[float | None]) -> float | None:
    observed = [float(value) for value in values if value is not None]
    return statistics.fmean(observed) if observed else None


def _returns(bars: tuple[DailyBar, ...]) -> list[float]:
    values: list[float] = []
    for previous, current in zip(bars, bars[1:]):
        if previous.close > 0:
            values.append(current.close / previous.close - 1.0)
    return values


def _period_return(bars: tuple[DailyBar, ...], days: int) -> float | None:
    if len(bars) <= days or bars[-days - 1].close <= 0:
        return None
    return bars[-1].close / bars[-days - 1].close - 1.0


def _moving_average_distance(bars: tuple[DailyBar, ...], window: int) -> float | None:
    if len(bars) < window:
        return None
    average = statistics.fmean(item.close for item in bars[-window:])
    return bars[-1].close / average - 1.0 if average > 0 else None


def _realized_volatility(bars: tuple[DailyBar, ...], window: int) -> float | None:
    values = _returns(bars)
    if len(values) < window:
        return None
    return statistics.pstdev(values[-window:]) * math.sqrt(252)


def _drawdown(bars: tuple[DailyBar, ...], window: int) -> float | None:
    if len(bars) < 2:
        return None
    values = bars[-min(len(bars), max(2, window)) :]
    high = max(item.close for item in values)
    return bars[-1].close / high - 1.0 if high > 0 else None


def _amount_ratio(bars: tuple[DailyBar, ...], window: int = 20) -> float | None:
    amounts = [float(item.amount) for item in bars[-window:] if item.amount is not None and item.amount > 0]
    if len(amounts) < max(5, window // 2):
        return None
    median = statistics.median(amounts)
    latest = bars[-1].amount
    return float(latest) / median if latest is not None and latest > 0 and median > 0 else None


def _pearson(left: list[float], right: list[float]) -> float | None:
    if len(left) != len(right) or len(left) < 5:
        return None
    left_mean = statistics.fmean(left)
    right_mean = statistics.fmean(right)
    left_delta = [item - left_mean for item in left]
    right_delta = [item - right_mean for item in right]
    denominator = math.sqrt(
        sum(item * item for item in left_delta) * sum(item * item for item in right_delta)
    )
    if denominator == 0:
        return None
    return sum(a * b for a, b in zip(left_delta, right_delta)) / denominator


def _dated_returns(bars: tuple[DailyBar, ...], window: int) -> dict[date, float]:
    values: dict[date, float] = {}
    for previous, current in zip(bars, bars[1:]):
        if previous.close > 0:
            values[current.trade_date] = current.close / previous.close - 1.0
    return dict(list(values.items())[-window:])


def _average_pairwise_correlation(
    series: list[ResolvedIndexSeries],
    window: int,
    *,
    downside_dates: set[date] | None = None,
) -> float | None:
    values: list[float] = []
    returns_by_series = [_dated_returns(item.bars, window) for item in series]
    for left, right in combinations(returns_by_series, 2):
        dates = sorted(set(left) & set(right))
        if downside_dates is not None:
            dates = [item for item in dates if item in downside_dates]
        correlation = _pearson([left[item] for item in dates], [right[item] for item in dates])
        if correlation is not None:
            values.append(correlation)
    return statistics.fmean(values) if values else None


def _risk_level(score: float | None) -> RiskLevel:
    if score is None:
        return RiskLevel.UNKNOWN
    if score < 25:
        return RiskLevel.LOW
    if score < 45:
        return RiskLevel.MODERATE
    if score < 65:
        return RiskLevel.HIGH
    return RiskLevel.CRITICAL


class DomesticMarketRuleEngine:
    def __init__(self, config: DomesticMarketConfig, input_service: str) -> None:
        self.config = config
        self.input_service = input_service

    def assess(
        self,
        series: list[ResolvedIndexSeries],
        *,
        breadth: MarketBreadthSeries | None = None,
        computed_at: datetime | None = None,
    ) -> DomesticMarketAssessment:
        now = computed_at or datetime.now(tz=ZoneInfo("UTC"))
        primary = next(
            (
                item
                for item in series
                if (item.spec.exchange, item.spec.symbol)
                == (self.config.primary_exchange, self.config.primary_symbol)
            ),
            None,
        )
        if primary is None or primary.security is None or not primary.bars:
            return self._unknown(series, now, "PRIMARY_INDEX_MISSING", breadth)

        primary_index_latest_date = primary.bars[-1].trade_date
        core_indices_common_latest_date = self._latest_common_index_date(series)
        breadth_source_latest_date = self._latest_breadth_date(breadth)
        assessment_date = self.select_assessment_date(series, breadth)
        if assessment_date is None:
            return self._unknown(series, now, "NO_COMMON_ASSESSMENT_DATE", breadth)
        aligned = [
            ResolvedIndexSeries(
                item.spec,
                item.security,
                tuple(bar for bar in item.bars if bar.trade_date <= assessment_date),
            )
            for item in series
        ]
        primary = next(
            item
            for item in aligned
            if (item.spec.exchange, item.spec.symbol)
            == (self.config.primary_exchange, self.config.primary_symbol)
        )
        if len(primary.bars) < self.config.minimum_observations:
            return self._unknown(
                aligned,
                now,
                "PRIMARY_HISTORY_INSUFFICIENT",
                breadth,
            )

        aligned_breadth = self._align_breadth(breadth, assessment_date)
        usable_breadth = self._usable_breadth(aligned_breadth, assessment_date)
        quality = self._quality(
            aligned,
            assessment_date,
            aligned_breadth,
            primary_index_latest_date=primary_index_latest_date,
            core_indices_common_latest_date=core_indices_common_latest_date,
            breadth_source_latest_date=breadth_source_latest_date,
        )
        usable = [
            item
            for item in aligned
            if item.security is not None and len(item.bars) >= self.config.minimum_observations
        ]
        horizons = [
            self._assess_horizon(
                primary,
                usable,
                days,
                quality.status,
                usable_breadth,
            )
            for days in _HORIZONS
        ]
        early_warning = self._assess_early_warning(
            primary,
            usable,
            usable_breadth,
        )
        headline = next(item for item in horizons if item.horizon == "20d")
        digest = self._input_digest(aligned, aligned_breadth)
        as_of_time = datetime.combine(assessment_date, time(15, 0), ZoneInfo("Asia/Shanghai"))
        assessment_id = str(
            uuid5(
                NAMESPACE_URL,
                f"{self.config.subject_id}|POST_CLOSE|{assessment_date.isoformat()}|"
                f"{self.config.ruleset_version}|{digest}",
            )
        )
        return DomesticMarketAssessment(
            assessment_id=assessment_id,
            subject_id=self.config.subject_id,
            snapshot_type=SnapshotType.POST_CLOSE,
            as_of_date=assessment_date,
            as_of_time=as_of_time,
            data_cutoff_time=as_of_time,
            computed_at=now,
            status=quality.status,
            risk_level=headline.risk_level,
            severity_score=headline.severity_score,
            horizons=horizons,
            early_warning=early_warning,
            data_quality=quality,
            lineage=self._lineage(
                aligned,
                digest,
                primary.security.security_id,
                aligned_breadth,
            ),
        )

    def select_assessment_date(
        self,
        series: list[ResolvedIndexSeries],
        breadth: MarketBreadthSeries | None,
    ) -> date | None:
        """Return the latest usable common date, retaining the primary date as fallback."""
        primary = next(
            (
                item
                for item in series
                if (item.spec.exchange, item.spec.symbol)
                == (self.config.primary_exchange, self.config.primary_symbol)
            ),
            None,
        )
        if primary is None or primary.security is None or not primary.bars:
            return None
        primary_date = primary.bars[-1].trade_date
        common_index_dates = self._common_index_dates(series)
        if (
            not common_index_dates
            or breadth is None
            or breadth.breadth_scope != "FULL_SH_SZ_STOCK_UNIVERSE"
        ):
            return primary_date

        rows = sorted(breadth.rows, key=lambda item: item.trade_date)
        common_candidates = [
            row.trade_date
            for position, row in enumerate(rows)
            if position + 1 >= _MINIMUM_BREADTH_HISTORY
            and row.quality_status == AssessmentStatus.VALID
            and row.trade_date in common_index_dates
            and row.trade_date <= primary_date
        ]
        return max(common_candidates) if common_candidates else primary_date

    def _common_index_dates(
        self,
        series: list[ResolvedIndexSeries],
    ) -> set[date]:
        by_identity = {
            (item.spec.exchange, item.spec.symbol): item
            for item in series
        }
        date_sets: list[set[date]] = []
        for spec in self.config.indices:
            item = by_identity.get((spec.exchange, spec.symbol))
            if item is None or item.security is None or not item.bars:
                return set()
            date_sets.append({bar.trade_date for bar in item.bars})
        return set.intersection(*date_sets) if date_sets else set()

    def _latest_common_index_date(
        self,
        series: list[ResolvedIndexSeries],
    ) -> date | None:
        dates = self._common_index_dates(series)
        return max(dates) if dates else None

    @staticmethod
    def _latest_breadth_date(
        breadth: MarketBreadthSeries | None,
    ) -> date | None:
        return max((row.trade_date for row in breadth.rows), default=None) if breadth else None

    def _unknown(
        self,
        series: list[ResolvedIndexSeries],
        now: datetime,
        reason: str,
        breadth: MarketBreadthSeries | None = None,
    ) -> DomesticMarketAssessment:
        digest = self._input_digest(series, breadth)
        coverage = self._coverage(series, None)
        quality = DataQuality(
            status=AssessmentStatus.UNKNOWN,
            confidence_score=0,
            expected_index_count=len(self.config.indices),
            resolved_index_count=sum(item.security is not None for item in series),
            usable_index_count=0,
            breadth_scope="CORE_INDEX_PROXY",
            minimum_observations=self.config.minimum_observations,
            index_coverage=coverage,
            stale_or_missing_indices=[
                item.name
                for item in coverage
                if item.security_id is None or item.last_date is None
            ],
            insufficient_history_indices=[
                item.name
                for item in coverage
                if item.security_id is not None
                and item.observations > 0
                and item.observations < self.config.minimum_observations
            ],
            reason_codes=[reason, "SECURITY_BREADTH_NOT_AVAILABLE"],
        )
        return DomesticMarketAssessment(
            assessment_id=str(uuid5(NAMESPACE_URL, f"{self.config.subject_id}|UNKNOWN|{reason}|{digest}")),
            subject_id=self.config.subject_id,
            snapshot_type=SnapshotType.POST_CLOSE,
            as_of_date=None,
            as_of_time=None,
            data_cutoff_time=None,
            computed_at=now,
            status=AssessmentStatus.UNKNOWN,
            risk_level=RiskLevel.UNKNOWN,
            severity_score=None,
            horizons=[],
            data_quality=quality,
            lineage=self._lineage(series, digest, None, breadth),
        )

    @staticmethod
    def _align_breadth(
        breadth: MarketBreadthSeries | None,
        assessment_date: date,
    ) -> MarketBreadthSeries | None:
        if breadth is None:
            return None
        rows = sorted(
            (row for row in breadth.rows if row.trade_date <= assessment_date),
            key=lambda item: item.trade_date,
        )
        return breadth.model_copy(
            update={
                "rows": rows,
                "as_of_date": rows[-1].trade_date if rows else None,
            }
        )

    @staticmethod
    def _usable_breadth(
        breadth: MarketBreadthSeries | None,
        assessment_date: date,
    ) -> MarketBreadthSeries | None:
        if breadth is None or not breadth.rows:
            return None
        latest = breadth.rows[-1]
        if (
            breadth.breadth_scope != "FULL_SH_SZ_STOCK_UNIVERSE"
            or latest.trade_date != assessment_date
            or latest.quality_status != AssessmentStatus.VALID
            or len(breadth.rows) < _MINIMUM_BREADTH_HISTORY
        ):
            return None
        return breadth

    def _quality(
        self,
        series: list[ResolvedIndexSeries],
        assessment_date: date,
        breadth: MarketBreadthSeries | None,
        *,
        primary_index_latest_date: date | None,
        core_indices_common_latest_date: date | None,
        breadth_source_latest_date: date | None,
    ) -> DataQuality:
        coverage = self._coverage(series, assessment_date)
        resolved = sum(item.security_id is not None for item in coverage)
        usable = sum(item.usable for item in coverage)
        reasons: list[str] = []
        stale_or_missing = [
            item.name
            for item in coverage
            if item.security_id is None
            or item.last_date is None
            or not item.current_on_assessment_date
        ]
        insufficient_history = [
            item.name
            for item in coverage
            if item.security_id is not None
            and item.observations > 0
            and item.observations < self.config.minimum_observations
        ]
        if resolved < len(coverage):
            reasons.append("CORE_INDEX_NOT_RESOLVED")
        if usable < len(coverage):
            reasons.append("CORE_INDEX_HISTORY_INCOMPLETE")
        if stale_or_missing:
            reasons.append("CORE_INDEX_STALE_OR_MISSING")
        latest_breadth = breadth.rows[-1] if breadth is not None and breadth.rows else None
        breadth_usable = self._usable_breadth(breadth, assessment_date) is not None
        if latest_breadth is None:
            reasons.append("SECURITY_BREADTH_NOT_AVAILABLE")
        elif latest_breadth.trade_date != assessment_date:
            reasons.append("SECURITY_BREADTH_STALE_OR_MISSING")
        elif latest_breadth.quality_status != AssessmentStatus.VALID:
            reasons.append("SECURITY_BREADTH_DEGRADED")
            reasons.extend(latest_breadth.quality_warnings)
        elif breadth is not None and len(breadth.rows) < _MINIMUM_BREADTH_HISTORY:
            reasons.append("SECURITY_BREADTH_HISTORY_INCOMPLETE")
        coverage_ratio = usable / len(coverage) if coverage else 0
        confidence = 50 + 30 * coverage_ratio + (20 if breadth_usable else 0)
        if stale_or_missing:
            confidence -= min(20, len(stale_or_missing) * 4)
        status = (
            AssessmentStatus.VALID
            if usable == len(coverage) and not stale_or_missing and breadth_usable
            else AssessmentStatus.DEGRADED
        )
        alignment_dates = (
            primary_index_latest_date,
            core_indices_common_latest_date,
            breadth_source_latest_date,
        )
        alignment_applied = any(
            item is not None and item != assessment_date for item in alignment_dates
        )
        alignment_note = None
        if alignment_applied:
            alignment_note = (
                f"计算采用最后共同有效交易日 {assessment_date.isoformat()}。"
                f"主基准原始最新日期 {primary_index_latest_date.isoformat() if primary_index_latest_date else '未知'}；"
                f"七个核心指数最后共同日期 {core_indices_common_latest_date.isoformat() if core_indices_common_latest_date else '未知'}；"
                f"全市场宽度原始最新日期 {breadth_source_latest_date.isoformat() if breadth_source_latest_date else '未知'}。"
                "原始日期差异已在计算截面中对齐，不会因此改用指数代理。"
            )
        return DataQuality(
            status=status,
            confidence_score=round(_clip(confidence), 1),
            expected_index_count=len(coverage),
            resolved_index_count=resolved,
            usable_index_count=usable,
            breadth_scope=(
                "FULL_SH_SZ_STOCK_UNIVERSE" if breadth_usable else "CORE_INDEX_PROXY"
            ),
            minimum_observations=self.config.minimum_observations,
            index_coverage=coverage,
            stale_or_missing_indices=stale_or_missing,
            insufficient_history_indices=insufficient_history,
            reason_codes=list(dict.fromkeys(reasons)),
            breadth_as_of_date=latest_breadth.trade_date if latest_breadth else None,
            breadth_expected_security_count=(
                latest_breadth.eligible_security_count if latest_breadth else 0
            ),
            breadth_observed_security_count=(
                latest_breadth.observed_security_count if latest_breadth else 0
            ),
            breadth_coverage_ratio=latest_breadth.coverage_ratio if latest_breadth else None,
            breadth_methodology_version=(
                breadth.methodology_version if breadth is not None else None
            ),
            breadth_warnings=(latest_breadth.quality_warnings if latest_breadth else []),
            alignment_applied=alignment_applied,
            calculation_date=assessment_date,
            primary_index_latest_date=primary_index_latest_date,
            core_indices_common_latest_date=core_indices_common_latest_date,
            breadth_source_latest_date=breadth_source_latest_date,
            alignment_note=alignment_note,
        )

    def _coverage(
        self,
        series: list[ResolvedIndexSeries],
        assessment_date: date | None,
    ) -> list[IndexCoverage]:
        result: list[IndexCoverage] = []
        for item in series:
            observations = len(item.bars)
            first_date = item.bars[0].trade_date if item.bars else None
            last_date = item.bars[-1].trade_date if item.bars else None
            current = assessment_date is not None and last_date == assessment_date
            result.append(
                IndexCoverage(
                    security_id=item.security.security_id if item.security else None,
                    exchange=item.spec.exchange,
                    symbol=item.spec.symbol,
                    name=item.spec.name,
                    observations=observations,
                    first_date=first_date,
                    last_date=last_date,
                    current_on_assessment_date=current,
                    usable=item.security is not None and observations >= self.config.minimum_observations,
                )
            )
        return result

    def _assess_horizon(
        self,
        primary: ResolvedIndexSeries,
        usable: list[ResolvedIndexSeries],
        days: int,
        status: AssessmentStatus,
        breadth: MarketBreadthSeries | None,
    ) -> HorizonAssessment:
        primary_return = _period_return(primary.bars, days) or 0.0
        ma_window = 20 if days <= 20 else 60
        ma_distance = _moving_average_distance(primary.bars, ma_window) or 0.0
        drawdown = _drawdown(primary.bars, max(20, days)) or 0.0
        index_returns = [value for item in usable if (value := _period_return(item.bars, days)) is not None]
        positive_ratio = sum(value > 0 for value in index_returns) / len(index_returns) if index_returns else 0.0
        above_ma_values = [
            value
            for item in usable
            if (value := _moving_average_distance(item.bars, ma_window)) is not None
        ]
        above_ma_ratio = sum(value > 0 for value in above_ma_values) / len(above_ma_values) if above_ma_values else 0.0
        breadth_metrics: dict[str, float | int | str | None]
        if breadth is not None:
            breadth_window = breadth.rows[-min(days, len(breadth.rows)) :]
            advance_values = [
                row.advance_ratio
                for row in breadth_window
                if row.advance_ratio is not None
            ]
            latest_breadth = breadth.rows[-1]
            full_advance_ratio = (
                statistics.fmean(advance_values) if advance_values else 0.0
            )
            full_above_ma_ratio = (
                latest_breadth.above_ma60_ratio
                if days == 60
                else latest_breadth.above_ma20_ratio
            )
            if full_above_ma_ratio is None:
                full_above_ma_ratio = 0.0
            new_high_ratio = latest_breadth.new_high_20_ratio or 0.0
            new_low_ratio = latest_breadth.new_low_20_ratio or 0.0
            high_low_stress = _clip(
                (new_low_ratio - new_high_ratio + 0.02) / 0.12 * 100
            )
            breadth_score = (
                (1 - full_advance_ratio) * 35
                + (1 - full_above_ma_ratio) * 45
                + high_low_stress * 0.20
            )
            breadth_metrics = {
                "scope": breadth.breadth_scope,
                "security_count": latest_breadth.observed_security_count,
                "eligible_security_count": latest_breadth.eligible_security_count,
                "coverage_ratio": _round(latest_breadth.coverage_ratio),
                "advance_ratio_window_average": _round(full_advance_ratio),
                "advance_ratio_window_days": days,
                "above_moving_average_ratio": _round(full_above_ma_ratio),
                "moving_average_window": 60 if days == 60 else 20,
                "new_high_20_ratio": _round(new_high_ratio),
                "new_low_20_ratio": _round(new_low_ratio),
            }
        else:
            breadth_score = (1 - positive_ratio) * 60 + (1 - above_ma_ratio) * 40
            breadth_metrics = {
                "scope": "CORE_INDEX_PROXY",
                "index_count": len(index_returns),
                "positive_return_ratio": _round(positive_ratio),
                "above_moving_average_ratio": _round(above_ma_ratio),
            }
        vol_short_window = max(5, min(days, 20))
        vol_short = _realized_volatility(primary.bars, vol_short_window) or 0.0
        vol_long = _realized_volatility(primary.bars, 60) or _realized_volatility(primary.bars, 20) or 0.0
        vol_ratio = vol_short / vol_long if vol_long > 0 else 1.0
        amount_ratio = _amount_ratio(primary.bars)
        primary_returns_by_date = _dated_returns(primary.bars, 60)
        downside_dates = {key for key, value in primary_returns_by_date.items() if value < 0}
        average_correlation = _average_pairwise_correlation(usable, 20)
        downside_correlation = _average_pairwise_correlation(
            usable,
            60,
            downside_dates=downside_dates,
        )
        dispersion = statistics.pstdev(index_returns) if len(index_returns) >= 2 else 0.0
        by_symbol = {item.spec.symbol: _period_return(item.bars, days) for item in usable}
        style_spreads = [
            abs((by_symbol.get("000852") or 0.0) - primary_return),
            abs((by_symbol.get("399006") or 0.0) - primary_return),
            abs((by_symbol.get("000688") or 0.0) - primary_return),
        ]
        style_spread = max(style_spreads)

        return_limit = {1: 0.025, 5: 0.06, 20: 0.12, 60: 0.20}[days]
        drawdown_limit = {1: 0.04, 5: 0.07, 20: 0.14, 60: 0.24}[days]
        dispersion_limit = {1: 0.025, 5: 0.06, 20: 0.12, 60: 0.22}[days]
        trend_score = (
            0.45 * _clip(-primary_return / return_limit * 100)
            + 0.30 * _clip(-ma_distance / 0.08 * 100)
            + 0.25 * _clip(-drawdown / drawdown_limit * 100)
        )
        volatility_score = (
            0.65 * _clip((vol_ratio - 0.9) / 1.1 * 100)
            + 0.35 * _clip((vol_long - 0.12) / 0.28 * 100)
        )
        liquidity_score = 0.0
        if amount_ratio is not None:
            liquidity_score = 0.7 * _clip((1 - amount_ratio) / 0.5 * 100)
        liquidity_score += 0.3 * _clip(-primary_return / return_limit * 100)
        correlation_score = (
            0.4 * _clip(((average_correlation or 0) - 0.25) / 0.65 * 100)
            + 0.4 * _clip(((downside_correlation or 0) - 0.25) / 0.65 * 100)
            + 0.2 * (1 - positive_ratio) * 100
        )
        concentration_score = (
            0.55 * _clip(dispersion / dispersion_limit * 100)
            + 0.45 * _clip(style_spread / dispersion_limit * 100)
        )

        values = {
            "TREND_DRAWDOWN": (trend_score, {
                "primary_return": _round(primary_return),
                "moving_average_window": ma_window,
                "moving_average_distance": _round(ma_distance),
                "window_drawdown": _round(drawdown),
            }),
            "BREADTH": (breadth_score, breadth_metrics),
            "VOLATILITY": (volatility_score, {
                "short_window": vol_short_window,
                "short_realized_volatility": _round(vol_short),
                "long_realized_volatility": _round(vol_long),
                "short_long_ratio": _round(vol_ratio),
            }),
            "LIQUIDITY": (liquidity_score, {
                "amount_to_20d_median": _round(amount_ratio),
                "primary_return": _round(primary_return),
            }),
            "CORRELATION": (correlation_score, {
                "average_20d_correlation": _round(average_correlation),
                "downside_60d_correlation": _round(downside_correlation),
                "downside_observation_count": len(downside_dates),
            }),
            "CONCENTRATION": (concentration_score, {
                "cross_index_return_dispersion": _round(dispersion),
                "maximum_style_spread": _round(style_spread),
            }),
        }
        components: list[RiskComponent] = []
        for code, (raw_score, metrics) in values.items():
            score = round(_clip(raw_score), 1)
            weight = _COMPONENT_WEIGHTS[code]
            component_status = (
                AssessmentStatus.DEGRADED
                if code == "BREADTH" and breadth is None
                else AssessmentStatus.VALID
            )
            components.append(
                RiskComponent(
                    code=code,
                    label=_COMPONENT_LABELS[code],
                    score=score,
                    weight=weight,
                    contribution=round(score * weight, 2),
                    status=component_status,
                    summary=self._component_summary(code, metrics),
                    metrics=metrics,
                )
            )
        aggregate = round(sum(item.contribution for item in components), 1)
        drivers = sorted(
            [self._component_driver(item, days) for item in components],
            key=lambda item: item.contribution,
            reverse=True,
        )[:5]
        return HorizonAssessment(
            horizon=f"{days}d",
            horizon_trading_days=days,
            status=status,
            risk_level=_risk_level(aggregate),
            severity_score=aggregate,
            components=components,
            top_drivers=drivers,
        )

    def _assess_early_warning(
        self,
        primary: ResolvedIndexSeries,
        usable: list[ResolvedIndexSeries],
        breadth: MarketBreadthSeries | None,
    ) -> EarlyWarningAssessment:
        primary_return_1d = _period_return(primary.bars, 1) or 0.0
        primary_return_5d = _period_return(primary.bars, 5) or 0.0
        primary_return_20d = _period_return(primary.bars, 20) or 0.0
        primary_ma20 = _moving_average_distance(primary.bars, 20) or 0.0
        primary_drawdown_20d = _drawdown(primary.bars, 20) or 0.0

        returns_5d = [
            value
            for item in usable
            if (value := _period_return(item.bars, 5)) is not None
        ]
        returns_20d_by_symbol = {
            item.spec.symbol: value
            for item in usable
            if (value := _period_return(item.bars, 20)) is not None
        }
        returns_20d = list(returns_20d_by_symbol.values())
        positive_5d_ratio = (
            sum(value > 0 for value in returns_5d) / len(returns_5d)
            if returns_5d
            else 0.5
        )
        positive_20d_ratio = (
            sum(value > 0 for value in returns_20d) / len(returns_20d)
            if returns_20d
            else 0.5
        )
        above_ma20_values = [
            value
            for item in usable
            if (value := _moving_average_distance(item.bars, 20)) is not None
        ]
        proxy_above_ma20_ratio = (
            sum(value > 0 for value in above_ma20_values) / len(above_ma20_values)
            if above_ma20_values
            else 0.5
        )

        breadth_status = AssessmentStatus.VALID if breadth is not None else AssessmentStatus.DEGRADED
        latest_breadth = breadth.rows[-1] if breadth is not None and breadth.rows else None
        if latest_breadth is not None:
            rows = breadth.rows
            short_advance = _mean(row.advance_ratio for row in rows[-5:])
            prior_advance = _mean(row.advance_ratio for row in rows[-25:-5])
            latest_advance = latest_breadth.advance_ratio
            latest_above_ma20 = latest_breadth.above_ma20_ratio
            latest_above_ma60 = latest_breadth.above_ma60_ratio
            previous_above_ma20 = rows[-6].above_ma20_ratio if len(rows) >= 6 else None
            new_high_ratio = latest_breadth.new_high_20_ratio or 0.0
            new_low_ratio = latest_breadth.new_low_20_ratio or 0.0
            amount_values = [
                float(row.total_amount)
                for row in rows[-60:]
                if row.total_amount is not None and row.total_amount > 0
            ]
            recent_amount = _mean(
                row.total_amount
                for row in rows[-5:]
                if row.total_amount is not None and row.total_amount > 0
            )
            amount_median = statistics.median(amount_values) if amount_values else None
            market_amount_ratio = (
                recent_amount / amount_median
                if recent_amount is not None and amount_median is not None and amount_median > 0
                else None
            )
            market_correlation = latest_breadth.mean_market_correlation_20d
            market_median_return = latest_breadth.median_return
        else:
            short_advance = positive_5d_ratio
            prior_advance = positive_20d_ratio
            latest_advance = positive_5d_ratio
            latest_above_ma20 = proxy_above_ma20_ratio
            latest_above_ma60 = positive_20d_ratio
            previous_above_ma20 = positive_20d_ratio
            new_high_ratio = 0.0
            new_low_ratio = 0.0
            market_amount_ratio = _amount_ratio(primary.bars)
            market_correlation = _average_pairwise_correlation(usable, 20)
            market_median_return = primary_return_1d

        short_advance = short_advance if short_advance is not None else 0.5
        prior_advance = prior_advance if prior_advance is not None else short_advance
        latest_advance = latest_advance if latest_advance is not None else short_advance
        latest_above_ma20 = latest_above_ma20 if latest_above_ma20 is not None else 0.5
        latest_above_ma60 = latest_above_ma60 if latest_above_ma60 is not None else 0.5
        previous_above_ma20 = (
            previous_above_ma20 if previous_above_ma20 is not None else latest_above_ma20
        )
        market_amount_ratio = market_amount_ratio if market_amount_ratio is not None else 1.0
        market_correlation = market_correlation if market_correlation is not None else 0.45
        market_median_return = market_median_return if market_median_return is not None else 0.0
        breadth_momentum = short_advance - prior_advance

        participation_weakness = _clip((0.65 - latest_above_ma20) / 0.40 * 100)
        persistent_weakness = _clip((0.60 - latest_above_ma60) / 0.40 * 100)
        breadth_decay = _clip((-breadth_momentum - 0.02) / 0.18 * 100)
        high_low_stress = _clip((new_low_ratio - new_high_ratio + 0.01) / 0.10 * 100)
        price_strength = _clip(max(primary_return_20d, 0.0) / 0.10 * 100)
        price_breadth_divergence = price_strength * (
            0.6 * breadth_decay + 0.4 * participation_weakness
        ) / 100
        breadth_divergence_score = (
            0.25 * participation_weakness
            + 0.15 * persistent_weakness
            + 0.25 * breadth_decay
            + 0.15 * high_low_stress
            + 0.20 * price_breadth_divergence
        )

        return_dispersion = statistics.pstdev(returns_20d) if len(returns_20d) >= 2 else 0.0
        style_spread = max(
            (
                abs(value - primary_return_20d)
                for symbol, value in returns_20d_by_symbol.items()
                if symbol != primary.spec.symbol
            ),
            default=0.0,
        )
        growth_outperformance = max(
            (
                returns_20d_by_symbol.get(symbol, primary_return_20d) - primary_return_20d
                for symbol in ("000852", "399006", "000688")
            ),
            default=0.0,
        )
        leadership_concentration_score = (
            0.40 * _clip(return_dispersion / 0.06 * 100)
            + 0.35 * _clip(style_spread / 0.12 * 100)
            + 0.25 * _clip(max(growth_outperformance, 0.0) / 0.12 * 100)
        )

        turnover_crowding = _clip((market_amount_ratio - 1.10) / 0.80 * 100)
        turnover_crowding_score = turnover_crowding * (
            0.65 + 0.35 * participation_weakness / 100
        )

        index_correlation = _average_pairwise_correlation(usable, 20)
        correlation_observed = max(market_correlation, index_correlation or -1.0)
        correlation_fragility_score = _clip((correlation_observed - 0.45) / 0.45 * 100)

        structural_values = {
            "BREADTH_DIVERGENCE": (
                breadth_divergence_score,
                "价格仍强但参与度收缩时，结构脆弱度会提前上升。",
                {
                    "primary_return_20d": _round(primary_return_20d),
                    "advance_ratio_5d": _round(short_advance),
                    "advance_ratio_prior_20d": _round(prior_advance),
                    "breadth_momentum": _round(breadth_momentum),
                    "above_ma20_ratio": _round(latest_above_ma20),
                    "above_ma60_ratio": _round(latest_above_ma60),
                    "new_high_20_ratio": _round(new_high_ratio),
                    "new_low_20_ratio": _round(new_low_ratio),
                },
                breadth_status,
            ),
            "LEADERSHIP_CONCENTRATION": (
                leadership_concentration_score,
                "核心指数收益分化和成长风格单边溢价用于识别狭窄领涨。",
                {
                    "cross_index_return_dispersion_20d": _round(return_dispersion),
                    "maximum_style_spread_20d": _round(style_spread),
                    "growth_outperformance_20d": _round(growth_outperformance),
                },
                AssessmentStatus.VALID,
            ),
            "TURNOVER_CROWDING": (
                turnover_crowding_score,
                "全市场成交拥挤必须与参与度狭窄同时出现才形成高分。",
                {
                    "market_amount_to_60d_median": _round(market_amount_ratio),
                    "participation_weakness": _round(participation_weakness),
                },
                breadth_status,
            ),
            "CORRELATION_FRAGILITY": (
                correlation_fragility_score,
                "相关性升高意味着表面分散的指数可能暴露于同一风险叙事。",
                {
                    "market_correlation_20d": _round(market_correlation),
                    "core_index_correlation_20d": _round(index_correlation),
                },
                AssessmentStatus.VALID,
            ),
        }
        structural_dimensions = self._warning_components(
            structural_values,
            _STRUCTURAL_WEIGHTS,
        )
        structural_score = round(
            sum(item.contribution for item in structural_dimensions),
            1,
        )

        price_break_score = (
            0.25 * _clip(-primary_return_1d / 0.03 * 100)
            + 0.35 * _clip(-primary_return_5d / 0.07 * 100)
            + 0.20 * _clip(-primary_ma20 / 0.06 * 100)
            + 0.20 * _clip(-primary_drawdown_20d / 0.12 * 100)
        )
        above_ma20_drop = max(previous_above_ma20 - latest_above_ma20, 0.0)
        breadth_break_score = (
            0.25 * _clip((0.50 - latest_advance) / 0.30 * 100)
            + 0.30 * _clip(-breadth_momentum / 0.15 * 100)
            + 0.25 * _clip(above_ma20_drop / 0.20 * 100)
            + 0.20 * _clip(new_low_ratio / 0.10 * 100)
        )

        volatility_5d = _realized_volatility(primary.bars, 5) or 0.0
        volatility_20d = _realized_volatility(primary.bars, 20) or volatility_5d
        prior_volatility_5d = _realized_volatility(primary.bars[:-5], 5) or volatility_5d
        volatility_ratio = volatility_5d / volatility_20d if volatility_20d > 0 else 1.0
        volatility_acceleration = (
            volatility_5d / prior_volatility_5d if prior_volatility_5d > 0 else 1.0
        )
        volatility_acceleration_score = (
            0.60 * _clip((volatility_ratio - 1.0) / 1.0 * 100)
            + 0.40 * _clip((volatility_acceleration - 1.0) / 1.0 * 100)
        )

        sell_pressure = _clip(-market_median_return / 0.03 * 100)
        abnormal_turnover = _clip(abs(market_amount_ratio - 1.0) / 0.80 * 100)
        liquidity_withdrawal_score = sell_pressure * (
            0.60 + 0.40 * abnormal_turnover / 100
        )

        primary_returns_by_date = _dated_returns(primary.bars, 60)
        downside_dates = {key for key, value in primary_returns_by_date.items() if value < 0}
        downside_correlation = _average_pairwise_correlation(
            usable,
            60,
            downside_dates=downside_dates,
        )
        negative_5d_ratio = (
            sum(value < 0 for value in returns_5d) / len(returns_5d)
            if returns_5d
            else 0.0
        )
        contagion_trigger_score = (
            0.60 * _clip((negative_5d_ratio - 0.35) / 0.65 * 100)
            + 0.40 * _clip(((downside_correlation or 0.0) - 0.45) / 0.45 * 100)
        )

        fracture_values = {
            "PRICE_BREAK": (
                price_break_score,
                "1/5日跌幅、跌破MA20和短窗回撤共同识别价格破裂。",
                {
                    "primary_return_1d": _round(primary_return_1d),
                    "primary_return_5d": _round(primary_return_5d),
                    "ma20_distance": _round(primary_ma20),
                    "drawdown_20d": _round(primary_drawdown_20d),
                },
                AssessmentStatus.VALID,
            ),
            "BREADTH_BREAK": (
                breadth_break_score,
                "上涨参与度、MA20覆盖和新低比例的快速恶化用于识别内部破裂。",
                {
                    "latest_advance_ratio": _round(latest_advance),
                    "breadth_momentum": _round(breadth_momentum),
                    "above_ma20_drop_5d": _round(above_ma20_drop),
                    "new_low_20_ratio": _round(new_low_ratio),
                },
                breadth_status,
            ),
            "VOLATILITY_ACCELERATION": (
                volatility_acceleration_score,
                "观察波动率变化速度，而不是等待波动率绝对水平已经很高。",
                {
                    "volatility_5d": _round(volatility_5d),
                    "volatility_20d": _round(volatility_20d),
                    "volatility_5d_to_20d": _round(volatility_ratio),
                    "volatility_acceleration": _round(volatility_acceleration),
                },
                AssessmentStatus.VALID,
            ),
            "LIQUIDITY_WITHDRAWAL": (
                liquidity_withdrawal_score,
                "市场中位收益转负并伴随成交异常时，视为承接能力下降。",
                {
                    "market_median_return": _round(market_median_return),
                    "market_amount_to_60d_median": _round(market_amount_ratio),
                },
                breadth_status,
            ),
            "CONTAGION_TRIGGER": (
                contagion_trigger_score,
                "多数核心指数同步下跌且下行相关性升高时，风险由局部向全局扩散。",
                {
                    "negative_core_index_ratio_5d": _round(negative_5d_ratio),
                    "downside_correlation_60d": _round(downside_correlation),
                },
                AssessmentStatus.VALID,
            ),
        }
        fracture_dimensions = self._warning_components(
            fracture_values,
            _FRACTURE_WEIGHTS,
        )
        fracture_score = round(
            sum(item.contribution for item in fracture_dimensions),
            1,
        )

        state, alert_level = self._warning_state(
            structural_score,
            fracture_score,
            primary_return_5d,
            breadth_momentum,
        )
        summary = {
            EarlyWarningState.NORMAL: "结构与破裂信号均低，当前没有形成结构性预警。",
            EarlyWarningState.BUILDUP: "脆弱因素正在积累或短期压力开始抬升，进入观察状态。",
            EarlyWarningState.FRAGILE: "市场结构已经脆弱，但尚未出现明确的快速破裂信号。",
            EarlyWarningState.BREAKING: "市场内部出现快速破裂，但结构性脆弱度尚未同时达到高位。",
            EarlyWarningState.CONTAGION: "高结构脆弱度与快速破裂同时出现，风险可能进入扩散阶段。",
            EarlyWarningState.REPAIR: "此前脆弱结构仍在，但价格与广度开始修复，继续观察修复持续性。",
        }[state]
        state_basis = {
            EarlyWarningState.NORMAL: "结构脆弱度低于 45 且破裂信号低于 40。",
            EarlyWarningState.BUILDUP: "结构脆弱度达到 45 或破裂信号达到 40，但尚未同时达到高信号门槛。",
            EarlyWarningState.FRAGILE: "结构脆弱度达到 60，破裂信号尚未达到 55。",
            EarlyWarningState.BREAKING: "破裂信号达到 55，结构脆弱度尚未达到 60。",
            EarlyWarningState.CONTAGION: "结构脆弱度达到 60 且破裂信号达到 55。",
            EarlyWarningState.REPAIR: "结构脆弱度仍不低于 45，但破裂信号低于 35，且 5 日价格和广度动量转正。",
        }[state]
        business_alert = {
            EarlyWarningState.NORMAL: "维持常规盘后监测，无需新增专项风险复核。",
            EarlyWarningState.BUILDUP: "纳入每日风险观察清单，复核高分结构维度和组合集中暴露。",
            EarlyWarningState.FRAGILE: "启动结构性风险专题复核，检查组合在高脆弱风格与行业上的暴露。",
            EarlyWarningState.BREAKING: "启动快速断裂复核，跟踪广度、流动性和跨市场同步恶化范围。",
            EarlyWarningState.CONTAGION: "升级至风险负责人，联合复核结构暴露、流动性压力与风险扩散范围。",
            EarlyWarningState.REPAIR: "保留风险观察，复核价格与广度修复是否一致，暂不按风险解除处理。",
        }[state]
        top_signals = sorted(
            [
                RiskDriver(
                    feature_code=f"{item.code.lower()}_v1",
                    label=item.label,
                    dimension=(
                        "STRUCTURAL_FRAGILITY"
                        if item.code in _STRUCTURAL_WEIGHTS
                        else "FRACTURE_SIGNAL"
                    ),
                    direction="UP_RISK" if item.score >= 35 else "DOWN_RISK",
                    observed_value=item.score,
                    threshold=60,
                    contribution=item.contribution,
                    description=item.summary,
                )
                for item in (*structural_dimensions, *fracture_dimensions)
            ],
            key=lambda item: item.contribution,
            reverse=True,
        )[:6]
        unavailable = ["VALUATION", "LEVERAGE", "INDUSTRY_CROWDING"]
        if breadth is None:
            unavailable.append("FULL_MARKET_BREADTH")
        return EarlyWarningAssessment(
            state=state,
            alert_level=alert_level,
            structural_fragility_score=structural_score,
            fracture_signal_score=fracture_score,
            structural_dimensions=structural_dimensions,
            fracture_dimensions=fracture_dimensions,
            top_signals=top_signals,
            unavailable_dimensions=unavailable,
            summary=summary,
            state_basis=state_basis,
            business_alert=business_alert,
        )

    @staticmethod
    def _warning_components(
        values: dict[
            str,
            tuple[float, str, dict[str, float | int | str | None], AssessmentStatus],
        ],
        weights: dict[str, float],
    ) -> list[RiskComponent]:
        labels = {
            "BREADTH_DIVERGENCE": "价格与广度背离",
            "LEADERSHIP_CONCENTRATION": "领涨集中与风格溢价",
            "TURNOVER_CROWDING": "成交拥挤",
            "CORRELATION_FRAGILITY": "相关性脆弱",
            "PRICE_BREAK": "价格破裂",
            "BREADTH_BREAK": "广度破裂",
            "VOLATILITY_ACCELERATION": "波动率加速",
            "LIQUIDITY_WITHDRAWAL": "流动性撤退",
            "CONTAGION_TRIGGER": "同步传染",
        }
        components: list[RiskComponent] = []
        for code, (raw_score, summary, metrics, component_status) in values.items():
            score = round(_clip(raw_score), 1)
            weight = weights[code]
            components.append(
                RiskComponent(
                    code=code,
                    label=labels[code],
                    score=score,
                    weight=weight,
                    contribution=round(score * weight, 2),
                    status=component_status,
                    summary=summary,
                    metrics=metrics,
                )
            )
        return components

    @staticmethod
    def _warning_state(
        structural_score: float,
        fracture_score: float,
        primary_return_5d: float,
        breadth_momentum: float,
    ) -> tuple[EarlyWarningState, EarlyWarningLevel]:
        if (
            structural_score >= 45
            and fracture_score < 35
            and primary_return_5d > 0
            and breadth_momentum > 0.04
        ):
            return EarlyWarningState.REPAIR, EarlyWarningLevel.RECOVERY
        if structural_score >= 60 and fracture_score >= 55:
            return EarlyWarningState.CONTAGION, EarlyWarningLevel.ALERT
        if fracture_score >= 55:
            return EarlyWarningState.BREAKING, EarlyWarningLevel.WARNING
        if structural_score >= 60:
            return EarlyWarningState.FRAGILE, EarlyWarningLevel.WARNING
        if structural_score >= 45 or fracture_score >= 40:
            return EarlyWarningState.BUILDUP, EarlyWarningLevel.WATCH
        return EarlyWarningState.NORMAL, EarlyWarningLevel.NONE

    @staticmethod
    def _component_summary(code: str, metrics: dict[str, object]) -> str:
        if code == "TREND_DRAWDOWN":
            return "主基准期限收益、均线距离与窗口回撤的联合规则。"
        if code == "BREADTH":
            if metrics.get("scope") == "FULL_SH_SZ_STOCK_UNIVERSE":
                return "沪深全股票涨跌、均线参与度与创新高低的联合规则。"
            return "当前仅使用七个核心指数代理，尚不是全 A 股股票广度。"
        if code == "VOLATILITY":
            return "主基准短期实现波动率相对中期波动率的扩张程度。"
        if code == "LIQUIDITY":
            return "主基准成交额相对 20 日中位数，并结合下跌压力。"
        if code == "CORRELATION":
            return "核心指数普通与下行相关性反映分散失效脆弱度。"
        return "核心指数收益离散度与大小盘、成长风格分化程度。"

    @staticmethod
    def _component_driver(component: RiskComponent, days: int) -> RiskDriver:
        observed: float | int | str | None
        threshold: float | int | str | None
        if component.code == "TREND_DRAWDOWN":
            observed = component.metrics.get("primary_return")
            threshold = {1: -0.025, 5: -0.06, 20: -0.12, 60: -0.20}[days]
        elif component.code == "BREADTH":
            observed = component.metrics.get(
                "advance_ratio_window_average",
                component.metrics.get("positive_return_ratio"),
            )
            threshold = 0.5
        elif component.code == "VOLATILITY":
            observed = component.metrics.get("short_long_ratio")
            threshold = 1.0
        elif component.code == "LIQUIDITY":
            observed = component.metrics.get("amount_to_20d_median")
            threshold = 0.85
        elif component.code == "CORRELATION":
            observed = component.metrics.get("downside_60d_correlation")
            threshold = 0.65
        else:
            observed = component.metrics.get("maximum_style_spread")
            threshold = {1: 0.025, 5: 0.06, 20: 0.12, 60: 0.22}[days]
        return RiskDriver(
            feature_code=f"{component.code.lower()}_{days}d_v1",
            label=component.label,
            dimension=component.code,
            direction="UP_RISK" if component.score >= 25 else "DOWN_RISK",
            observed_value=observed,
            threshold=threshold,
            contribution=component.contribution,
            description=component.summary,
        )

    def _lineage(
        self,
        series: list[ResolvedIndexSeries],
        digest: str,
        primary_security_id: int | None,
        breadth: MarketBreadthSeries | None = None,
    ) -> AssessmentLineage:
        security_ids = sorted(
            item.security.security_id for item in series if item.security is not None
        )
        return AssessmentLineage(
            engine_version=f"aegis-{__version__}",
            ruleset_version=self.config.ruleset_version,
            input_service=self.input_service,
            input_access_mode="READ_ONLY_GET",
            primary_security_id=primary_security_id,
            input_security_ids=security_ids,
            input_digest=digest,
            breadth_methodology_version=(
                breadth.methodology_version if breadth is not None else None
            ),
            breadth_source_table=breadth.source_table if breadth is not None else None,
        )

    @staticmethod
    def _input_digest(
        series: Iterable[ResolvedIndexSeries],
        breadth: MarketBreadthSeries | None = None,
    ) -> str:
        index_inputs = []
        for item in sorted(series, key=lambda value: (value.spec.exchange, value.spec.symbol)):
            index_inputs.append(
                {
                    "exchange": item.spec.exchange,
                    "symbol": item.spec.symbol,
                    "security_id": item.security.security_id if item.security else None,
                    "bars": [
                        [
                            bar.trade_date.isoformat(),
                            bar.open,
                            bar.high,
                            bar.low,
                            bar.close,
                            bar.volume,
                            bar.amount,
                        ]
                        for bar in item.bars
                    ],
                }
            )
        breadth_inputs = None
        if breadth is not None:
            breadth_inputs = {
                "scope": breadth.breadth_scope,
                "methodology_version": breadth.methodology_version,
                "source_table": breadth.source_table,
                "rows": [
                    row.model_dump(mode="json")
                    for row in sorted(breadth.rows, key=lambda item: item.trade_date)
                ],
            }
        canonical = {
            "indices": index_inputs,
            "market_breadth": breadth_inputs,
        }
        payload = json.dumps(canonical, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
