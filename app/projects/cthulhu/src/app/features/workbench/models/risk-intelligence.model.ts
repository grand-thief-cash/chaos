export type RiskSnapshotType = 'POST_CLOSE';
export type RiskAssessmentStatus = 'VALID' | 'DEGRADED' | 'UNKNOWN' | 'INVALID';
export type RiskLevel = 'LOW' | 'MODERATE' | 'HIGH' | 'CRITICAL' | 'UNKNOWN';

export interface RiskComponent {
  code: string;
  label: string;
  score: number;
  weight: number;
  contribution: number;
  status: RiskAssessmentStatus;
  summary: string;
  metrics: Record<string, number | string | null>;
}

export interface RiskDriver {
  feature_code: string;
  label: string;
  dimension: string;
  direction: 'UP_RISK' | 'DOWN_RISK';
  observed_value: number | string | null;
  threshold: number | string | null;
  contribution: number;
  description: string;
}

export interface RiskHorizonAssessment {
  horizon: '1d' | '5d' | '20d' | '60d';
  horizon_trading_days: number;
  status: RiskAssessmentStatus;
  risk_level: RiskLevel;
  severity_score: number | null;
  severity_kind: 'rule_severity_not_probability';
  components: RiskComponent[];
  top_drivers: RiskDriver[];
}

export interface RiskIndexCoverage {
  security_id: number | null;
  exchange: string;
  symbol: string;
  name: string;
  observations: number;
  first_date: string | null;
  last_date: string | null;
  current_on_assessment_date: boolean;
  usable: boolean;
}

export interface RiskDataQuality {
  status: RiskAssessmentStatus;
  confidence_score: number;
  expected_index_count: number;
  resolved_index_count: number;
  usable_index_count: number;
  breadth_scope: 'CORE_INDEX_PROXY' | 'FULL_SH_SZ_STOCK_UNIVERSE' | 'FULL_SECURITY_UNIVERSE';
  minimum_observations: number;
  index_coverage: RiskIndexCoverage[];
  stale_or_missing_indices: string[];
  insufficient_history_indices: string[];
  reason_codes: string[];
  breadth_as_of_date?: string | null;
  breadth_expected_security_count?: number;
  breadth_observed_security_count?: number;
  breadth_coverage_ratio?: number | null;
  breadth_methodology_version?: string | null;
  breadth_warnings?: string[];
  alignment_applied?: boolean;
  calculation_date?: string | null;
  primary_index_latest_date?: string | null;
  core_indices_common_latest_date?: string | null;
  breadth_source_latest_date?: string | null;
  alignment_note?: string | null;
}

export interface RiskAssessmentLineage {
  engine_version: string;
  ruleset_version: string;
  input_service: string;
  input_access_mode: 'READ_ONLY_GET';
  primary_security_id: number | null;
  input_security_ids: number[];
  input_digest: string;
  breadth_methodology_version?: string | null;
  breadth_source_table?: string | null;
}

export interface DomesticMarketRiskAssessment {
  assessment_id: string;
  subject_type: 'market';
  subject_id: string;
  subject_name: string;
  snapshot_type: RiskSnapshotType;
  as_of_date: string | null;
  as_of_time: string | null;
  data_cutoff_time: string | null;
  computed_at: string;
  status: RiskAssessmentStatus;
  risk_level: RiskLevel;
  severity_score: number | null;
  severity_kind: 'rule_severity_not_probability';
  horizons: RiskHorizonAssessment[];
  data_quality: RiskDataQuality;
  lineage: RiskAssessmentLineage;
  disclaimer: string;
}

export interface RiskTimelineHorizon {
  horizon: '1d' | '5d' | '20d' | '60d';
  severity_score: number | null;
  risk_level: RiskLevel;
  component_scores: Record<string, number>;
  component_contributions: Record<string, number>;
}

export interface RiskTimelinePoint {
  trade_date: string;
  status: RiskAssessmentStatus;
  breadth_scope: string;
  confidence_score: number;
  quality_reason_codes: string[];
  benchmark_close: number;
  benchmark_normalized: number;
  benchmark_drawdown: number;
  horizons: RiskTimelineHorizon[];
}

export interface DomesticMarketRiskTimeline {
  subject_id: string;
  subject_name: string;
  snapshot_type: RiskSnapshotType;
  start_date: string | null;
  end_date: string | null;
  computed_at: string;
  benchmark_security_id: number;
  benchmark_exchange: string;
  benchmark_symbol: string;
  benchmark_name: string;
  ruleset_version: string;
  severity_kind: 'rule_severity_not_probability';
  points: RiskTimelinePoint[];
  disclaimer: string;
}
