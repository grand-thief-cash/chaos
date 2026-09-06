from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from aegis.api import create_app
from aegis.config import AppConfig, DomesticMarketConfig, IndexConfig
from aegis.models import (
    AssessmentLineage,
    AssessmentStatus,
    DataQuality,
    DomesticMarketAssessment,
    DomesticMarketRiskTimeline,
    IndustryCategory,
    IndustryRiskAssessment,
    IndustryRiskSignal,
    RiskLevel,
    SnapshotType,
)


class FakeService:
    async def latest_assessment(self, **_: object) -> DomesticMarketAssessment:
        return DomesticMarketAssessment(
            assessment_id="test-assessment",
            subject_id="CN_A",
            snapshot_type=SnapshotType.POST_CLOSE,
            as_of_date=None,
            as_of_time=None,
            data_cutoff_time=None,
            computed_at=datetime(2026, 9, 5, tzinfo=timezone.utc),
            status=AssessmentStatus.UNKNOWN,
            risk_level=RiskLevel.UNKNOWN,
            severity_score=None,
            horizons=[],
            data_quality=DataQuality(
                status=AssessmentStatus.UNKNOWN,
                confidence_score=0,
                expected_index_count=1,
                resolved_index_count=0,
                usable_index_count=0,
                breadth_scope="CORE_INDEX_PROXY",
                minimum_observations=80,
                index_coverage=[],
                stale_or_missing_indices=["沪深300"],
                insufficient_history_indices=[],
                reason_codes=["PRIMARY_INDEX_MISSING"],
            ),
            lineage=AssessmentLineage(
                engine_version="aegis-test",
                ruleset_version="test",
                input_service="fake",
                input_access_mode="READ_ONLY_GET",
                input_security_ids=[],
                input_digest="0" * 64,
            ),
        )

    async def assessment_timeline(self, **_: object) -> DomesticMarketRiskTimeline:
        return DomesticMarketRiskTimeline(
            subject_id="CN_A",
            snapshot_type=SnapshotType.POST_CLOSE,
            start_date=None,
            end_date=None,
            computed_at=datetime(2026, 9, 5, tzinfo=timezone.utc),
            benchmark_security_id=1,
            benchmark_exchange="SH",
            benchmark_symbol="000300",
            benchmark_name="沪深300",
            ruleset_version="test",
            points=[],
        )

    async def industry_assessment(self, **_: object) -> IndustryRiskAssessment:
        return IndustryRiskAssessment(
            level=3,
            parent_code="270200",
            comparison_scope="父级 270200 下的申万3级同层行业",
            as_of_date=datetime(2026, 9, 3).date(),
            universe_size=1,
            high_signal_count=1,
            watch_signal_count=0,
            signals=[
                IndustryRiskSignal(
                    category_id=367,
                    code="270202",
                    index_code="850822.SI",
                    name="印制电路板",
                    trade_date=datetime(2026, 9, 3).date(),
                    risk_score=72,
                    crowding_score=75,
                    valuation_score=66,
                    crowding_weight=0.65,
                    valuation_weight=0.35,
                    crowding_contribution=48.75,
                    valuation_contribution=23.1,
                    valuation_status=AssessmentStatus.VALID,
                )
            ],
            business_alert="将印制电路板纳入行业专项复核。",
        )

    async def search_industry_categories(self, **_: object) -> list[IndustryCategory]:
        return [
            IndustryCategory(
                id=367,
                code="270202",
                index_code="850822.SI",
                name="印制电路板",
                level=3,
                parent_code="270200",
                parent_name="电子元件",
            )
        ]

    async def list_industry_categories(self, **_: object) -> list[IndustryCategory]:
        return [
            IndustryCategory(
                id=367,
                code="270202",
                index_code="850822.SI",
                name="印制电路板",
                level=3,
                parent_code="270200",
            )
        ]


def app_config() -> AppConfig:
    return AppConfig(
        env="test",
        domestic_market=DomesticMarketConfig(
            primary_exchange="SH",
            primary_symbol="000300",
            indices=[IndexConfig(exchange="SH", symbol="000300", name="沪深300")],
        ),
    )


@pytest.mark.asyncio
async def test_health_and_latest_contract() -> None:
    app = create_app(app_config(), FakeService())  # type: ignore[arg-type]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        health = await client.get("/health")
        latest = await client.get(
            "/api/v1/risk/domestic-market/assessments/latest",
            params={"snapshot_type": "POST_CLOSE"},
        )
        timeline = await client.get(
            "/api/v1/risk/domestic-market/assessments/timeline",
            params={"snapshot_type": "POST_CLOSE", "lookback_days": 20},
        )
        industry = await client.get(
            "/api/v1/risk/industries/assessments/latest",
            params={"level": 3, "parent_code": "270200"},
        )
        search = await client.get(
            "/api/v1/risk/industries/categories/search",
            params={"query": "PCB"},
        )
        categories = await client.get(
            "/api/v1/risk/industries/categories",
            params={"level": 3, "parent_code": "270200"},
        )

    assert health.status_code == 200
    assert health.json()["input_access_mode"] == "READ_ONLY_GET"
    assert latest.status_code == 200
    assert latest.json()["status"] == "UNKNOWN"
    assert timeline.status_code == 200
    assert timeline.json()["benchmark_symbol"] == "000300"
    assert industry.status_code == 200
    assert industry.json()["signals"][0]["name"] == "印制电路板"
    assert search.status_code == 200
    assert search.json()[0]["parent_code"] == "270200"
    assert categories.status_code == 200
    assert categories.json()[0]["name"] == "印制电路板"


@pytest.mark.asyncio
async def test_unsupported_snapshot_fails_validation() -> None:
    app = create_app(app_config(), FakeService())  # type: ignore[arg-type]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/api/v1/risk/domestic-market/assessments/latest",
            params={"snapshot_type": "PRE_OPEN"},
        )

    assert response.status_code == 422
