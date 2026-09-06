from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from aegis.config import DomesticMarketConfig, IndexConfig
from aegis.domain.domestic_market import DomesticMarketRuleEngine, ResolvedIndexSeries
from aegis.models import AssessmentStatus, DailyBar, IndexSecurity, RiskLevel


INDEX_SPECS = [
    IndexConfig(exchange="SH", symbol="000300", name="沪深300"),
    IndexConfig(exchange="SH", symbol="000001", name="上证指数"),
    IndexConfig(exchange="SH", symbol="000905", name="中证500"),
    IndexConfig(exchange="SH", symbol="000852", name="中证1000"),
    IndexConfig(exchange="SZ", symbol="399001", name="深证成指"),
    IndexConfig(exchange="SZ", symbol="399006", name="创业板指"),
    IndexConfig(exchange="SH", symbol="000688", name="科创50"),
]


def config() -> DomesticMarketConfig:
    return DomesticMarketConfig(
        indices=INDEX_SPECS,
        primary_exchange="SH",
        primary_symbol="000300",
        minimum_observations=80,
    )


def make_series(*, stressed: bool = False, short_primary: bool = False) -> list[ResolvedIndexSeries]:
    output: list[ResolvedIndexSeries] = []
    start = date(2026, 1, 1)
    for index, spec in enumerate(INDEX_SPECS):
        size = 30 if short_primary and spec.symbol == "000300" else 150
        price = 1000.0 + index * 30
        bars: list[DailyBar] = []
        for offset in range(size):
            if stressed and offset >= size - 65:
                change = -0.008 + (0.018 if offset % 2 == 0 else -0.016) - index * 0.0003
            else:
                change = 0.0012 + index * 0.00003
            price *= 1 + change
            amount = int(100_000_000 * (0.58 if stressed and offset == size - 1 else 1 + offset / 1000))
            bars.append(
                DailyBar(
                    security_id=100 + index,
                    symbol=spec.symbol,
                    trade_date=start + timedelta(days=offset),
                    open=price * 0.998,
                    high=price * 1.005,
                    low=price * 0.995,
                    close=price,
                    volume=1_000_000,
                    amount=amount,
                )
            )
        security = IndexSecurity(
            security_id=100 + index,
            exchange=spec.exchange,
            asset_type="index",
            symbol=spec.symbol,
            market="zh_a",
            name=spec.name,
            status="active",
        )
        output.append(ResolvedIndexSeries(spec, security, tuple(bars)))
    return output


def test_stressed_market_scores_higher_and_horizons_are_distinct() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")
    now = datetime(2026, 9, 5, tzinfo=timezone.utc)

    calm = engine.assess(make_series(), computed_at=now)
    stressed = engine.assess(make_series(stressed=True), computed_at=now)

    assert calm.status == AssessmentStatus.DEGRADED
    assert stressed.status == AssessmentStatus.DEGRADED
    assert stressed.severity_score is not None
    assert calm.severity_score is not None
    assert stressed.severity_score > calm.severity_score
    assert stressed.risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL}
    scores = {item.horizon: item.severity_score for item in stressed.horizons}
    assert set(scores) == {"1d", "5d", "20d", "60d"}
    assert len(set(scores.values())) > 1
    assert stressed.data_quality.breadth_scope == "CORE_INDEX_PROXY"
    assert "SECURITY_BREADTH_NOT_AVAILABLE" in stressed.data_quality.reason_codes


def test_same_input_has_stable_assessment_id_and_lineage_digest() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")
    first = engine.assess(make_series(), computed_at=datetime(2026, 9, 5, tzinfo=timezone.utc))
    second = engine.assess(make_series(), computed_at=datetime(2026, 9, 6, tzinfo=timezone.utc))

    assert first.assessment_id == second.assessment_id
    assert first.lineage.input_digest == second.lineage.input_digest
    assert first.lineage.input_access_mode == "READ_ONLY_GET"


def test_short_primary_history_returns_unknown_instead_of_low_risk() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")
    result = engine.assess(make_series(short_primary=True))

    assert result.status == AssessmentStatus.UNKNOWN
    assert result.risk_level == RiskLevel.UNKNOWN
    assert result.severity_score is None
    assert result.horizons == []
    assert "PRIMARY_HISTORY_INSUFFICIENT" in result.data_quality.reason_codes


def test_contract_contains_no_trading_action_or_probability() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")
    payload = engine.assess(make_series()).model_dump(mode="json")
    serialized = str(payload).lower()

    for forbidden in ("buy", "sell", "position", "target_price"):
        assert forbidden not in serialized
    assert not any("probability" in key for key in payload)
    assert payload["severity_kind"] == "rule_severity_not_probability"
