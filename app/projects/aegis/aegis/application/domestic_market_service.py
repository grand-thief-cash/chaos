from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from time import monotonic
from zoneinfo import ZoneInfo

from aegis.clients import PhoenixAReadClient, PhoenixAUpstreamError
from aegis.config import DomesticMarketConfig, IndexConfig
from aegis.domain.domestic_market import DomesticMarketRuleEngine, ResolvedIndexSeries
from aegis.models import DomesticMarketAssessment, MarketBreadthSeries, SnapshotType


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

    async def _load_assessment(
        self,
        as_of_date: date | None,
    ) -> DomesticMarketAssessment:
        requested_end = as_of_date or datetime.now(ZoneInfo("Asia/Shanghai")).date()
        start = requested_end - timedelta(days=self.config.history_calendar_days)
        securities = await self.client.list_zh_a_indices()
        by_identity = {(item.exchange.upper(), item.symbol): item for item in securities}

        async def fetch(spec: IndexConfig) -> ResolvedIndexSeries:
            security = by_identity.get((spec.exchange, spec.symbol))
            if security is None:
                return ResolvedIndexSeries(spec, None, ())
            try:
                bars = await self.client.query_index_daily_bars(
                    security.security_id,
                    start_date=start,
                    end_date=requested_end,
                )
            except PhoenixAUpstreamError:
                bars = []
            return ResolvedIndexSeries(spec, security, tuple(bars))

        async def fetch_breadth() -> MarketBreadthSeries | None:
            try:
                return await self.client.query_zh_a_market_breadth(
                    as_of_date=requested_end,
                    lookback_days=120,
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
        if not any(item.bars for item in resolved):
            raise PhoenixAUpstreamError(
                "PhoenixA returned no bars for any configured core index"
            )
        return self.engine.assess(list(resolved), breadth=breadth)
