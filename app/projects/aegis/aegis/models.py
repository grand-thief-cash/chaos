from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SnapshotType(StrEnum):
    POST_CLOSE = "POST_CLOSE"


class AssessmentStatus(StrEnum):
    VALID = "VALID"
    DEGRADED = "DEGRADED"
    UNKNOWN = "UNKNOWN"
    INVALID = "INVALID"


class RiskLevel(StrEnum):
    LOW = "LOW"
    MODERATE = "MODERATE"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"
    UNKNOWN = "UNKNOWN"


class EarlyWarningState(StrEnum):
    NORMAL = "NORMAL"
    BUILDUP = "BUILDUP"
    FRAGILE = "FRAGILE"
    BREAKING = "BREAKING"
    CONTAGION = "CONTAGION"
    REPAIR = "REPAIR"


class EarlyWarningLevel(StrEnum):
    NONE = "NONE"
    WATCH = "WATCH"
    WARNING = "WARNING"
    ALERT = "ALERT"
    RECOVERY = "RECOVERY"


class IndexSecurity(APIModel):
    security_id: int = Field(gt=0)
    exchange: str
    asset_type: str
    symbol: str
    market: str
    name: str
    status: str
    created_at: datetime | None = None
    updated_at: datetime | None = None


class DailyBar(APIModel):
    security_id: int = Field(gt=0)
    symbol: str = ""
    trade_date: date
    open: float
    high: float
    low: float
    close: float = Field(gt=0)
    volume: int | None = None
    amount: int | None = None
    preclose: float | None = None
    pct_chg: float | None = None


class MarketBreadthRow(APIModel):
    trade_date: date
    eligible_security_count: int = Field(ge=0)
    observed_security_count: int = Field(ge=0)
    return_observation_count: int = Field(ge=0)
    ma20_observation_count: int = Field(ge=0)
    ma60_observation_count: int = Field(ge=0)
    high_low_20_observation_count: int = Field(ge=0)
    coverage_ratio: float | None = Field(default=None, ge=0)
    advance_count: int = Field(ge=0)
    decline_count: int = Field(ge=0)
    flat_count: int = Field(ge=0)
    advance_ratio: float | None = Field(default=None, ge=0, le=1)
    above_ma20_count: int = Field(ge=0)
    above_ma20_ratio: float | None = Field(default=None, ge=0, le=1)
    above_ma60_count: int = Field(ge=0)
    above_ma60_ratio: float | None = Field(default=None, ge=0, le=1)
    new_high_20_count: int = Field(ge=0)
    new_high_20_ratio: float | None = Field(default=None, ge=0, le=1)
    new_low_20_count: int = Field(ge=0)
    new_low_20_ratio: float | None = Field(default=None, ge=0, le=1)
    total_amount: float | None = Field(default=None, ge=0)
    median_return: float | None = None
    return_dispersion: float | None = Field(default=None, ge=0)
    mean_market_correlation_20d: float | None = Field(default=None, ge=-1, le=1)
    correlation_observation_count: int = Field(ge=0)
    quality_status: AssessmentStatus
    quality_warnings: list[str]


class MarketBreadthSeries(APIModel):
    market: str
    asset_type: str
    exchanges: list[str]
    requested_as_of_date: date | None = None
    as_of_date: date | None = None
    lookback_days: int = Field(ge=1, le=500)
    breadth_scope: str
    methodology_version: str
    source_table: str
    correlation_method: str
    cached: bool = False
    cache_ttl_seconds: int = Field(default=0, ge=0)
    rows: list[MarketBreadthRow]


class IndustryCategory(APIModel):
    id: int = Field(gt=0)
    source: str = "amazing_data"
    taxonomy: str = "swhy"
    market: str = "zh_a"
    code: str
    index_code: str | None = None
    name: str
    level: int = Field(ge=1)
    parent_code: str | None = None
    parent_name: str | None = None
    is_leaf: bool = True
    attrs: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class IndustryDailyRow(APIModel):
    category_id: int = Field(gt=0)
    trade_date: date
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float = Field(gt=0)
    pre_close: float | None = Field(default=None, gt=0)
    volume: float | None = Field(default=None, ge=0)
    amount: float | None = Field(default=None, ge=0)
    pe: float | None = None
    pb: float | None = None
    total_cap: float | None = Field(default=None, ge=0)
    a_float_cap: float | None = Field(default=None, ge=0)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class IndustrySeries(APIModel):
    category: IndustryCategory
    rows: list[IndustryDailyRow]


class IndustryMarketSeries(APIModel):
    source: str = "amazing_data"
    taxonomy: str = "swhy"
    market: str = "zh_a"
    source_table: str = "ods.industry_daily"
    rows_by_industry: list[IndustrySeries]


class MarginSummaryRow(APIModel):
    trade_date: date
    financing_balance: float | None = Field(default=None, ge=0)
    financing_buy: float | None = Field(default=None, ge=0)
    financing_repay: float | None = Field(default=None, ge=0)
    securities_balance: float | None = Field(default=None, ge=0)
    securities_sell_volume: float | None = Field(default=None, ge=0)
    margin_total_balance: float | None = Field(default=None, ge=0)


class MarginMarketSeries(APIModel):
    market: str = "zh_a"
    source_table: str = "ods.margin_summary"
    rows: list[MarginSummaryRow]


class RiskComponent(APIModel):
    code: str
    label: str
    score: float = Field(ge=0, le=100)
    weight: float = Field(ge=0, le=1)
    contribution: float = Field(ge=0, le=100)
    status: AssessmentStatus
    summary: str
    metrics: dict[str, float | int | str | None]


class RiskDriver(APIModel):
    feature_code: str
    label: str
    dimension: str
    direction: str
    observed_value: float | int | str | None
    threshold: float | int | str | None = None
    contribution: float = Field(ge=0)
    description: str


class HorizonAssessment(APIModel):
    horizon: str
    horizon_trading_days: int
    status: AssessmentStatus
    risk_level: RiskLevel
    severity_score: float | None = Field(default=None, ge=0, le=100)
    severity_kind: str = "rule_severity_not_probability"
    components: list[RiskComponent]
    top_drivers: list[RiskDriver]


class IndustryRiskSignal(APIModel):
    category_id: int = Field(gt=0)
    code: str
    index_code: str | None = None
    name: str
    trade_date: date
    risk_score: float = Field(ge=0, le=100)
    crowding_score: float = Field(ge=0, le=100)
    valuation_score: float | None = Field(default=None, ge=0, le=100)
    crowding_weight: float = Field(ge=0, le=1)
    valuation_weight: float = Field(ge=0, le=1)
    crowding_contribution: float = Field(ge=0, le=100)
    valuation_contribution: float | None = Field(default=None, ge=0, le=100)
    valuation_status: AssessmentStatus
    return_20d: float | None = None
    relative_return_20d: float | None = None
    amount_share_5d: float | None = Field(default=None, ge=0, le=1)
    amount_share_percentile: float | None = Field(default=None, ge=0, le=100)
    amount_to_252d_median: float | None = Field(default=None, ge=0)
    leadership_persistence_20d: float | None = Field(default=None, ge=0, le=1)
    pe: float | None = None
    pe_percentile: float | None = Field(default=None, ge=0, le=100)
    pb: float | None = None
    pb_percentile: float | None = Field(default=None, ge=0, le=100)


class IndustryRiskAssessment(APIModel):
    subject_type: str = "industry"
    source: str = "amazing_data"
    taxonomy: str = "swhy"
    market: str = "zh_a"
    level: int = Field(ge=1, le=3)
    parent_code: str | None = None
    comparison_scope: str
    as_of_date: date
    universe_size: int = Field(ge=0)
    high_signal_count: int = Field(ge=0)
    watch_signal_count: int = Field(ge=0)
    signals: list[IndustryRiskSignal]
    business_alert: str
    methodology_version: str = "swhy-hierarchical-structural-risk-v0.3.0"
    source_table: str = "ods.industry_daily"
    experimental: bool = True


class EarlyWarningAssessment(APIModel):
    state: EarlyWarningState
    alert_level: EarlyWarningLevel
    structural_fragility_score: float = Field(ge=0, le=100)
    structural_level_score: float = Field(ge=0, le=100)
    structural_velocity_score: float = Field(ge=0, le=100)
    fracture_signal_score: float = Field(ge=0, le=100)
    fracture_confirmation_score: float = Field(ge=0, le=100)
    structural_dimensions: list[RiskComponent]
    fracture_dimensions: list[RiskComponent]
    top_signals: list[RiskDriver]
    industry_signals: list[IndustryRiskSignal] = Field(default_factory=list)
    industry_as_of_date: date | None = None
    leverage_as_of_date: date | None = None
    industry_universe_size: int = Field(default=0, ge=0)
    unavailable_dimensions: list[str]
    summary: str
    state_basis: str
    business_alert: str
    methodology_version: str = "domestic-structural-warning-v0.5.0"
    experimental: bool = True


class IndexCoverage(APIModel):
    security_id: int | None = None
    exchange: str
    symbol: str
    name: str
    observations: int = Field(ge=0)
    first_date: date | None = None
    last_date: date | None = None
    current_on_assessment_date: bool = False
    usable: bool = False


class DataQuality(APIModel):
    status: AssessmentStatus
    confidence_score: float = Field(ge=0, le=100)
    expected_index_count: int = Field(ge=0)
    resolved_index_count: int = Field(ge=0)
    usable_index_count: int = Field(ge=0)
    breadth_scope: str
    minimum_observations: int
    index_coverage: list[IndexCoverage]
    stale_or_missing_indices: list[str]
    insufficient_history_indices: list[str]
    reason_codes: list[str]
    breadth_as_of_date: date | None = None
    breadth_expected_security_count: int = Field(default=0, ge=0)
    breadth_observed_security_count: int = Field(default=0, ge=0)
    breadth_coverage_ratio: float | None = Field(default=None, ge=0)
    breadth_methodology_version: str | None = None
    breadth_warnings: list[str] = Field(default_factory=list)
    alignment_applied: bool = False
    calculation_date: date | None = None
    primary_index_latest_date: date | None = None
    core_indices_common_latest_date: date | None = None
    breadth_source_latest_date: date | None = None
    alignment_note: str | None = None


class AssessmentLineage(APIModel):
    engine_version: str
    ruleset_version: str
    input_service: str
    input_access_mode: str
    primary_security_id: int | None = None
    input_security_ids: list[int]
    input_digest: str
    breadth_methodology_version: str | None = None
    breadth_source_table: str | None = None
    industry_methodology_version: str | None = None
    industry_source_table: str | None = None
    industry_as_of_date: date | None = None
    margin_source_table: str | None = None
    margin_as_of_date: date | None = None


class DomesticMarketAssessment(APIModel):
    assessment_id: str
    subject_type: str = "market"
    subject_id: str
    subject_name: str = "A股市场"
    snapshot_type: SnapshotType
    as_of_date: date | None
    as_of_time: datetime | None
    data_cutoff_time: datetime | None
    computed_at: datetime
    status: AssessmentStatus
    risk_level: RiskLevel
    severity_score: float | None = Field(default=None, ge=0, le=100)
    severity_kind: str = "rule_severity_not_probability"
    horizons: list[HorizonAssessment]
    early_warning: EarlyWarningAssessment | None = None
    data_quality: DataQuality
    lineage: AssessmentLineage
    disclaimer: str = "结构脆弱度与破裂信号均为实验性观测，未通过历史门禁前不代表有效预测，也不构成买卖或仓位建议。"


class RiskTimelineHorizon(APIModel):
    horizon: str
    severity_score: float | None = Field(default=None, ge=0, le=100)
    risk_level: RiskLevel
    component_scores: dict[str, float]
    component_contributions: dict[str, float]


class RiskTimelineIndex(APIModel):
    key: str
    security_id: int | None = None
    exchange: str
    symbol: str
    name: str


class RiskTimelinePoint(APIModel):
    trade_date: date
    status: AssessmentStatus
    breadth_scope: str
    confidence_score: float = Field(ge=0, le=100)
    quality_reason_codes: list[str]
    benchmark_close: float = Field(gt=0)
    benchmark_normalized: float = Field(gt=0)
    benchmark_drawdown: float = Field(le=0)
    index_closes: dict[str, float | None] = Field(default_factory=dict)
    early_warning_state: EarlyWarningState | None = None
    early_warning_level: EarlyWarningLevel | None = None
    structural_fragility_score: float | None = Field(default=None, ge=0, le=100)
    structural_velocity_score: float | None = Field(default=None, ge=0, le=100)
    fracture_signal_score: float | None = Field(default=None, ge=0, le=100)
    fracture_confirmation_score: float | None = Field(default=None, ge=0, le=100)
    horizons: list[RiskTimelineHorizon]


class EarlyWarningValidationMetric(APIModel):
    signal_code: str
    validation_role: str
    window_direction: str
    window_days: int = Field(gt=0)
    labeled_observations: int = Field(ge=0)
    event_threshold: float = Field(gt=0)
    correlation_with_adverse_excursion: float | None = Field(default=None, ge=-1, le=1)
    unconditional_event_rate: float | None = Field(default=None, ge=0, le=1)
    high_signal_threshold: float = Field(ge=0, le=100)
    high_signal_observations: int = Field(ge=0)
    high_signal_event_rate: float | None = Field(default=None, ge=0, le=1)
    event_rate_lift: float | None = Field(default=None, ge=0)
    mean_adverse_excursion_all: float | None = Field(default=None, ge=0)
    mean_adverse_excursion_high_signal: float | None = Field(default=None, ge=0)


class EarlyWarningValidation(APIModel):
    status: str
    methodology_version: str = "domestic-structural-warning-v0.5.0"
    full_market_observations: int = Field(ge=0)
    proxy_observations: int = Field(ge=0)
    metrics: list[EarlyWarningValidationMetric]
    caveats: list[str]


class DomesticMarketRiskTimeline(APIModel):
    subject_id: str
    subject_name: str = "A股市场"
    snapshot_type: SnapshotType
    start_date: date | None
    end_date: date | None
    computed_at: datetime
    benchmark_security_id: int = Field(gt=0)
    benchmark_exchange: str
    benchmark_symbol: str
    benchmark_name: str
    indices: list[RiskTimelineIndex] = Field(default_factory=list)
    ruleset_version: str
    severity_kind: str = "rule_severity_not_probability"
    points: list[RiskTimelinePoint]
    early_warning_validation: EarlyWarningValidation | None = None
    disclaimer: str = "历史叠加和前视诊断用于淘汰无效规则，不代表预测已经有效，也不构成交易建议。"
