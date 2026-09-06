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
    HorizonAssessment,
    IndexCoverage,
    IndexSecurity,
    RiskComponent,
    RiskDriver,
    RiskLevel,
    SnapshotType,
)


_HORIZONS = (1, 5, 20, 60)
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
            return self._unknown(series, now, "PRIMARY_INDEX_MISSING")

        assessment_date = primary.bars[-1].trade_date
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
            return self._unknown(aligned, now, "PRIMARY_HISTORY_INSUFFICIENT")

        quality = self._quality(aligned, assessment_date)
        usable = [
            item
            for item in aligned
            if item.security is not None and len(item.bars) >= self.config.minimum_observations
        ]
        horizons = [self._assess_horizon(primary, usable, days, quality.status) for days in _HORIZONS]
        headline = next(item for item in horizons if item.horizon == "20d")
        digest = self._input_digest(aligned)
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
            data_quality=quality,
            lineage=self._lineage(aligned, digest, primary.security.security_id),
        )

    def _unknown(
        self,
        series: list[ResolvedIndexSeries],
        now: datetime,
        reason: str,
    ) -> DomesticMarketAssessment:
        digest = self._input_digest(series)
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
            lineage=self._lineage(series, digest, None),
        )

    def _quality(self, series: list[ResolvedIndexSeries], assessment_date: date) -> DataQuality:
        coverage = self._coverage(series, assessment_date)
        resolved = sum(item.security_id is not None for item in coverage)
        usable = sum(item.usable for item in coverage)
        reasons = ["SECURITY_BREADTH_NOT_AVAILABLE"]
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
        coverage_ratio = usable / len(coverage) if coverage else 0
        confidence = 55 + 35 * coverage_ratio
        if stale_or_missing:
            confidence -= min(20, len(stale_or_missing) * 4)
        return DataQuality(
            status=AssessmentStatus.DEGRADED,
            confidence_score=round(_clip(confidence), 1),
            expected_index_count=len(coverage),
            resolved_index_count=resolved,
            usable_index_count=usable,
            breadth_scope="CORE_INDEX_PROXY",
            minimum_observations=self.config.minimum_observations,
            index_coverage=coverage,
            stale_or_missing_indices=stale_or_missing,
            insufficient_history_indices=insufficient_history,
            reason_codes=list(dict.fromkeys(reasons)),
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
        breadth_score = (1 - positive_ratio) * 60 + (1 - above_ma_ratio) * 40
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
            "BREADTH": (breadth_score, {
                "scope": "CORE_INDEX_PROXY",
                "index_count": len(index_returns),
                "positive_return_ratio": _round(positive_ratio),
                "above_moving_average_ratio": _round(above_ma_ratio),
            }),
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
            component_status = AssessmentStatus.DEGRADED if code == "BREADTH" else AssessmentStatus.VALID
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
    def _component_summary(code: str, metrics: dict[str, object]) -> str:
        if code == "TREND_DRAWDOWN":
            return "主基准期限收益、均线距离与窗口回撤的联合规则。"
        if code == "BREADTH":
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
            observed = component.metrics.get("positive_return_ratio")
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
        )

    @staticmethod
    def _input_digest(series: Iterable[ResolvedIndexSeries]) -> str:
        canonical = []
        for item in sorted(series, key=lambda value: (value.spec.exchange, value.spec.symbol)):
            canonical.append(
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
        payload = json.dumps(canonical, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
