from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

import httpx

from aegis.models import (
    DailyBar,
    IndexSecurity,
    IndustryCategory,
    IndustryDailyRow,
    IndustryMarketSeries,
    IndustrySeries,
    MarginMarketSeries,
    MarginSummaryRow,
    MarketBreadthSeries,
)


class PhoenixAUpstreamError(RuntimeError):
    """PhoenixA could not provide a valid read response."""


class PhoenixAReadClient:
    """Narrow PhoenixA query client.

    This class intentionally exposes no generic request method and no write
    method. Development may point it at production without giving Aegis an
    application write path.
    """

    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 20,
        verify_ssl: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._verify_ssl = verify_ssl
        self._transport = transport

    @property
    def source_label(self) -> str:
        return "phoenixa-read-api"

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def input_identity(self) -> str:
        return f"{self._base_url}/api/v2"

    async def _get_envelope(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                verify=self._verify_ssl,
                transport=self._transport,
                follow_redirects=True,
            ) as client:
                response = await client.get(path, params=params)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise PhoenixAUpstreamError(f"PhoenixA GET {path} failed: {exc}") from exc
        if not isinstance(payload, dict):
            raise PhoenixAUpstreamError(f"PhoenixA GET {path} returned an invalid envelope")
        return payload

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        payload = await self._get_envelope(path, params)
        if "data" not in payload:
            raise PhoenixAUpstreamError(f"PhoenixA GET {path} returned an invalid data envelope")
        return payload["data"]

    async def list_zh_a_indices(self) -> list[IndexSecurity]:
        data = await self._get(
            "/api/v2/securities",
            {
                "asset_type": "index",
                "market": "zh_a",
                "limit": 1000,
                "offset": 0,
            },
        )
        if isinstance(data, dict):
            data = data.get("items", [])
        if not isinstance(data, list):
            raise PhoenixAUpstreamError("PhoenixA securities data is not a list")
        return [IndexSecurity.model_validate(item) for item in data]

    async def query_index_daily_bars(
        self,
        security_id: int,
        start_date: date,
        end_date: date,
    ) -> list[DailyBar]:
        data = await self._get(
            "/api/v2/bars/index/zh_a",
            {
                "security_id": security_id,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "period": "daily",
                "adjust": "nf",
                "limit": 5000,
            },
        )
        if not isinstance(data, list):
            raise PhoenixAUpstreamError("PhoenixA bars data is not a list")
        bars = [DailyBar.model_validate(item) for item in data]
        return sorted(bars, key=lambda item: item.trade_date)

    async def query_zh_a_market_breadth(
        self,
        *,
        as_of_date: date,
        lookback_days: int = 120,
    ) -> MarketBreadthSeries:
        data = await self._get(
            "/api/v2/market-risk-inputs/zh-a/daily",
            {
                "as_of_date": as_of_date.isoformat(),
                "lookback_days": lookback_days,
            },
        )
        if not isinstance(data, dict):
            raise PhoenixAUpstreamError("PhoenixA market breadth data is not an object")
        result = MarketBreadthSeries.model_validate(data)
        if result.market != "zh_a" or result.asset_type != "stock":
            raise PhoenixAUpstreamError("PhoenixA market breadth scope is invalid")
        if set(result.exchanges) != {"SH", "SZ"}:
            raise PhoenixAUpstreamError("PhoenixA market breadth must cover SH and SZ only")
        return result

    async def list_sw_industries(
        self,
        *,
        level: int,
        parent_code: str | None = None,
    ) -> list[IndustryCategory]:
        params: dict[str, Any] = {
            "level": level,
            "page": 1,
            "page_size": 1000,
        }
        if parent_code:
            params["parent_code"] = parent_code
        payload = await self._get_envelope(
            "/api/v2/taxonomy/amazing_data/swhy/zh_a/categories",
            params,
        )
        data = payload.get("list")
        if not isinstance(data, list):
            raise PhoenixAUpstreamError("PhoenixA industry categories data is not a list")
        categories = [IndustryCategory.model_validate(item) for item in data]
        if not categories:
            scope = f"level {level}"
            if parent_code:
                scope += f" below {parent_code}"
            raise PhoenixAUpstreamError(f"PhoenixA returned no SW industries for {scope}")
        return categories

    async def list_sw_level_one_industries(self) -> list[IndustryCategory]:
        return await self.list_sw_industries(level=1)

    async def query_sw_industry_daily(
        self,
        category: IndustryCategory,
        *,
        start_date: date,
        end_date: date,
    ) -> IndustrySeries:
        data = await self._get(
            "/api/v2/taxonomy/amazing_data/swhy/zh_a/industry-daily",
            {
                "category_id": category.id,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "limit": 5000,
            },
        )
        if not isinstance(data, list):
            raise PhoenixAUpstreamError("PhoenixA industry daily data is not a list")
        rows = sorted(
            (IndustryDailyRow.model_validate(item) for item in data),
            key=lambda item: item.trade_date,
        )
        return IndustrySeries(category=category, rows=rows)

    async def query_sw_industry_market(
        self,
        *,
        level: int,
        parent_code: str | None = None,
        start_date: date,
        end_date: date,
        concurrency: int = 4,
    ) -> IndustryMarketSeries:
        categories = await self.list_sw_industries(
            level=level,
            parent_code=parent_code,
        )
        semaphore = asyncio.Semaphore(max(1, min(concurrency, 8)))

        async def fetch(category: IndustryCategory) -> IndustrySeries:
            async with semaphore:
                return await self.query_sw_industry_daily(
                    category,
                    start_date=start_date,
                    end_date=end_date,
                )

        results = await asyncio.gather(
            *(fetch(item) for item in categories),
            return_exceptions=True,
        )
        rows_by_industry = [
            item for item in results if isinstance(item, IndustrySeries) and item.rows
        ]
        if not rows_by_industry:
            raise PhoenixAUpstreamError("PhoenixA returned no usable SW industry history")
        return IndustryMarketSeries(rows_by_industry=rows_by_industry)

    async def query_sw_level_one_market(
        self,
        *,
        start_date: date,
        end_date: date,
        concurrency: int = 4,
    ) -> IndustryMarketSeries:
        return await self.query_sw_industry_market(
            level=1,
            start_date=start_date,
            end_date=end_date,
            concurrency=concurrency,
        )

    async def query_zh_a_margin_summary(
        self,
        *,
        start_date: date,
        end_date: date,
    ) -> MarginMarketSeries:
        data = await self._get(
            "/api/v2/capital-flows/margin-summary",
            {
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "limit": 5000,
            },
        )
        if not isinstance(data, list):
            raise PhoenixAUpstreamError("PhoenixA margin summary data is not a list")
        rows = sorted(
            (MarginSummaryRow.model_validate(item) for item in data),
            key=lambda item: item.trade_date,
        )
        return MarginMarketSeries(rows=rows)
