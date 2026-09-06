from __future__ import annotations

import asyncio
import math
import statistics
from datetime import date, datetime, timedelta
from time import monotonic
from zoneinfo import ZoneInfo

from aegis.clients import PhoenixAReadClient, PhoenixAUpstreamError
from aegis.config import DomesticMarketConfig, IndexConfig
from aegis.domain.domestic_market import DomesticMarketRuleEngine, ResolvedIndexSeries
from aegis.models import (
    DomesticMarketAssessment,
    DomesticMarketRiskTimeline,
    EarlyWarningValidation,
    EarlyWarningValidationMetric,
    IndustryCategory,
    IndustryMarketSeries,
    IndustryRiskAssessment,
    IndustryRiskSignal,
    MarginMarketSeries,
    MarketBreadthSeries,
    RiskTimelineHorizon,
    RiskTimelineIndex,
    RiskTimelinePoint,
    SnapshotType,
)


class DomesticMarketRiskService:
    def __init__(
        self,
        client: PhoenixAReadClient,
        config: DomesticMarketConfig,
    ) -> None:
        self.client = client
        self.config = config
        self.engine = DomesticMarketRuleEngine(config, client.input_identity)
        self._cache: dict[tuple[SnapshotType, date | None], tuple[float, DomesticMarketAssessment]] = {}
        self._timeline_cache: dict[
            tuple[SnapshotType, date | None, int],
            tuple[float, DomesticMarketRiskTimeline],
        ] = {}
        self._industry_cache: dict[
            tuple[int, str | None, date | None],
            tuple[float, IndustryRiskAssessment],
        ] = {}
        self._category_cache: dict[
            tuple[int, str | None],
            tuple[float, list[IndustryCategory]],
        ] = {}
        self._cache_lock = asyncio.Lock()

    def _result_cache_ttl(self, as_of_date: date | None) -> int:
        return (
            self.config.dated_cache_ttl_seconds
            if as_of_date is not None
            else self.config.cache_ttl_seconds
        )

    async def industry_assessment(
        self,
        *,
        level: int = 1,
        parent_code: str | None = None,
        as_of_date: date | None = None,
    ) -> IndustryRiskAssessment:
        if level < 1 or level > 3:
            raise ValueError("industry level must be between 1 and 3")
        normalized_parent = parent_code.strip() if parent_code else None
        if level == 1 and normalized_parent is not None:
            raise ValueError("level-one industry assessment does not accept parent_code")
        if level > 1 and normalized_parent is None:
            raise ValueError("parent_code is required for level-two and level-three assessment")

        if level == 1:
            market = await self.latest_assessment(
                snapshot_type=SnapshotType.POST_CLOSE,
                as_of_date=as_of_date,
            )
            warning = market.early_warning
            if warning is None or warning.industry_as_of_date is None:
                raise PhoenixAUpstreamError("level-one industry risk inputs are unavailable")
            return self._industry_response(
                level=1,
                parent_code=None,
                as_of_date=warning.industry_as_of_date,
                signals=warning.industry_signals,
            )

        key = (level, normalized_parent, as_of_date)
        cached = self._industry_cache.get(key)
        now = monotonic()
        if cached is not None and cached[0] > now:
            return cached[1]
        async with self._cache_lock:
            cached = self._industry_cache.get(key)
            now = monotonic()
            if cached is not None and cached[0] > now:
                return cached[1]
            requested_end = as_of_date or datetime.now(ZoneInfo("Asia/Shanghai")).date()
            start = requested_end - timedelta(
                days=self.config.structural_history_calendar_days
            )
            industries = await self.client.query_sw_industry_market(
                level=level,
                parent_code=normalized_parent,
                start_date=start,
                end_date=requested_end,
                concurrency=self.config.industry_fetch_concurrency,
            )
            calculation = self.engine.calculate_industry_risk(
                industries,
                requested_end,
            )
            if calculation is None:
                raise PhoenixAUpstreamError(
                    "industry hierarchy scope has insufficient aligned history"
                )
            result = self._industry_response(
                level=level,
                parent_code=normalized_parent,
                as_of_date=calculation.as_of_date,
                signals=list(calculation.signals),
            )
            ttl = self._result_cache_ttl(as_of_date)
            if ttl > 0:
                self._industry_cache[key] = (
                    now + ttl,
                    result,
                )
                self._industry_cache[(level, normalized_parent, calculation.as_of_date)] = (
                    now + self.config.dated_cache_ttl_seconds,
                    result,
                )
            return result

    async def list_industry_categories(
        self,
        *,
        level: int,
        parent_code: str | None = None,
    ) -> list[IndustryCategory]:
        if level < 1 or level > 3:
            raise ValueError("industry level must be between 1 and 3")
        normalized_parent = parent_code.strip() if parent_code else None
        if level == 1 and normalized_parent is not None:
            raise ValueError("level-one categories do not accept parent_code")
        if level > 1 and normalized_parent is None:
            raise ValueError("parent_code is required for level-two and level-three categories")
        key = (level, normalized_parent)
        cached = self._category_cache.get(key)
        now = monotonic()
        if cached is not None and cached[0] > now:
            return cached[1]
        categories = await self.client.list_sw_industries(
            level=level,
            parent_code=normalized_parent,
        )
        self._category_cache[key] = (
            now + self.config.dated_cache_ttl_seconds,
            categories,
        )
        return categories

    async def search_industry_categories(
        self,
        *,
        query: str,
        limit: int = 20,
    ) -> list[IndustryCategory]:
        needle = query.strip().lower()
        if len(needle) < 2:
            raise ValueError("industry query must contain at least two characters")
        aliases = {"pcb": "印制电路板"}
        translated = aliases.get(needle)
        batches = await asyncio.gather(
            *(self.client.list_sw_industries(level=level) for level in (1, 2, 3))
        )
        categories = [item for batch in batches for item in batch]
        names = {item.code: item.name for item in categories}
        matched = [
            item.model_copy(
                update={"parent_name": names.get(item.parent_code or "")}
            )
            for item in categories
            if needle in f"{item.name} {item.code} {item.index_code or ''}".lower()
            or (translated is not None and translated in item.name)
        ]
        matched.sort(
            key=lambda item: (
                0 if item.name.lower() == needle or item.name == translated else 1,
                item.level,
                item.name,
            )
        )
        return matched[:limit]

    @staticmethod
    def _industry_response(
        *,
        level: int,
        parent_code: str | None,
        as_of_date: date,
        signals: list[IndustryRiskSignal],
    ) -> IndustryRiskAssessment:
        high = [item for item in signals if item.risk_score >= 60]
        watch = [item for item in signals if 40 <= item.risk_score < 60]
        scope = (
            "全部申万一级行业"
            if level == 1
            else f"父级 {parent_code} 下的申万{level}级同层行业"
        )
        if high:
            focus = "、".join(item.name for item in high[:3])
            alert = (
                f"将{focus}纳入行业专项复核，检查估值位置、成交拥挤和组合暴露；"
                f"该判断只在{scope}内相对比较，不升级为大盘警报。"
            )
        elif watch:
            focus = "、".join(item.name for item in watch[:3])
            alert = f"{focus}处于关注区间，维持{scope}内的日常观察。"
        else:
            alert = f"{scope}当前没有行业达到关注门槛。"
        return IndustryRiskAssessment(
            level=level,
            parent_code=parent_code,
            comparison_scope=scope,
            as_of_date=as_of_date,
            universe_size=len(signals),
            high_signal_count=len(high),
            watch_signal_count=len(watch),
            signals=signals,
            business_alert=alert,
        )

    async def latest_assessment(
        self,
        *,
        snapshot_type: SnapshotType,
        as_of_date: date | None = None,
    ) -> DomesticMarketAssessment:
        if snapshot_type != SnapshotType.POST_CLOSE:
            raise ValueError("Slice 1 only supports POST_CLOSE")
        key = (snapshot_type, as_of_date)
        cached = self._cache.get(key)
        now = monotonic()
        if cached is not None and cached[0] > now:
            return cached[1]
        async with self._cache_lock:
            cached = self._cache.get(key)
            now = monotonic()
            if cached is not None and cached[0] > now:
                return cached[1]
            assessment = await self._load_assessment(as_of_date)
            ttl = self._result_cache_ttl(as_of_date)
            if ttl > 0:
                self._cache[key] = (now + ttl, assessment)
                if assessment.as_of_date is not None:
                    self._cache[(snapshot_type, assessment.as_of_date)] = (
                        now + self.config.dated_cache_ttl_seconds,
                        assessment,
                    )
            return assessment

    async def assessment_timeline(
        self,
        *,
        snapshot_type: SnapshotType,
        end_date: date | None = None,
        lookback_days: int = 250,
    ) -> DomesticMarketRiskTimeline:
        if snapshot_type != SnapshotType.POST_CLOSE:
            raise ValueError("Risk timeline only supports POST_CLOSE")
        if lookback_days < 20 or lookback_days > 380:
            raise ValueError("lookback_days must be between 20 and 380")
        key = (snapshot_type, end_date, lookback_days)
        cached = self._timeline_cache.get(key)
        now = monotonic()
        if cached is not None and cached[0] > now:
            return cached[1]
        async with self._cache_lock:
            cached = self._timeline_cache.get(key)
            now = monotonic()
            if cached is not None and cached[0] > now:
                return cached[1]
            timeline = await self._load_timeline(end_date, lookback_days)
            ttl = self._result_cache_ttl(end_date)
            if ttl > 0:
                self._timeline_cache[key] = (
                    now + ttl,
                    timeline,
                )
            return timeline

    async def _load_assessment(
        self,
        as_of_date: date | None,
    ) -> DomesticMarketAssessment:
        requested_end = as_of_date or datetime.now(ZoneInfo("Asia/Shanghai")).date()
        start = requested_end - timedelta(days=self.config.history_calendar_days)
        structural_start = requested_end - timedelta(
            days=self.config.structural_history_calendar_days
        )
        resolved, breadth, industries, margin = await self._fetch_inputs(
            start_date=start,
            structural_start_date=structural_start,
            end_date=requested_end,
            breadth_lookback_days=120,
        )
        if not any(item.bars for item in resolved):
            raise PhoenixAUpstreamError(
                "PhoenixA returned no bars for any configured core index"
            )
        return self.engine.assess(
            resolved,
            breadth=breadth,
            industries=industries,
            margin=margin,
        )

    async def _fetch_inputs(
        self,
        *,
        start_date: date,
        structural_start_date: date,
        end_date: date,
        breadth_lookback_days: int,
    ) -> tuple[
        list[ResolvedIndexSeries],
        MarketBreadthSeries | None,
        IndustryMarketSeries | None,
        MarginMarketSeries | None,
    ]:
        securities = await self.client.list_zh_a_indices()
        by_identity = {(item.exchange.upper(), item.symbol): item for item in securities}

        async def fetch(spec: IndexConfig) -> ResolvedIndexSeries:
            security = by_identity.get((spec.exchange, spec.symbol))
            if security is None:
                return ResolvedIndexSeries(spec, None, ())
            try:
                bars = await self.client.query_index_daily_bars(
                    security.security_id,
                    start_date=start_date,
                    end_date=end_date,
                )
            except PhoenixAUpstreamError:
                bars = []
            return ResolvedIndexSeries(spec, security, tuple(bars))

        async def fetch_breadth() -> MarketBreadthSeries | None:
            try:
                return await self.client.query_zh_a_market_breadth(
                    as_of_date=end_date,
                    lookback_days=breadth_lookback_days,
                )
            except PhoenixAUpstreamError:
                # The PhoenixA Slice 2 endpoint is rolled out independently.
                # Until it is available and valid, the rule engine retains the
                # explicit core-index proxy and DEGRADED quality contract.
                return None

        async def fetch_industries() -> IndustryMarketSeries | None:
            try:
                return await self.client.query_sw_level_one_market(
                    start_date=structural_start_date,
                    end_date=end_date,
                    concurrency=self.config.industry_fetch_concurrency,
                )
            except PhoenixAUpstreamError:
                return None

        async def fetch_margin() -> MarginMarketSeries | None:
            try:
                return await self.client.query_zh_a_margin_summary(
                    start_date=structural_start_date,
                    end_date=end_date,
                )
            except PhoenixAUpstreamError:
                return None

        *resolved, breadth, industries, margin = await asyncio.gather(
            *(fetch(spec) for spec in self.config.indices),
            fetch_breadth(),
            fetch_industries(),
            fetch_margin(),
        )
        return list(resolved), breadth, industries, margin

    async def _load_timeline(
        self,
        end_date: date | None,
        lookback_days: int,
    ) -> DomesticMarketRiskTimeline:
        requested_end = end_date or datetime.now(ZoneInfo("Asia/Shanghai")).date()
        # The extra history is rule warm-up, not an additional output range.
        requested_start = requested_end - timedelta(
            days=self.config.history_calendar_days + lookback_days * 2
        )
        structural_start = requested_end - timedelta(
            days=self.config.structural_history_calendar_days
        )
        resolved, breadth, industries, margin = await self._fetch_inputs(
            start_date=requested_start,
            structural_start_date=structural_start,
            end_date=requested_end,
            # Production stock-level correlation makes very long cold queries
            # disproportionately expensive. One 120-day input window provides
            # a 60-day warm-up plus the default 60-day business chart; older
            # chart points remain explicitly marked as the index proxy.
            breadth_lookback_days=120,
        )
        primary = next(
            (
                item
                for item in resolved
                if (item.spec.exchange, item.spec.symbol)
                == (self.config.primary_exchange, self.config.primary_symbol)
            ),
            None,
        )
        if primary is None or primary.security is None or not primary.bars:
            raise PhoenixAUpstreamError(
                "PhoenixA returned no primary-index bars for the risk timeline"
            )
        effective_end = self.engine.select_assessment_date(resolved, breadth)
        candidate_bars = [
            bar
            for bar in primary.bars
            if effective_end is not None and bar.trade_date <= effective_end
        ][-lookback_days:]
        if not candidate_bars:
            raise PhoenixAUpstreamError("PhoenixA returned an empty risk timeline")

        base_close = candidate_bars[0].close
        running_peak = base_close
        computed_at = datetime.now(ZoneInfo("UTC"))
        timeline_indices = [
            RiskTimelineIndex(
                key=f"{item.spec.exchange}.{item.spec.symbol}",
                security_id=(item.security.security_id if item.security else None),
                exchange=item.spec.exchange,
                symbol=item.spec.symbol,
                name=item.spec.name,
            )
            for item in resolved
            if item.security is not None and item.bars
        ]
        index_closes_by_date = {
            f"{item.spec.exchange}.{item.spec.symbol}": {
                bar.trade_date: bar.close for bar in item.bars
            }
            for item in resolved
            if item.security is not None and item.bars
        }
        points: list[RiskTimelinePoint] = []
        for benchmark_bar in candidate_bars:
            current_date = benchmark_bar.trade_date
            sliced = [
                ResolvedIndexSeries(
                    item.spec,
                    item.security,
                    tuple(bar for bar in item.bars if bar.trade_date <= current_date),
                )
                for item in resolved
            ]
            assessment = self.engine.assess(
                sliced,
                breadth=breadth,
                industries=industries,
                margin=margin,
                computed_at=computed_at,
                full_lineage=False,
            )
            if assessment.as_of_date != current_date or not assessment.horizons:
                continue
            running_peak = max(running_peak, benchmark_bar.close)
            points.append(
                RiskTimelinePoint(
                    trade_date=current_date,
                    status=assessment.status,
                    breadth_scope=assessment.data_quality.breadth_scope,
                    confidence_score=assessment.data_quality.confidence_score,
                    quality_reason_codes=assessment.data_quality.reason_codes,
                    benchmark_close=benchmark_bar.close,
                    benchmark_normalized=round(
                        benchmark_bar.close / base_close * 100,
                        4,
                    ),
                    benchmark_drawdown=round(
                        benchmark_bar.close / running_peak - 1,
                        6,
                    ),
                    index_closes={
                        item.key: index_closes_by_date[item.key].get(current_date)
                        for item in timeline_indices
                    },
                    early_warning_state=(
                        assessment.early_warning.state
                        if assessment.early_warning is not None
                        else None
                    ),
                    early_warning_level=(
                        assessment.early_warning.alert_level
                        if assessment.early_warning is not None
                        else None
                    ),
                    structural_fragility_score=(
                        assessment.early_warning.structural_fragility_score
                        if assessment.early_warning is not None
                        else None
                    ),
                    structural_velocity_score=(
                        assessment.early_warning.structural_velocity_score
                        if assessment.early_warning is not None
                        else None
                    ),
                    fracture_signal_score=(
                        assessment.early_warning.fracture_signal_score
                        if assessment.early_warning is not None
                        else None
                    ),
                    fracture_confirmation_score=(
                        assessment.early_warning.fracture_confirmation_score
                        if assessment.early_warning is not None
                        else None
                    ),
                    horizons=[
                        RiskTimelineHorizon(
                            horizon=horizon.horizon,
                            severity_score=horizon.severity_score,
                            risk_level=horizon.risk_level,
                            component_scores={
                                component.code: component.score
                                for component in horizon.components
                            },
                            component_contributions={
                                component.code: component.contribution
                                for component in horizon.components
                            },
                        )
                        for horizon in assessment.horizons
                    ],
                )
            )

        return DomesticMarketRiskTimeline(
            subject_id=self.config.subject_id,
            snapshot_type=SnapshotType.POST_CLOSE,
            start_date=points[0].trade_date if points else None,
            end_date=points[-1].trade_date if points else None,
            computed_at=computed_at,
            benchmark_security_id=primary.security.security_id,
            benchmark_exchange=primary.spec.exchange,
            benchmark_symbol=primary.spec.symbol,
            benchmark_name=primary.spec.name,
            indices=timeline_indices,
            ruleset_version=self.config.ruleset_version,
            points=points,
            early_warning_validation=self._validate_early_warning(points),
        )

    @classmethod
    def _validate_early_warning(
        cls,
        points: list[RiskTimelinePoint],
    ) -> EarlyWarningValidation:
        full_market_points = [
            point
            for point in points
            if point.breadth_scope == "FULL_SH_SZ_STOCK_UNIVERSE"
            and point.structural_fragility_score is not None
            and point.fracture_signal_score is not None
        ]
        proxy_observations = len(points) - len(full_market_points)
        metrics: list[EarlyWarningValidationMetric] = []
        leading_signal_specs = (
            (
                "STRUCTURAL_FRAGILITY",
                lambda point: point.structural_fragility_score,
                60.0,
            ),
            (
                "STRUCTURAL_VELOCITY",
                lambda point: point.structural_velocity_score,
                55.0,
            ),
            (
                "LEGACY_20D_SEVERITY",
                lambda point: next(
                    (
                        item.severity_score
                        for item in point.horizons
                        if item.horizon == "20d"
                    ),
                    None,
                ),
                45.0,
            ),
        )
        for signal_code, score_getter, high_threshold in leading_signal_specs:
            for forward_days, event_threshold in ((5, 0.03), (20, 0.05)):
                labeled: list[tuple[float, float, bool]] = []
                for index in range(len(full_market_points) - forward_days):
                    point = full_market_points[index]
                    score = score_getter(point)
                    if score is None:
                        continue
                    future = full_market_points[index + 1 : index + forward_days + 1]
                    if len(future) != forward_days:
                        continue
                    adverse_excursion = max(
                        0.0,
                        -min(
                            item.benchmark_close / point.benchmark_close - 1
                            for item in future
                        ),
                    )
                    labeled.append(
                        (
                            float(score),
                            adverse_excursion,
                            adverse_excursion >= event_threshold,
                        )
                    )
                high_signal = [item for item in labeled if item[0] >= high_threshold]
                event_rate = (
                    sum(item[2] for item in labeled) / len(labeled)
                    if labeled
                    else None
                )
                high_event_rate = (
                    sum(item[2] for item in high_signal) / len(high_signal)
                    if high_signal
                    else None
                )
                event_rate_lift = (
                    high_event_rate / event_rate
                    if high_event_rate is not None and event_rate is not None and event_rate > 0
                    else None
                )
                metrics.append(
                    EarlyWarningValidationMetric(
                        signal_code=signal_code,
                        validation_role="LEADING",
                        window_direction="FORWARD",
                        window_days=forward_days,
                        labeled_observations=len(labeled),
                        event_threshold=event_threshold,
                        correlation_with_adverse_excursion=cls._correlation(
                            [(item[0], item[1]) for item in labeled]
                        ),
                        unconditional_event_rate=(
                            round(event_rate, 4) if event_rate is not None else None
                        ),
                        high_signal_threshold=high_threshold,
                        high_signal_observations=len(high_signal),
                        high_signal_event_rate=(
                            round(high_event_rate, 4)
                            if high_event_rate is not None
                            else None
                        ),
                        event_rate_lift=(
                            round(event_rate_lift, 4)
                            if event_rate_lift is not None
                            else None
                        ),
                        mean_adverse_excursion_all=(
                            round(statistics.fmean(item[1] for item in labeled), 4)
                            if labeled
                            else None
                        ),
                        mean_adverse_excursion_high_signal=(
                            round(statistics.fmean(item[1] for item in high_signal), 4)
                            if high_signal
                            else None
                        ),
                    )
                )
        for trailing_days, event_threshold in ((1, 0.02), (5, 0.03)):
            labeled = []
            for index in range(trailing_days, len(full_market_points)):
                point = full_market_points[index]
                score = point.fracture_signal_score
                if score is None:
                    continue
                base_close = full_market_points[index - trailing_days].benchmark_close
                trailing = full_market_points[index - trailing_days + 1 : index + 1]
                if len(trailing) != trailing_days:
                    continue
                adverse_excursion = max(
                    0.0,
                    -min(item.benchmark_close / base_close - 1 for item in trailing),
                )
                labeled.append(
                    (
                        float(score),
                        adverse_excursion,
                        adverse_excursion >= event_threshold,
                    )
                )
            high_signal = [item for item in labeled if item[0] >= 55.0]
            event_rate = (
                sum(item[2] for item in labeled) / len(labeled)
                if labeled
                else None
            )
            high_event_rate = (
                sum(item[2] for item in high_signal) / len(high_signal)
                if high_signal
                else None
            )
            event_rate_lift = (
                high_event_rate / event_rate
                if high_event_rate is not None and event_rate is not None and event_rate > 0
                else None
            )
            metrics.append(
                EarlyWarningValidationMetric(
                    signal_code="FRACTURE_SIGNAL",
                    validation_role="CONFIRMING",
                    window_direction="TRAILING",
                    window_days=trailing_days,
                    labeled_observations=len(labeled),
                    event_threshold=event_threshold,
                    correlation_with_adverse_excursion=cls._correlation(
                        [(item[0], item[1]) for item in labeled]
                    ),
                    unconditional_event_rate=(
                        round(event_rate, 4) if event_rate is not None else None
                    ),
                    high_signal_threshold=55.0,
                    high_signal_observations=len(high_signal),
                    high_signal_event_rate=(
                        round(high_event_rate, 4)
                        if high_event_rate is not None
                        else None
                    ),
                    event_rate_lift=(
                        round(event_rate_lift, 4)
                        if event_rate_lift is not None
                        else None
                    ),
                    mean_adverse_excursion_all=(
                        round(statistics.fmean(item[1] for item in labeled), 4)
                        if labeled
                        else None
                    ),
                    mean_adverse_excursion_high_signal=(
                        round(statistics.fmean(item[1] for item in high_signal), 4)
                        if high_signal
                        else None
                    ),
                )
            )
        full_count = len(full_market_points)
        validation_status = (
            "RESEARCH_READY"
            if full_count >= 250
            else "PRELIMINARY"
            if full_count >= 120
            else "INSUFFICIENT_FULL_MARKET_HISTORY"
        )
        caveats = [
            "验证只使用全市场广度口径的连续历史点；指数代理点不参与结论。",
            "结构脆弱度与旧严重度使用前视不利波动筛选；破裂信号只验证同期/后验断裂检出，不代表预测能力。",
            "指标为固定规则诊断，不是交易策略回测。",
            "连续前视窗口存在重叠，相关性与事件率必须结合独立风险事件复核，不能把连续高分日当作独立命中。",
        ]
        if full_count < 120:
            caveats.append(
                f"当前仅 {full_count} 个全市场观测，少于 120 个最低研究样本，禁止宣称预测有效。"
            )
        return EarlyWarningValidation(
            status=validation_status,
            full_market_observations=full_count,
            proxy_observations=proxy_observations,
            metrics=metrics,
            caveats=caveats,
        )

    @staticmethod
    def _correlation(values: list[tuple[float, float]]) -> float | None:
        if len(values) < 10:
            return None
        left = [item[0] for item in values]
        right = [item[1] for item in values]
        left_mean = statistics.fmean(left)
        right_mean = statistics.fmean(right)
        numerator = sum(
            (x - left_mean) * (y - right_mean)
            for x, y in zip(left, right)
        )
        denominator = math.sqrt(
            sum((value - left_mean) ** 2 for value in left)
            * sum((value - right_mean) ** 2 for value in right)
        )
        return round(numerator / denominator, 4) if denominator else None
