from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from time import monotonic
from zoneinfo import ZoneInfo

from aegis.clients import PhoenixAReadClient, PhoenixAUpstreamError
from aegis.config import DomesticMarketConfig, IndexConfig
from aegis.domain.domestic_market import DomesticMarketRuleEngine, ResolvedIndexSeries
from aegis.models import (
    DomesticMarketAssessment,
    DomesticMarketRiskTimeline,
    MarketBreadthSeries,
    RiskTimelineHorizon,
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
        self._cache_lock = asyncio.Lock()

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
            if self.config.cache_ttl_seconds > 0:
                self._cache[key] = (now + self.config.cache_ttl_seconds, assessment)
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
            if self.config.cache_ttl_seconds > 0:
                self._timeline_cache[key] = (
                    now + self.config.cache_ttl_seconds,
                    timeline,
                )
            return timeline

    async def _load_assessment(
        self,
        as_of_date: date | None,
    ) -> DomesticMarketAssessment:
        requested_end = as_of_date or datetime.now(ZoneInfo("Asia/Shanghai")).date()
        start = requested_end - timedelta(days=self.config.history_calendar_days)
        resolved, breadth = await self._fetch_inputs(
            start_date=start,
            end_date=requested_end,
            breadth_lookback_days=120,
        )
        if not any(item.bars for item in resolved):
            raise PhoenixAUpstreamError(
                "PhoenixA returned no bars for any configured core index"
            )
        return self.engine.assess(resolved, breadth=breadth)

    async def _fetch_inputs(
        self,
        *,
        start_date: date,
        end_date: date,
        breadth_lookback_days: int,
    ) -> tuple[list[ResolvedIndexSeries], MarketBreadthSeries | None]:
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

        *resolved, breadth = await asyncio.gather(
            *(fetch(spec) for spec in self.config.indices),
            fetch_breadth(),
        )
        return list(resolved), breadth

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
        resolved, breadth = await self._fetch_inputs(
            start_date=requested_start,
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
                computed_at=computed_at,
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
            ruleset_version=self.config.ruleset_version,
            points=points,
        )
