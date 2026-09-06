export type RiskSnapshotType = 'POST_CLOSE';
export type RiskAssessmentStatus = 'VALID' | 'DEGRADED' | 'UNKNOWN' | 'INVALID';
export type RiskLevel = 'LOW' | 'MODERATE' | 'HIGH' | 'CRITICAL' | 'UNKNOWN';
export type EarlyWarningState = 'NORMAL' | 'BUILDUP' | 'FRAGILE' | 'BREAKING' | 'CONTAGION' | 'REPAIR';
export type EarlyWarningLevel = 'NONE' | 'WATCH' | 'WARNING' | 'ALERT' | 'RECOVERY';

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

export interface EarlyWarningAssessment {
  state: EarlyWarningState;
  alert_level: EarlyWarningLevel;
  structural_fragility_score: number;
  structural_level_score: number;
  structural_velocity_score: number;
  fracture_signal_score: number;
  fracture_confirmation_score: number;
  structural_dimensions: RiskComponent[];
  fracture_dimensions: RiskComponent[];
  top_signals: RiskDriver[];
  industry_signals: IndustryRiskSignal[];
  industry_as_of_date: string | null;
  leverage_as_of_date: string | null;
  industry_universe_size: number;
  unavailable_dimensions: string[];
  summary: string;
  state_basis: string;
  business_alert: string;
  methodology_version: string;
  experimental: boolean;
}

export interface IndustryRiskSignal {
  category_id: number;
  code: string;
  index_code: string | null;
  name: string;
  trade_date: string;
  risk_score: number;
  crowding_score: number;
  valuation_score: number | null;
  crowding_weight: number;
  valuation_weight: number;
  crowding_contribution: number;
  valuation_contribution: number | null;
  valuation_status: RiskAssessmentStatus;
  return_20d: number | null;
  relative_return_20d: number | null;
  amount_share_5d: number | null;
  amount_share_percentile: number | null;
  amount_to_252d_median: number | null;
  leadership_persistence_20d: number | null;
  pe: number | null;
  pe_percentile: number | null;
  pb: number | null;
  pb_percentile: number | null;
}

export interface IndustryCategory {
  id: number;
  source: string;
  taxonomy: string;
  market: string;
  code: string;
  index_code: string | null;
  name: string;
  level: 1 | 2 | 3;
  parent_code: string | null;
  parent_name: string | null;
  is_leaf: boolean;
}

export interface IndustryRiskAssessment {
  subject_type: 'industry';
  source: string;
  taxonomy: string;
  market: string;
  level: 1 | 2 | 3;
  parent_code: string | null;
  comparison_scope: string;
  as_of_date: string;
  universe_size: number;
  high_signal_count: number;
  watch_signal_count: number;
  signals: IndustryRiskSignal[];
  business_alert: string;
  methodology_version: string;
  source_table: string;
  experimental: boolean;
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
  industry_methodology_version?: string | null;
  industry_source_table?: string | null;
  industry_as_of_date?: string | null;
  margin_source_table?: string | null;
  margin_as_of_date?: string | null;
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
  early_warning?: EarlyWarningAssessment | null;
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
  index_closes: Record<string, number | null>;
  early_warning_state?: EarlyWarningState | null;
  early_warning_level?: EarlyWarningLevel | null;
  structural_fragility_score?: number | null;
  structural_velocity_score?: number | null;
  fracture_signal_score?: number | null;
  fracture_confirmation_score?: number | null;
  horizons: RiskTimelineHorizon[];
}

export interface RiskTimelineIndex {
  key: string;
  security_id: number | null;
  exchange: string;
  symbol: string;
  name: string;
}

export interface EarlyWarningValidationMetric {
  signal_code: 'STRUCTURAL_FRAGILITY' | 'FRACTURE_SIGNAL' | 'LEGACY_20D_SEVERITY' | string;
  validation_role: 'LEADING' | 'CONFIRMING' | string;
  window_direction: 'FORWARD' | 'TRAILING' | string;
  window_days: number;
  labeled_observations: number;
  event_threshold: number;
  correlation_with_adverse_excursion: number | null;
  unconditional_event_rate: number | null;
  high_signal_threshold: number;
  high_signal_observations: number;
  high_signal_event_rate: number | null;
  event_rate_lift: number | null;
  mean_adverse_excursion_all: number | null;
  mean_adverse_excursion_high_signal: number | null;
}

export interface EarlyWarningValidation {
  status: 'INSUFFICIENT_FULL_MARKET_HISTORY' | 'PRELIMINARY' | 'RESEARCH_READY' | string;
  methodology_version: string;
  full_market_observations: number;
  proxy_observations: number;
  metrics: EarlyWarningValidationMetric[];
  caveats: string[];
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
  indices: RiskTimelineIndex[];
  ruleset_version: string;
  severity_kind: 'rule_severity_not_probability';
  points: RiskTimelinePoint[];
  early_warning_validation?: EarlyWarningValidation | null;
  disclaimer: string;
}
