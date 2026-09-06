from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from aegis.config import DomesticMarketConfig, IndexConfig
from aegis.domain.domestic_market import DomesticMarketRuleEngine, ResolvedIndexSeries
from aegis.models import (
    AssessmentStatus,
    DailyBar,
    EarlyWarningLevel,
    EarlyWarningState,
    IndexSecurity,
    IndustryCategory,
    IndustryDailyRow,
    IndustryMarketSeries,
    IndustrySeries,
    MarginMarketSeries,
    MarginSummaryRow,
    MarketBreadthRow,
    MarketBreadthSeries,
    RiskLevel,
)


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


def make_breadth(*, stressed: bool = False) -> MarketBreadthSeries:
    start = date(2026, 1, 31)
    rows: list[MarketBreadthRow] = []
    for offset in range(120):
        rows.append(
            MarketBreadthRow(
                trade_date=start + timedelta(days=offset),
                eligible_security_count=5200,
                observed_security_count=5100,
                return_observation_count=5090,
                ma20_observation_count=5000,
                ma60_observation_count=4900,
                high_low_20_observation_count=5000,
                coverage_ratio=0.9808,
                advance_count=1300 if stressed else 3300,
                decline_count=3700 if stressed else 1700,
                flat_count=90,
                advance_ratio=0.255 if stressed else 0.648,
                above_ma20_count=1500 if stressed else 3400,
                above_ma20_ratio=0.30 if stressed else 0.68,
                above_ma60_count=1400 if stressed else 3200,
                above_ma60_ratio=0.286 if stressed else 0.653,
                new_high_20_count=50 if stressed else 220,
                new_high_20_ratio=0.01 if stressed else 0.044,
                new_low_20_count=450 if stressed else 40,
                new_low_20_ratio=0.09 if stressed else 0.008,
                total_amount=900_000_000_000,
                median_return=-0.008 if stressed else 0.004,
                return_dispersion=0.03 if stressed else 0.015,
                mean_market_correlation_20d=0.72 if stressed else 0.42,
                correlation_observation_count=4800,
                quality_status=AssessmentStatus.VALID,
                quality_warnings=[],
            )
        )
    return MarketBreadthSeries(
        market="zh_a",
        asset_type="stock",
        exchanges=["SH", "SZ"],
        requested_as_of_date=rows[-1].trade_date,
        as_of_date=rows[-1].trade_date,
        lookback_days=120,
        breadth_scope="FULL_SH_SZ_STOCK_UNIVERSE",
        methodology_version="zh-a-market-breadth-v0.1.0",
        source_table="ods.bars_stock_zh_a_daily_nf",
        correlation_method="MEAN_STOCK_TO_EQUAL_WEIGHT_MARKET_CORRELATION_20D",
        rows=rows,
    )


def make_structural_inputs() -> tuple[IndustryMarketSeries, MarginMarketSeries]:
    end = make_series()[0].bars[-1].trade_date
    start = end - timedelta(days=319)
    industry_series: list[IndustrySeries] = []
    for index in range(25):
        category_id = 1000 + index
        price = 1000.0 + index * 8
        rows: list[IndustryDailyRow] = []
        for offset in range(320):
            change = 0.0004 + index * 0.000005
            amount = 1_000_000.0 * (1 + index / 50)
            pe = 12.0 + index * 0.2
            pb = 1.4 + index * 0.03
            if index == 0 and offset >= 300:
                change = 0.012
                amount *= 2.2
                pe += offset / 20
                pb += offset / 300
            price *= 1 + change
            rows.append(
                IndustryDailyRow(
                    category_id=category_id,
                    trade_date=start + timedelta(days=offset),
                    close=price,
                    amount=amount,
                    pe=pe,
                    pb=pb,
                    total_cap=400_000_000 + index * 5_000_000,
                )
            )
        industry_series.append(
            IndustrySeries(
                category=IndustryCategory(
                    id=category_id,
                    code=f"80{index:04d}",
                    index_code=f"80{index:04d}.SI",
                    name=f"测试行业{index + 1}",
                    level=1,
                ),
                rows=rows,
            )
        )
    margins = MarginMarketSeries(
        rows=[
            MarginSummaryRow(
                trade_date=start + timedelta(days=offset),
                financing_balance=2_000_000_000_000 * (1 + offset / 4000),
                margin_total_balance=2_050_000_000_000 * (1 + offset / 4000),
            )
            for offset in range(320)
        ]
    )
    return IndustryMarketSeries(rows_by_industry=industry_series), margins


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


def test_valid_full_market_breadth_replaces_index_proxy() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")
    result = engine.assess(make_series(), breadth=make_breadth())

    assert result.status == AssessmentStatus.VALID
    assert result.data_quality.breadth_scope == "FULL_SH_SZ_STOCK_UNIVERSE"
    assert result.data_quality.breadth_observed_security_count == 5100
    assert "SECURITY_BREADTH_NOT_AVAILABLE" not in result.data_quality.reason_codes
    assert result.lineage.breadth_methodology_version == "zh-a-market-breadth-v0.1.0"
    assert result.early_warning is not None
    assert result.early_warning.experimental is True
    assert {item.code for item in result.early_warning.structural_dimensions} == {
        "PARTICIPATION_WEAKNESS",
        "CONCENTRATION_CROWDING",
        "CORRELATION_FRAGILITY",
    }
    assert {item.code for item in result.early_warning.fracture_dimensions} == {
        "PRICE_BREAK",
        "BREADTH_BREAK",
        "VOLATILITY_ACCELERATION",
        "LIQUIDITY_WITHDRAWAL",
        "CONTAGION_TRIGGER",
    }
    assert result.early_warning.unavailable_dimensions == [
        "VALUATION",
        "INDUSTRY_CROWDING",
        "LEVERAGE",
    ]
    assert result.early_warning.state_basis
    assert result.early_warning.business_alert
    for horizon in result.horizons:
        component = next(item for item in horizon.components if item.code == "BREADTH")
        assert component.status == AssessmentStatus.VALID
        assert component.metrics["scope"] == "FULL_SH_SZ_STOCK_UNIVERSE"


def test_industry_valuation_and_leverage_complete_structural_warning() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")
    industries, margin = make_structural_inputs()

    result = engine.assess(
        make_series(),
        breadth=make_breadth(),
        industries=industries,
        margin=margin,
    )

    assert result.early_warning is not None
    warning = result.early_warning
    assert {item.code for item in warning.structural_dimensions} == {
        "PARTICIPATION_WEAKNESS",
        "CONCENTRATION_CROWDING",
        "CORRELATION_FRAGILITY",
        "VALUATION_STRETCH",
        "LEVERAGE_BUILDUP",
    }
    assert warning.unavailable_dimensions == []
    assert warning.industry_universe_size == 25
    assert warning.industry_as_of_date == result.as_of_date
    assert warning.leverage_as_of_date == result.as_of_date
    assert warning.industry_signals[0].name == "测试行业1"
    assert warning.industry_signals[0].crowding_score > 50
    assert warning.industry_signals[0].risk_score >= 60
    assert warning.state == EarlyWarningState.NORMAL
    assert warning.alert_level == EarlyWarningLevel.NONE
    assert "测试行业1" not in warning.business_alert
    assert warning.business_alert == "维持常规盘后监测，无需新增专项风险复核。"
    assert warning.structural_fragility_score == warning.structural_level_score
    assert 0 <= warning.structural_velocity_score <= 100
    assert 0 <= warning.fracture_confirmation_score <= 100
    assert abs(sum(item.weight for item in warning.structural_dimensions) - 1) < 1e-9
    assert result.lineage.industry_methodology_version == "swhy-hierarchical-structural-risk-v0.3.0"
    assert result.lineage.industry_source_table == "ods.industry_daily"
    assert result.lineage.margin_source_table == "ods.margin_summary"


def test_industry_risk_supports_bounded_small_sibling_scope() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")
    industries, _ = make_structural_inputs()
    narrow_scope = industries.model_copy(
        update={"rows_by_industry": industries.rows_by_industry[:3]}
    )
    assessment_date = narrow_scope.rows_by_industry[0].rows[-1].trade_date

    result = engine.calculate_industry_risk(narrow_scope, assessment_date)

    assert result is not None
    assert result.universe_size == 3
    assert len(result.signals) == 3


def test_missing_industry_valuation_is_unknown_and_reweights_to_crowding() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")
    industries, _ = make_structural_inputs()
    without_valuation = industries.model_copy(
        update={
            "rows_by_industry": [
                item.model_copy(
                    update={
                        "rows": [
                            row.model_copy(update={"pe": None, "pb": None})
                            for row in item.rows
                        ]
                    }
                )
                for item in industries.rows_by_industry
            ]
        }
    )
    assessment_date = without_valuation.rows_by_industry[0].rows[-1].trade_date

    result = engine.calculate_industry_risk(without_valuation, assessment_date)

    assert result is not None
    assert result.valuation_score is None
    assert result.valuation_metrics["valuation_observed_industry_count"] == 0
    for signal in result.signals:
        assert signal.valuation_score is None
        assert signal.valuation_status == AssessmentStatus.UNKNOWN
        assert signal.crowding_weight == 1
        assert signal.valuation_weight == 0
        assert signal.valuation_contribution is None
        assert signal.risk_score == signal.crowding_score


def test_missing_industry_valuation_is_removed_from_market_structural_denominator() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")
    industries, margin = make_structural_inputs()
    without_valuation = industries.model_copy(
        update={
            "rows_by_industry": [
                item.model_copy(
                    update={
                        "rows": [
                            row.model_copy(update={"pe": None, "pb": None})
                            for row in item.rows
                        ]
                    }
                )
                for item in industries.rows_by_industry
            ]
        }
    )

    assessment = engine.assess(
        make_series(),
        breadth=make_breadth(),
        industries=without_valuation,
        margin=margin,
    )

    assert assessment.early_warning is not None
    warning = assessment.early_warning
    assert "VALUATION" in warning.unavailable_dimensions
    assert "VALUATION_STRETCH" not in {
        item.code for item in warning.structural_dimensions
    }
    assert abs(sum(item.weight for item in warning.structural_dimensions) - 1) < 1e-9


def test_missing_structural_inputs_are_reweighted_not_scored_as_zero() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")

    result = engine.assess(make_series(), breadth=make_breadth())

    assert result.early_warning is not None
    warning = result.early_warning
    assert abs(sum(item.weight for item in warning.structural_dimensions) - 1) < 1e-9
    assert not {
        "INDUSTRY_CROWDING",
        "VALUATION_STRETCH",
        "LEVERAGE_BUILDUP",
    } & {item.code for item in warning.structural_dimensions}
    assert warning.unavailable_dimensions == [
        "VALUATION",
        "INDUSTRY_CROWDING",
        "LEVERAGE",
    ]


def test_latest_snapshot_uses_last_common_valid_date_without_breadth_proxy() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")
    series = make_series()
    primary = series[0]
    latest = primary.bars[-1]
    next_bar = latest.model_copy(
        update={
            "trade_date": latest.trade_date + timedelta(days=1),
            "open": latest.open * 1.001,
            "high": latest.high * 1.001,
            "low": latest.low * 1.001,
            "close": latest.close * 1.001,
        }
    )
    series[0] = ResolvedIndexSeries(
        primary.spec,
        primary.security,
        (*primary.bars, next_bar),
    )

    result = engine.assess(series, breadth=make_breadth())

    assert result.as_of_date == latest.trade_date
    assert result.status == AssessmentStatus.VALID
    assert result.data_quality.breadth_scope == "FULL_SH_SZ_STOCK_UNIVERSE"
    assert result.data_quality.alignment_applied is True
    assert result.data_quality.calculation_date == latest.trade_date
    assert result.data_quality.primary_index_latest_date == next_bar.trade_date
    assert result.data_quality.core_indices_common_latest_date == latest.trade_date
    assert result.data_quality.breadth_source_latest_date == latest.trade_date
    assert result.data_quality.alignment_note is not None
    assert "不会因此改用指数代理" in result.data_quality.alignment_note


def test_structural_fragility_detects_breadth_decay_before_primary_breaks() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")
    breadth = make_breadth()
    rows = list(breadth.rows)
    for index in range(len(rows) - 5, len(rows)):
        rows[index] = rows[index].model_copy(
            update={
                "advance_ratio": 0.15,
                "above_ma20_ratio": 0.20,
                "above_ma60_ratio": 0.25,
                "new_high_20_ratio": 0.0,
                "new_low_20_ratio": 0.15,
                "total_amount": 2_000_000_000_000,
                "median_return": -0.012,
                "mean_market_correlation_20d": 0.90,
            }
        )
    breadth = breadth.model_copy(update={"rows": rows})

    result = engine.assess(make_series(), breadth=breadth)

    assert result.early_warning is not None
    assert _period_return_for_test(make_series()[0].bars, 5) > 0
    assert result.early_warning.structural_fragility_score >= 45
    assert result.early_warning.state.value in {"BUILDUP", "FRAGILE", "CONTAGION"}
    divergence = next(
        item
        for item in result.early_warning.structural_dimensions
        if item.code == "PARTICIPATION_WEAKNESS"
    )
    assert divergence.score >= 70


def test_fracture_signal_is_more_sensitive_to_fast_selloff() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")

    calm = engine.assess(make_series(), breadth=make_breadth())
    stressed = engine.assess(
        make_series(stressed=True),
        breadth=make_breadth(stressed=True),
    )

    assert calm.early_warning is not None
    assert stressed.early_warning is not None
    assert (
        stressed.early_warning.fracture_signal_score
        > calm.early_warning.fracture_signal_score
    )


def test_warning_state_thresholds_match_high_signal_validation_thresholds() -> None:
    state, level = DomesticMarketRuleEngine._warning_state(60, 20, 55, 35)

    assert state == EarlyWarningState.CONTAGION
    assert level == EarlyWarningLevel.ALERT


def test_repair_is_not_inferred_from_one_snapshot_without_prior_risk_path() -> None:
    state, level = DomesticMarketRuleEngine._warning_state(50, 20, 20, 0)

    assert state == EarlyWarningState.BUILDUP
    assert level == EarlyWarningLevel.WATCH


def test_unconfirmed_price_and_breadth_damage_cannot_become_breaking() -> None:
    state, level = DomesticMarketRuleEngine._warning_state(20, 10, 55, 34.9)

    assert state == EarlyWarningState.BUILDUP
    assert level == EarlyWarningLevel.WATCH


def test_full_market_breadth_requires_longest_horizon_warmup() -> None:
    engine = DomesticMarketRuleEngine(config(), "https://phoenixa.invalid/api/v2")
    breadth = make_breadth()
    breadth = breadth.model_copy(update={"rows": breadth.rows[-59:]})

    result = engine.assess(make_series(), breadth=breadth)

    assert result.status == AssessmentStatus.DEGRADED
    assert result.data_quality.breadth_scope == "CORE_INDEX_PROXY"
    assert "SECURITY_BREADTH_HISTORY_INCOMPLETE" in result.data_quality.reason_codes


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


def _period_return_for_test(bars: tuple[DailyBar, ...], days: int) -> float:
    return bars[-1].close / bars[-days - 1].close - 1
