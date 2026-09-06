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
    data_quality: DataQuality
    lineage: AssessmentLineage
    disclaimer: str = "风险规则严重度不是收益预测、买卖建议或仓位建议。"


class RiskTimelineHorizon(APIModel):
    horizon: str
    severity_score: float | None = Field(default=None, ge=0, le=100)
    risk_level: RiskLevel
    component_scores: dict[str, float]
    component_contributions: dict[str, float]


class RiskTimelinePoint(APIModel):
    trade_date: date
    status: AssessmentStatus
    breadth_scope: str
    confidence_score: float = Field(ge=0, le=100)
    quality_reason_codes: list[str]
    benchmark_close: float = Field(gt=0)
    benchmark_normalized: float = Field(gt=0)
    benchmark_drawdown: float = Field(le=0)
    horizons: list[RiskTimelineHorizon]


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
    ruleset_version: str
    severity_kind: str = "rule_severity_not_probability"
    points: list[RiskTimelinePoint]
    disclaimer: str = "历史叠加图用于解释风险规则与市场状态的关系，不代表预测有效性或交易建议。"
