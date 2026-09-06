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
    IndustryMarketSeries,
    IndustryRiskSignal,
    IndustrySeries,
    MarginMarketSeries,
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
    "PARTICIPATION_WEAKNESS": 0.35,
    "CONCENTRATION_CROWDING": 0.30,
    "CORRELATION_FRAGILITY": 0.10,
    "VALUATION_STRETCH": 0.15,
    "LEVERAGE_BUILDUP": 0.10,
}
_FRACTURE_WEIGHTS = {
    "PRICE_BREAK": 0.25,
    "BREADTH_BREAK": 0.25,
    "VOLATILITY_ACCELERATION": 0.25,
    "LIQUIDITY_WITHDRAWAL": 0.10,
    "CONTAGION_TRIGGER": 0.15,
}


@dataclass(frozen=True, slots=True)
class ResolvedIndexSeries:
    spec: IndexConfig
    security: IndexSecurity | None
    bars: tuple[DailyBar, ...]


@dataclass(frozen=True, slots=True)
class IndustryRiskCalculation:
    as_of_date: date
    universe_size: int
    signals: tuple[IndustryRiskSignal, ...]
    crowding_score: float
    crowding_metrics: dict[str, float | int | str | None]
    valuation_score: float | None
    valuation_metrics: dict[str, float | int | str | None]


def _clip(value: float, lower: float = 0.0, upper: float = 100.0) -> float:
    return min(upper, max(lower, value))


def _round(value: float | None, digits: int = 4) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, digits)


def _mean(values: Iterable[float | None]) -> float | None:
    observed = [float(value) for value in values if value is not None]
    return statistics.fmean(observed) if observed else None


def _percentile_rank(value: float, history: Iterable[float]) -> float | None:
    observed = sorted(float(item) for item in history if math.isfinite(item))
    if not observed:
        return None
    below = sum(item < value for item in observed)
    equal = sum(item == value for item in observed)
    return (below + 0.5 * equal) / len(observed) * 100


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
        industries: IndustryMarketSeries | None = None,
        margin: MarginMarketSeries | None = None,
        computed_at: datetime | None = None,
        full_lineage: bool = True,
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
            return self._unknown(
                series,
                now,
                "PRIMARY_INDEX_MISSING",
                breadth,
                industries,
                margin,
            )

        primary_index_latest_date = primary.bars[-1].trade_date
        core_indices_common_latest_date = self._latest_common_index_date(series)
        breadth_source_latest_date = self._latest_breadth_date(breadth)
        assessment_date = self.select_assessment_date(series, breadth)
        if assessment_date is None:
            return self._unknown(
                series,
                now,
                "NO_COMMON_ASSESSMENT_DATE",
                breadth,
                industries,
                margin,
            )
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
                industries,
                margin,
            )

        aligned_breadth = self._align_breadth(breadth, assessment_date)
        aligned_industries = self._align_industries(industries, assessment_date)
        aligned_margin = self._align_margin(margin, assessment_date)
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
            aligned_industries,
            aligned_margin,
        )
        headline = next(item for item in horizons if item.horizon == "20d")
        digest = (
            self._input_digest(
                aligned,
                aligned_breadth,
                aligned_industries,
                aligned_margin,
            )
            if full_lineage
            else self._summary_input_digest(
                aligned,
                aligned_breadth,
                aligned_industries,
                aligned_margin,
            )
        )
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
                aligned_industries,
                aligned_margin,
                early_warning,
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
        industries: IndustryMarketSeries | None = None,
        margin: MarginMarketSeries | None = None,
    ) -> DomesticMarketAssessment:
        digest = self._input_digest(series, breadth, industries, margin)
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
            lineage=self._lineage(
                series,
                digest,
                None,
                breadth,
                industries,
                margin,
                None,
            ),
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
    def _align_industries(
        industries: IndustryMarketSeries | None,
        assessment_date: date,
    ) -> IndustryMarketSeries | None:
        if industries is None:
            return None
        return industries.model_copy(
            update={
                "rows_by_industry": [
                    item.model_copy(
                        update={
                            "rows": [
                                row for row in item.rows if row.trade_date <= assessment_date
                            ]
                        }
                    )
                    for item in industries.rows_by_industry
                ]
            }
        )

    @staticmethod
    def _align_margin(
        margin: MarginMarketSeries | None,
        assessment_date: date,
    ) -> MarginMarketSeries | None:
        if margin is None:
            return None
        return margin.model_copy(
            update={
                "rows": [row for row in margin.rows if row.trade_date <= assessment_date]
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

    @staticmethod
    def _calculate_industry_risk(
        industries: IndustryMarketSeries | None,
        assessment_date: date,
    ) -> IndustryRiskCalculation | None:
        if industries is None:
            return None

        latest_date_counts: dict[date, int] = {}
        candidates: list[IndustrySeries] = []
        for item in industries.rows_by_industry:
            rows = [
                row
                for row in item.rows
                if row.trade_date <= assessment_date and row.close > 0
            ]
            if len(rows) < 253:
                continue
            candidates.append(item.model_copy(update={"rows": rows}))
            latest_date_counts[rows[-1].trade_date] = (
                latest_date_counts.get(rows[-1].trade_date, 0) + 1
            )
        minimum_cross_section = min(
            20,
            max(2, math.ceil(len(candidates) * 0.70)),
        )
        common_dates = [
            value
            for value, count in latest_date_counts.items()
            if count >= minimum_cross_section
        ]
        if not common_dates:
            return None
        industry_date = max(common_dates)
        if (assessment_date - industry_date).days > 10:
            return None

        usable: list[IndustrySeries] = []
        for item in candidates:
            rows = [row for row in item.rows if row.trade_date <= industry_date]
            if len(rows) >= 253 and rows[-1].trade_date == industry_date:
                usable.append(item.model_copy(update={"rows": rows}))
        if len(usable) < minimum_cross_section:
            return None

        returns_20d = {
            item.category.id: item.rows[-1].close / item.rows[-21].close - 1
            for item in usable
        }
        median_return_20d = statistics.median(returns_20d.values())

        daily_returns: dict[int, dict[date, float]] = {}
        leadership_date_counts: dict[date, int] = {}
        for item in usable:
            values: dict[date, float] = {}
            for previous, current in zip(item.rows, item.rows[1:]):
                if previous.close > 0:
                    values[current.trade_date] = current.close / previous.close - 1
                    leadership_date_counts[current.trade_date] = (
                        leadership_date_counts.get(current.trade_date, 0) + 1
                    )
            daily_returns[item.category.id] = values
        leadership_dates = sorted(
            value
            for value, count in leadership_date_counts.items()
            if count >= minimum_cross_section
        )[-20:]
        daily_medians = {
            current_date: statistics.median(
                values[current_date]
                for values in daily_returns.values()
                if current_date in values
            )
            for current_date in leadership_dates
        }

        amounts_by_date: dict[date, dict[int, float]] = {}
        for item in usable:
            for row in item.rows[-760:]:
                if row.amount is not None and row.amount > 0:
                    amounts_by_date.setdefault(row.trade_date, {})[
                        item.category.id
                    ] = float(row.amount)
        amount_dates = sorted(
            value
            for value, observed in amounts_by_date.items()
            if len(observed) >= minimum_cross_section
        )[-755:]
        shares_by_industry: dict[int, list[float]] = {
            item.category.id: [] for item in usable
        }
        hhi_daily: list[float] = []
        for current_date in amount_dates:
            observed = amounts_by_date[current_date]
            total = sum(observed.values())
            if total <= 0:
                continue
            date_shares = [value / total for value in observed.values()]
            hhi_daily.append(sum(value * value for value in date_shares))
            for category_id in shares_by_industry:
                if category_id in observed:
                    shares_by_industry[category_id].append(observed[category_id] / total)

        hhi_5d = [
            statistics.fmean(hhi_daily[position - 4 : position + 1])
            for position in range(4, len(hhi_daily))
        ]
        current_hhi = hhi_5d[-1] if hhi_5d else None
        hhi_percentile = (
            _percentile_rank(current_hhi, hhi_5d[-750:])
            if current_hhi is not None
            else None
        )

        signals: list[IndustryRiskSignal] = []
        for item in usable:
            category_id = item.category.id
            rows = item.rows
            current_return = returns_20d[category_id]
            relative_return = current_return - median_return_20d
            rolling_returns = [
                rows[position].close / rows[position - 20].close - 1
                for position in range(max(20, len(rows) - 750), len(rows))
                if rows[position - 20].close > 0
            ]
            return_percentile = _percentile_rank(current_return, rolling_returns) or 0.0

            shares = shares_by_industry.get(category_id, [])
            moving_shares = [
                statistics.fmean(shares[position - 4 : position + 1])
                for position in range(4, len(shares))
            ]
            current_share = moving_shares[-1] if moving_shares else None
            share_percentile = (
                _percentile_rank(current_share, moving_shares[-750:])
                if current_share is not None
                else None
            )

            recent_amounts = [
                float(row.amount)
                for row in rows[-5:]
                if row.amount is not None and row.amount > 0
            ]
            history_amounts = [
                float(row.amount)
                for row in rows[-252:]
                if row.amount is not None and row.amount > 0
            ]
            amount_ratio = (
                statistics.fmean(recent_amounts) / statistics.median(history_amounts)
                if len(recent_amounts) >= 3
                and len(history_amounts) >= 120
                and statistics.median(history_amounts) > 0
                else None
            )
            leadership_observations = [
                daily_returns[category_id][current_date]
                > daily_medians[current_date]
                for current_date in leadership_dates
                if current_date in daily_returns[category_id]
            ]
            leadership_persistence = (
                sum(leadership_observations) / len(leadership_observations)
                if leadership_observations
                else None
            )

            latest = rows[-1]
            positive_pe = [
                float(row.pe)
                for row in rows[-1250:]
                if row.pe is not None and row.pe > 0
            ]
            positive_pb = [
                float(row.pb)
                for row in rows[-1250:]
                if row.pb is not None and row.pb > 0
            ]
            pe_percentile = (
                _percentile_rank(float(latest.pe), positive_pe)
                if latest.pe is not None and latest.pe > 0
                else None
            )
            pb_percentile = (
                _percentile_rank(float(latest.pb), positive_pb)
                if latest.pb is not None and latest.pb > 0
                else None
            )
            valuation_values = [
                (pe_percentile, 0.60),
                (pb_percentile, 0.40),
            ]
            valuation_weight = sum(
                weight for value, weight in valuation_values if value is not None
            )
            valuation_score = (
                sum(value * weight for value, weight in valuation_values if value is not None)
                / valuation_weight
                if valuation_weight > 0
                else None
            )

            strength_extreme = (
                0.65 * _clip((return_percentile - 60) / 40 * 100)
                + 0.35 * _clip(max(relative_return, 0.0) / 0.15 * 100)
            )
            share_extreme = _clip(((share_percentile or 0.0) - 60) / 40 * 100)
            turnover_surge = (
                _clip((amount_ratio - 1.05) / 0.95 * 100)
                if amount_ratio is not None
                else 0.0
            )
            leadership_extreme = (
                _clip((leadership_persistence - 0.55) / 0.40 * 100)
                if leadership_persistence is not None
                else 0.0
            )
            crowding_score = (
                0.30 * strength_extreme
                + 0.30 * share_extreme
                + 0.25 * turnover_surge
                + 0.15 * leadership_extreme
            )
            available_risk_weight = 0.65 + (0.35 if valuation_score is not None else 0.0)
            crowding_weight = 0.65 / available_risk_weight
            effective_valuation_weight = (
                0.35 / available_risk_weight if valuation_score is not None else 0.0
            )
            crowding_contribution = crowding_score * crowding_weight
            valuation_contribution = (
                valuation_score * effective_valuation_weight
                if valuation_score is not None
                else None
            )
            risk_score = crowding_contribution + (valuation_contribution or 0.0)
            signals.append(
                IndustryRiskSignal(
                    category_id=category_id,
                    code=item.category.code,
                    index_code=item.category.index_code,
                    name=item.category.name,
                    trade_date=industry_date,
                    risk_score=round(_clip(risk_score), 1),
                    crowding_score=round(_clip(crowding_score), 1),
                    valuation_score=(
                        round(_clip(valuation_score), 1)
                        if valuation_score is not None
                        else None
                    ),
                    crowding_weight=round(crowding_weight, 4),
                    valuation_weight=round(effective_valuation_weight, 4),
                    crowding_contribution=round(crowding_contribution, 2),
                    valuation_contribution=(
                        round(valuation_contribution, 2)
                        if valuation_contribution is not None
                        else None
                    ),
                    valuation_status=(
                        AssessmentStatus.VALID
                        if valuation_score is not None
                        else AssessmentStatus.UNKNOWN
                    ),
                    return_20d=_round(current_return),
                    relative_return_20d=_round(relative_return),
                    amount_share_5d=_round(current_share, 6),
                    amount_share_percentile=_round(share_percentile, 1),
                    amount_to_252d_median=_round(amount_ratio),
                    leadership_persistence_20d=_round(leadership_persistence),
                    pe=_round(latest.pe),
                    pe_percentile=_round(pe_percentile, 1),
                    pb=_round(latest.pb),
                    pb_percentile=_round(pb_percentile, 1),
                )
            )

        signals.sort(key=lambda item: item.risk_score, reverse=True)
        crowding_scores = sorted(
            (item.crowding_score for item in signals), reverse=True
        )
        valuation_scores = sorted(
            (
                item.valuation_score
                for item in signals
                if item.valuation_score is not None
            ),
            reverse=True,
        )
        top3_crowding = statistics.fmean(crowding_scores[:3])
        high_crowding_ratio = sum(value >= 70 for value in crowding_scores) / len(
            crowding_scores
        )
        hhi_extreme = _clip(((hhi_percentile or 0.0) - 50) / 50 * 100)
        aggregate_crowding = (
            0.55 * top3_crowding
            + 0.25 * hhi_extreme
            + 0.20 * high_crowding_ratio * 100
        )
        top5_valuation = (
            statistics.fmean(valuation_scores[:5]) if valuation_scores else None
        )
        high_valuation_ratio = (
            sum(value >= 80 for value in valuation_scores) / len(valuation_scores)
            if valuation_scores
            else None
        )
        aggregate_valuation = (
            0.70 * top5_valuation + 0.30 * high_valuation_ratio * 100
            if top5_valuation is not None and high_valuation_ratio is not None
            else None
        )
        return IndustryRiskCalculation(
            as_of_date=industry_date,
            universe_size=len(signals),
            signals=tuple(signals),
            crowding_score=round(_clip(aggregate_crowding), 1),
            crowding_metrics={
                "industry_count": len(signals),
                "top3_crowding_average": _round(top3_crowding, 1),
                "high_crowding_industry_ratio": _round(high_crowding_ratio),
                "amount_hhi_5d": _round(current_hhi, 6),
                "amount_hhi_percentile": _round(hhi_percentile, 1),
                "aggregation_method": "55% TOP3_CROWDING + 25% AMOUNT_HHI_EXTREME + 20% HIGH_CROWDING_RATIO",
                "industry_as_of_date": industry_date.isoformat(),
            },
            valuation_score=(
                round(_clip(aggregate_valuation), 1)
                if aggregate_valuation is not None
                else None
            ),
            valuation_metrics={
                "industry_count": len(signals),
                "top5_valuation_average": _round(top5_valuation, 1),
                "high_valuation_industry_ratio": _round(high_valuation_ratio),
                "valuation_observed_industry_count": len(valuation_scores),
                "valuation_coverage_ratio": _round(
                    len(valuation_scores) / len(signals)
                ),
                "aggregation_method": "70% TOP5_VALUATION_EXTREMENESS + 30% HIGH_VALUATION_RATIO",
                "industry_as_of_date": industry_date.isoformat(),
            },
        )

    def calculate_industry_risk(
        self,
        industries: IndustryMarketSeries | None,
        assessment_date: date,
    ) -> IndustryRiskCalculation | None:
        """Calculate a peer-relative industry snapshot for a bounded hierarchy scope."""
        return self._calculate_industry_risk(industries, assessment_date)

    @staticmethod
    def _calculate_leverage_risk(
        industries: IndustryMarketSeries | None,
        margin: MarginMarketSeries | None,
        assessment_date: date,
    ) -> tuple[
        float,
        str,
        dict[str, float | int | str | None],
        AssessmentStatus,
        date,
    ] | None:
        if industries is None or margin is None:
            return None

        caps_by_date: dict[date, list[float]] = {}
        for item in industries.rows_by_industry:
            for row in item.rows:
                if (
                    row.trade_date <= assessment_date
                    and row.total_cap is not None
                    and row.total_cap > 0
                ):
                    caps_by_date.setdefault(row.trade_date, []).append(
                        float(row.total_cap)
                    )
        market_cap_by_date = {
            current_date: sum(values) * 10_000
            for current_date, values in caps_by_date.items()
            if len(values) >= 20
        }
        ratios: list[tuple[date, float, float, float]] = []
        for row in margin.rows:
            market_cap = market_cap_by_date.get(row.trade_date)
            if (
                row.trade_date <= assessment_date
                and row.margin_total_balance is not None
                and row.margin_total_balance > 0
                and market_cap is not None
                and market_cap > 0
            ):
                ratios.append(
                    (
                        row.trade_date,
                        float(row.margin_total_balance) / market_cap,
                        float(row.margin_total_balance),
                        market_cap,
                    )
                )
        if len(ratios) < 253:
            return None
        current_date, current_ratio, current_balance, current_market_cap = ratios[-1]
        if (assessment_date - current_date).days > 10:
            return None
        ratio_percentile = _percentile_rank(
            current_ratio,
            (value[1] for value in ratios[-1250:]),
        )
        change_20d = current_ratio / ratios[-21][1] - 1 if ratios[-21][1] > 0 else 0.0
        change_60d = current_ratio / ratios[-61][1] - 1 if ratios[-61][1] > 0 else 0.0
        score = (
            0.50 * (ratio_percentile or 0.0)
            + 0.30 * _clip(max(change_20d, 0.0) / 0.08 * 100)
            + 0.20 * _clip(max(change_60d, 0.0) / 0.18 * 100)
        )
        return (
            round(_clip(score), 1),
            "融资余额占申万一级行业总市值的历史位置与20/60日增速共同识别杠杆积累。",
            {
                "margin_to_market_cap": _round(current_ratio, 6),
                "margin_ratio_percentile": _round(ratio_percentile, 1),
                "margin_ratio_change_20d": _round(change_20d),
                "margin_ratio_change_60d": _round(change_60d),
                "margin_total_balance": _round(current_balance, 0),
                "industry_total_market_cap": _round(current_market_cap, 0),
                "history_observations": len(ratios),
                "market_cap_reported_unit_scale": 10_000,
                "leverage_as_of_date": current_date.isoformat(),
            },
            AssessmentStatus.VALID,
            current_date,
        )

    def _assess_early_warning(
        self,
        primary: ResolvedIndexSeries,
        usable: list[ResolvedIndexSeries],
        breadth: MarketBreadthSeries | None,
        industries: IndustryMarketSeries | None,
        margin: MarginMarketSeries | None,
    ) -> EarlyWarningAssessment:
        assessment_date = primary.bars[-1].trade_date
        industry_risk = self._calculate_industry_risk(industries, assessment_date)
        leverage_risk = self._calculate_leverage_risk(
            industries,
            margin,
            assessment_date,
        )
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
            prior_amount = _mean(
                row.total_amount
                for row in rows[-10:-5]
                if row.total_amount is not None and row.total_amount > 0
            )
            amount_median = statistics.median(amount_values) if amount_values else None
            market_amount_ratio = (
                recent_amount / amount_median
                if recent_amount is not None and amount_median is not None and amount_median > 0
                else None
            )
            market_amount_acceleration = (
                recent_amount / prior_amount - 1
                if recent_amount is not None and prior_amount is not None and prior_amount > 0
                else 0.0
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
            market_amount_acceleration = 0.0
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
        market_amount_acceleration = (
            market_amount_acceleration
            if market_amount_acceleration is not None
            else 0.0
        )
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
        prior_returns_20d = [
            value
            for item in usable
            if (value := _period_return(item.bars[:-5], 20)) is not None
        ]
        prior_return_dispersion = (
            statistics.pstdev(prior_returns_20d)
            if len(prior_returns_20d) >= 2
            else return_dispersion
        )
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
        if (
            latest_breadth is not None
            and latest_breadth.mean_market_correlation_20d is not None
        ):
            correlation_source = "FULL_MARKET"
            correlation_observed = market_correlation
            correlation_fragility_score = _clip(
                (correlation_observed - 0.35) / 0.35 * 100
            )
        else:
            correlation_source = "CORE_INDEX_PROXY"
            correlation_observed = index_correlation or 0.70
            correlation_fragility_score = _clip(
                (correlation_observed - 0.70) / 0.25 * 100
            )

        concentration_parts = [
            (leadership_concentration_score, 0.40),
            (turnover_crowding_score, 0.20),
        ]
        if industry_risk is not None:
            concentration_parts.append((industry_risk.crowding_score, 0.40))
        concentration_weight = sum(weight for _, weight in concentration_parts)
        concentration_crowding_score = sum(
            score * weight for score, weight in concentration_parts
        ) / concentration_weight

        above_ma20_drop = max(previous_above_ma20 - latest_above_ma20, 0.0)
        participation_velocity = (
            0.45 * _clip((-breadth_momentum - 0.01) / 0.12 * 100)
            + 0.35 * _clip(above_ma20_drop / 0.15 * 100)
            + 0.20 * _clip((new_low_ratio - new_high_ratio) / 0.08 * 100)
        )
        concentration_velocity = (
            0.55
            * _clip((return_dispersion - prior_return_dispersion) / 0.04 * 100)
            + 0.45
            * _clip((market_amount_acceleration - 0.05) / 0.40 * 100)
            * (0.50 + 0.50 * participation_weakness / 100)
        )
        velocity_parts = [
            (participation_velocity, 0.65),
            (concentration_velocity, 0.25),
        ]
        if leverage_risk is not None:
            leverage_change_20d = float(
                leverage_risk[2].get("margin_ratio_change_20d") or 0.0
            )
            velocity_parts.append(
                (_clip(max(leverage_change_20d, 0.0) / 0.08 * 100), 0.10)
            )
        velocity_weight = sum(weight for _, weight in velocity_parts)
        structural_velocity_score = round(
            sum(score * weight for score, weight in velocity_parts) / velocity_weight,
            1,
        )

        structural_values = {
            "PARTICIPATION_WEAKNESS": (
                breadth_divergence_score,
                "参与度水平、恶化速度及价格与广度背离共同描述市场内部健康度。",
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
            "CONCENTRATION_CROWDING": (
                concentration_crowding_score,
                "领涨、成交和行业拥挤先聚合为一个集中度机制，避免同一现象重复计分。",
                {
                    "leadership_concentration_score": _round(
                        leadership_concentration_score, 1
                    ),
                    "turnover_crowding_score": _round(turnover_crowding_score, 1),
                    "industry_crowding_score": (
                        _round(industry_risk.crowding_score, 1)
                        if industry_risk is not None
                        else None
                    ),
                    "cross_index_return_dispersion_20d": _round(return_dispersion),
                    "prior_cross_index_return_dispersion_20d": _round(
                        prior_return_dispersion
                    ),
                    "maximum_style_spread_20d": _round(style_spread),
                    "growth_outperformance_20d": _round(growth_outperformance),
                    "market_amount_to_60d_median": _round(market_amount_ratio),
                    "market_amount_5d_acceleration": _round(
                        market_amount_acceleration
                    ),
                },
                breadth_status,
            ),
            "CORRELATION_FRAGILITY": (
                correlation_fragility_score,
                "优先使用全市场相关性；仅在全市场数据不可用时使用按独立刻度校准的核心指数代理。",
                {
                    "correlation_source": correlation_source,
                    "correlation_observed": _round(correlation_observed),
                    "market_correlation_20d": _round(market_correlation),
                    "core_index_correlation_20d": _round(index_correlation),
                },
                AssessmentStatus.VALID,
            ),
        }
        if industry_risk is not None:
            if industry_risk.valuation_score is not None:
                structural_values["VALUATION_STRETCH"] = (
                    industry_risk.valuation_score,
                    "估值极端度只提高结构脆弱性，不能独立解释为泡沫或必跌；大盘采用Top5与高极端行业占比的非线性聚合。",
                    industry_risk.valuation_metrics,
                    AssessmentStatus.VALID,
                )
        if leverage_risk is not None:
            structural_values["LEVERAGE_BUILDUP"] = leverage_risk[:4]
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
        fracture_confirmation_score = round(
            max(
                volatility_acceleration_score,
                liquidity_withdrawal_score,
                contagion_trigger_score,
            ),
            1,
        )
        if fracture_score >= 55 and fracture_confirmation_score < 35:
            fracture_score = 54.9

        state, alert_level = self._warning_state(
            structural_score,
            structural_velocity_score,
            fracture_score,
            fracture_confirmation_score,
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
            EarlyWarningState.NORMAL: "结构水平低于 50、结构加速度未形成联合抬升，且破裂信号低于 40。",
            EarlyWarningState.BUILDUP: "结构水平达到 50，或结构水平达到 45 且加速度达到 55，或破裂信号达到 40。",
            EarlyWarningState.FRAGILE: "结构脆弱度达到 60，破裂信号尚未达到 55。",
            EarlyWarningState.BREAKING: "破裂信号达到 55、至少一个快速确认轴达到 35，结构脆弱度尚未达到 60。",
            EarlyWarningState.CONTAGION: "结构脆弱度达到 60，且经快速确认门禁后的破裂信号达到 55。",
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
        unavailable: list[str] = []
        if industry_risk is None:
            unavailable.extend(["VALUATION", "INDUSTRY_CROWDING"])
        elif industry_risk.valuation_score is None:
            unavailable.append("VALUATION")
        if leverage_risk is None:
            unavailable.append("LEVERAGE")
        if breadth is None:
            unavailable.append("FULL_MARKET_BREADTH")
        return EarlyWarningAssessment(
            state=state,
            alert_level=alert_level,
            structural_fragility_score=structural_score,
            structural_level_score=structural_score,
            structural_velocity_score=structural_velocity_score,
            fracture_signal_score=fracture_score,
            fracture_confirmation_score=fracture_confirmation_score,
            structural_dimensions=structural_dimensions,
            fracture_dimensions=fracture_dimensions,
            top_signals=top_signals,
            industry_signals=(list(industry_risk.signals) if industry_risk else []),
            industry_as_of_date=(industry_risk.as_of_date if industry_risk else None),
            leverage_as_of_date=(leverage_risk[4] if leverage_risk else None),
            industry_universe_size=(industry_risk.universe_size if industry_risk else 0),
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
            "PARTICIPATION_WEAKNESS": "市场参与度脆弱",
            "CONCENTRATION_CROWDING": "集中与拥挤",
            "CORRELATION_FRAGILITY": "相关性脆弱",
            "INDUSTRY_CROWDING": "行业结构拥挤",
            "VALUATION_STRETCH": "行业估值极端度",
            "LEVERAGE_BUILDUP": "融资杠杆积累",
            "PRICE_BREAK": "价格破裂",
            "BREADTH_BREAK": "广度破裂",
            "VOLATILITY_ACCELERATION": "波动率加速",
            "LIQUIDITY_WITHDRAWAL": "流动性撤退",
            "CONTAGION_TRIGGER": "同步传染",
        }
        available_weight = sum(weights[code] for code in values)
        components: list[RiskComponent] = []
        for code, (raw_score, summary, metrics, component_status) in values.items():
            score = round(_clip(raw_score), 1)
            weight = weights[code] / available_weight if available_weight > 0 else 0.0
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
        structural_velocity_score: float,
        fracture_score: float,
        fracture_confirmation_score: float,
    ) -> tuple[EarlyWarningState, EarlyWarningLevel]:
        confirmed_fracture = (
            fracture_score >= 55 and fracture_confirmation_score >= 35
        )
        if structural_score >= 60 and confirmed_fracture:
            return EarlyWarningState.CONTAGION, EarlyWarningLevel.ALERT
        if confirmed_fracture:
            return EarlyWarningState.BREAKING, EarlyWarningLevel.WARNING
        if structural_score >= 60:
            return EarlyWarningState.FRAGILE, EarlyWarningLevel.WARNING
        if (
            structural_score >= 50
            or (structural_score >= 45 and structural_velocity_score >= 55)
            or fracture_score >= 40
        ):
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
        industries: IndustryMarketSeries | None = None,
        margin: MarginMarketSeries | None = None,
        early_warning: EarlyWarningAssessment | None = None,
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
            industry_methodology_version=(
                "swhy-hierarchical-structural-risk-v0.3.0"
                if early_warning is not None and early_warning.industry_as_of_date is not None
                else None
            ),
            industry_source_table=(
                industries.source_table if industries is not None else None
            ),
            industry_as_of_date=(
                early_warning.industry_as_of_date if early_warning is not None else None
            ),
            margin_source_table=margin.source_table if margin is not None else None,
            margin_as_of_date=(
                early_warning.leverage_as_of_date if early_warning is not None else None
            ),
        )

    @staticmethod
    def _summary_input_digest(
        series: Iterable[ResolvedIndexSeries],
        breadth: MarketBreadthSeries | None = None,
        industries: IndustryMarketSeries | None = None,
        margin: MarginMarketSeries | None = None,
    ) -> str:
        canonical = {
            "indices": [
                {
                    "exchange": item.spec.exchange,
                    "symbol": item.spec.symbol,
                    "security_id": item.security.security_id if item.security else None,
                    "observations": len(item.bars),
                    "latest": (
                        item.bars[-1].model_dump(mode="json") if item.bars else None
                    ),
                }
                for item in sorted(
                    series,
                    key=lambda value: (value.spec.exchange, value.spec.symbol),
                )
            ],
            "market_breadth": (
                breadth.rows[-1].model_dump(mode="json")
                if breadth is not None and breadth.rows
                else None
            ),
            "industries": (
                [
                    {
                        "category_id": item.category.id,
                        "observations": len(item.rows),
                        "latest": (
                            item.rows[-1].model_dump(mode="json") if item.rows else None
                        ),
                    }
                    for item in sorted(
                        industries.rows_by_industry,
                        key=lambda value: value.category.id,
                    )
                ]
                if industries is not None
                else None
            ),
            "margin": (
                {
                    "observations": len(margin.rows),
                    "latest": margin.rows[-1].model_dump(mode="json"),
                }
                if margin is not None and margin.rows
                else None
            ),
        }
        payload = json.dumps(canonical, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _input_digest(
        series: Iterable[ResolvedIndexSeries],
        breadth: MarketBreadthSeries | None = None,
        industries: IndustryMarketSeries | None = None,
        margin: MarginMarketSeries | None = None,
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
        industry_inputs = None
        if industries is not None:
            industry_inputs = {
                "source": industries.source,
                "taxonomy": industries.taxonomy,
                "market": industries.market,
                "source_table": industries.source_table,
                "rows_by_industry": [
                    {
                        "category": item.category.model_dump(mode="json"),
                        "rows": [row.model_dump(mode="json") for row in item.rows],
                    }
                    for item in sorted(
                        industries.rows_by_industry,
                        key=lambda value: value.category.id,
                    )
                ],
            }
        margin_inputs = None
        if margin is not None:
            margin_inputs = {
                "market": margin.market,
                "source_table": margin.source_table,
                "rows": [row.model_dump(mode="json") for row in margin.rows],
            }
        canonical = {
            "indices": index_inputs,
            "market_breadth": breadth_inputs,
            "industries": industry_inputs,
            "margin": margin_inputs,
        }
        payload = json.dumps(canonical, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
