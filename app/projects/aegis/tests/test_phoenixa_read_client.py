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
        else:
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

    assert securities[0].symbol == "000300"
    assert bars[0].close == 101
    assert observed == [
        ("GET", "/api/v2/securities"),
        ("GET", "/api/v2/bars/index/zh_a"),
    ]
    for method in ("post", "put", "patch", "delete"):
        assert not hasattr(client, method)


def test_input_config_fails_closed_when_read_only_is_false() -> None:
    with pytest.raises(ValidationError, match="must be read_only"):
        PhoenixAReadConfig(base_url="http://prod.invalid", read_only=False)
