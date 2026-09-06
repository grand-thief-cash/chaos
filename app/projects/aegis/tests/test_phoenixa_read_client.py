from __future__ import annotations

import json
from datetime import date

import httpx
import pytest
from pydantic import ValidationError

from aegis.clients import PhoenixAReadClient
from aegis.config import PhoenixAReadConfig


@pytest.mark.asyncio
async def test_client_uses_get_only_for_registry_and_bars() -> None:
    observed: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        observed.append((request.method, request.url.path))
        if request.url.path == "/api/v2/securities":
            data = [
                {
                    "security_id": 1,
                    "exchange": "SH",
                    "asset_type": "index",
                    "symbol": "000300",
                    "market": "zh_a",
                    "name": "沪深300",
                    "status": "active",
                }
            ]
        elif request.url.path == "/api/v2/bars/index/zh_a":
            data = [
                {
                    "security_id": 1,
                    "symbol": "000300",
                    "trade_date": "2026-09-02",
                    "open": 100,
                    "high": 102,
                    "low": 99,
                    "close": 101,
                    "volume": 10,
                    "amount": 1000,
                }
            ]
        else:
            data = {
                "market": "zh_a",
                "asset_type": "stock",
                "exchanges": ["SH", "SZ"],
                "requested_as_of_date": "2026-09-02",
                "as_of_date": "2026-09-02",
                "lookback_days": 120,
                "breadth_scope": "FULL_SH_SZ_STOCK_UNIVERSE",
                "methodology_version": "zh-a-market-breadth-v0.1.0",
                "source_table": "ods.bars_stock_zh_a_daily_nf",
                "correlation_method": "MEAN_STOCK_TO_EQUAL_WEIGHT_MARKET_CORRELATION_20D",
                "cached": True,
                "cache_ttl_seconds": 1800,
                "rows": [
                    {
                        "trade_date": "2026-09-02",
                        "eligible_security_count": 5200,
                        "observed_security_count": 5100,
                        "return_observation_count": 5090,
                        "ma20_observation_count": 5000,
                        "ma60_observation_count": 4900,
                        "high_low_20_observation_count": 5000,
                        "coverage_ratio": 0.9808,
                        "advance_count": 3000,
                        "decline_count": 2000,
                        "flat_count": 90,
                        "advance_ratio": 0.5894,
                        "above_ma20_count": 3200,
                        "above_ma20_ratio": 0.64,
                        "above_ma60_count": 3000,
                        "above_ma60_ratio": 0.6122,
                        "new_high_20_count": 180,
                        "new_high_20_ratio": 0.036,
                        "new_low_20_count": 70,
                        "new_low_20_ratio": 0.014,
                        "total_amount": 1_200_000_000_000,
                        "median_return": 0.004,
                        "return_dispersion": 0.018,
                        "mean_market_correlation_20d": 0.48,
                        "correlation_observation_count": 4800,
                        "quality_status": "VALID",
                        "quality_warnings": [],
                    }
                ],
            }
        return httpx.Response(200, content=json.dumps({"data": data}).encode())

    client = PhoenixAReadClient(
        "https://phoenixa.invalid",
        transport=httpx.MockTransport(handler),
    )
    securities = await client.list_zh_a_indices()
    bars = await client.query_index_daily_bars(
        1,
        start_date=date(2026, 9, 1),
        end_date=date(2026, 9, 2),
    )
    breadth = await client.query_zh_a_market_breadth(
        as_of_date=date(2026, 9, 2),
    )

    assert securities[0].symbol == "000300"
    assert bars[0].close == 101
    assert breadth.rows[0].observed_security_count == 5100
    assert breadth.cached is True
    assert breadth.cache_ttl_seconds == 1800
    assert observed == [
        ("GET", "/api/v2/securities"),
        ("GET", "/api/v2/bars/index/zh_a"),
        ("GET", "/api/v2/market-risk-inputs/zh-a/daily"),
    ]
    for method in ("post", "put", "patch", "delete"):
        assert not hasattr(client, method)


def test_input_config_fails_closed_when_read_only_is_false() -> None:
    with pytest.raises(ValidationError, match="must be read_only"):
        PhoenixAReadConfig(base_url="http://prod.invalid", read_only=False)
