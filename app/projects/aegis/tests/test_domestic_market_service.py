from __future__ import annotations

from datetime import date, timedelta

import pytest

from aegis.application import DomesticMarketRiskService
from aegis.clients import PhoenixAUpstreamError
from aegis.config import DomesticMarketConfig, IndexConfig
from aegis.models import DailyBar, IndexSecurity, IndustryCategory, SnapshotType


class FakeReadClient:
    input_identity = "https://read-only.invalid/api/v2"

    def __init__(self) -> None:
        self.registry_calls = 0
        self.bar_calls = 0
        self.breadth_calls = 0
        self.industry_calls = 0
        self.margin_calls = 0
        self.category_calls = 0
        self.breadth_lookbacks: list[int] = []

    async def list_zh_a_indices(self) -> list[IndexSecurity]:
        self.registry_calls += 1
        return [
            IndexSecurity(
                security_id=1,
                exchange="SH",
                asset_type="index",
                symbol="000300",
                market="zh_a",
                name="沪深300",
                status="active",
            ),
            IndexSecurity(
                security_id=2,
                exchange="SH",
                asset_type="index",
                symbol="000016",
                market="zh_a",
                name="上证50",
                status="active",
            ),
        ]

    async def query_index_daily_bars(self, *args: object, **__: object) -> list[DailyBar]:
        self.bar_calls += 1
        security_id = int(args[0])
        symbol = "000016" if security_id == 2 else "000300"
        offset_base = 2000 if security_id == 2 else 100
        start = date(2026, 1, 1)
        return [
            DailyBar(
                security_id=security_id,
                symbol=symbol,
                trade_date=start + timedelta(days=offset),
                open=offset_base + offset,
                high=offset_base + 1 + offset,
                low=offset_base - 1 + offset,
                close=offset_base + offset,
                volume=1000,
                amount=100_000,
            )
            for offset in range(100)
        ]

    async def query_zh_a_market_breadth(self, **kwargs: object) -> None:
        self.breadth_calls += 1
        self.breadth_lookbacks.append(int(kwargs["lookback_days"]))
        raise PhoenixAUpstreamError("Slice 2 endpoint not deployed")

    async def query_sw_level_one_market(self, **_: object) -> None:
        self.industry_calls += 1
        raise PhoenixAUpstreamError("Industry input unavailable")

    async def query_zh_a_margin_summary(self, **_: object) -> None:
        self.margin_calls += 1
        raise PhoenixAUpstreamError("Margin input unavailable")

    async def list_sw_industries(
        self,
        *,
        level: int,
        parent_code: str | None = None,
    ) -> list[IndustryCategory]:
        self.category_calls += 1
        return [
            IndustryCategory(
                id=367,
                code="270202",
                index_code="850822.SI",
                name="印制电路板",
                level=level,
                parent_code=parent_code,
            )
        ]


@pytest.mark.asyncio
async def test_repeated_latest_request_uses_bounded_cache() -> None:
    client = FakeReadClient()
    config = DomesticMarketConfig(
        primary_exchange="SH",
        primary_symbol="000300",
        minimum_observations=80,
        cache_ttl_seconds=300,
        indices=[IndexConfig(exchange="SH", symbol="000300", name="沪深300")],
    )
    service = DomesticMarketRiskService(client, config)  # type: ignore[arg-type]

    first = await service.latest_assessment(
        snapshot_type=SnapshotType.POST_CLOSE,
        as_of_date=date(2026, 9, 2),
    )
    second = await service.latest_assessment(
        snapshot_type=SnapshotType.POST_CLOSE,
        as_of_date=date(2026, 9, 2),
    )

    assert first is second
    assert client.registry_calls == 1
    assert client.bar_calls == 1
    assert client.breadth_calls == 1
    assert client.industry_calls == 1
    assert client.margin_calls == 1
    assert client.breadth_lookbacks == [120]


@pytest.mark.asyncio
async def test_timeline_reuses_one_input_load_and_normalizes_benchmark() -> None:
    client = FakeReadClient()
    config = DomesticMarketConfig(
        primary_exchange="SH",
        primary_symbol="000300",
        minimum_observations=80,
        cache_ttl_seconds=300,
        indices=[IndexConfig(exchange="SH", symbol="000300", name="沪深300")],
    )
    service = DomesticMarketRiskService(client, config)  # type: ignore[arg-type]

    first = await service.assessment_timeline(
        snapshot_type=SnapshotType.POST_CLOSE,
        end_date=date(2026, 9, 2),
        lookback_days=20,
    )
    second = await service.assessment_timeline(
        snapshot_type=SnapshotType.POST_CLOSE,
        end_date=date(2026, 9, 2),
        lookback_days=20,
    )

    assert first is second
    assert len(first.points) == 20
    assert first.points[0].benchmark_normalized == 100
    assert first.indices[0].key == "SH.000300"
    assert first.indices[0].name == "沪深300"
    assert first.points[0].index_closes["SH.000300"] == first.points[0].benchmark_close
    assert all(point.benchmark_drawdown <= 0 for point in first.points)
    assert all(point.structural_fragility_score is not None for point in first.points)
    assert all(point.structural_velocity_score is not None for point in first.points)
    assert all(point.fracture_signal_score is not None for point in first.points)
    assert all(point.fracture_confirmation_score is not None for point in first.points)
    assert {item.horizon for item in first.points[-1].horizons} == {
        "1d",
        "5d",
        "20d",
        "60d",
    }
    assert client.registry_calls == 1
    assert client.bar_calls == 1
    assert client.breadth_calls == 1
    assert client.industry_calls == 1
    assert client.margin_calls == 1
    assert client.breadth_lookbacks == [120]
    assert first.early_warning_validation is not None
    assert first.early_warning_validation.status == "INSUFFICIENT_FULL_MARKET_HISTORY"
    assert first.early_warning_validation.full_market_observations == 0
    assert first.early_warning_validation.methodology_version == "domestic-structural-warning-v0.5.0"
    leading = [
        item
        for item in first.early_warning_validation.metrics
        if item.validation_role == "LEADING"
    ]
    confirming = [
        item
        for item in first.early_warning_validation.metrics
        if item.validation_role == "CONFIRMING"
    ]
    assert {(item.signal_code, item.window_direction, item.window_days) for item in leading} == {
        ("STRUCTURAL_FRAGILITY", "FORWARD", 5),
        ("STRUCTURAL_FRAGILITY", "FORWARD", 20),
        ("STRUCTURAL_VELOCITY", "FORWARD", 5),
        ("STRUCTURAL_VELOCITY", "FORWARD", 20),
        ("LEGACY_20D_SEVERITY", "FORWARD", 5),
        ("LEGACY_20D_SEVERITY", "FORWARD", 20),
    }
    assert {(item.signal_code, item.window_direction, item.window_days) for item in confirming} == {
        ("FRACTURE_SIGNAL", "TRAILING", 1),
        ("FRACTURE_SIGNAL", "TRAILING", 5),
    }


@pytest.mark.asyncio
async def test_timeline_exposes_actual_closes_for_each_configured_index() -> None:
    client = FakeReadClient()
    config = DomesticMarketConfig(
        primary_exchange="SH",
        primary_symbol="000300",
        minimum_observations=80,
        indices=[
            IndexConfig(exchange="SH", symbol="000300", name="沪深300"),
            IndexConfig(exchange="SH", symbol="000016", name="上证50"),
        ],
    )
    service = DomesticMarketRiskService(client, config)  # type: ignore[arg-type]

    timeline = await service.assessment_timeline(
        snapshot_type=SnapshotType.POST_CLOSE,
        end_date=date(2026, 9, 2),
        lookback_days=20,
    )

    assert [item.key for item in timeline.indices] == ["SH.000300", "SH.000016"]
    assert timeline.points[-1].index_closes["SH.000300"] == 199
    assert timeline.points[-1].index_closes["SH.000016"] == 2099


@pytest.mark.asyncio
async def test_manual_industry_hierarchy_listing_uses_three_day_cache() -> None:
    client = FakeReadClient()
    config = DomesticMarketConfig(
        primary_exchange="SH",
        primary_symbol="000300",
        minimum_observations=80,
        dated_cache_ttl_seconds=3 * 24 * 60 * 60,
        indices=[IndexConfig(exchange="SH", symbol="000300", name="沪深300")],
    )
    service = DomesticMarketRiskService(client, config)  # type: ignore[arg-type]

    first = await service.list_industry_categories(level=3, parent_code="270200")
    second = await service.list_industry_categories(level=3, parent_code="270200")

    assert first is second
    assert first[0].name == "印制电路板"
    assert client.category_calls == 1
