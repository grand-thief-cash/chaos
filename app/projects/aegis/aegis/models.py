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


class AssessmentLineage(APIModel):
    engine_version: str
    ruleset_version: str
    input_service: str
    input_access_mode: str
    primary_security_id: int | None = None
    input_security_ids: list[int]
    input_digest: str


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
