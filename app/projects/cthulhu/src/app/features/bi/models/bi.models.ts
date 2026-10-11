// Lightweight BI models for the redesigned BI layer.
// cthulhu → artemis /bi/* → phoenixA /api/v2/*

export interface BISecurityItem {
  security_id: number;
  symbol: string;
  asset_type: string;
  market: string;
  exchange: string;
  name: string;
  full_name?: string | null;
  status: string;
  list_date?: string | null;
  delist_date?: string | null;
}

export interface BISecuritiesResponse {
  items: BISecurityItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface BIDatasetEntry {
  source: string;
  dataset: string;
  label_zh: string;
  data_types: string[];
  storage_table: string;
  source_doc: string;
  field_discovery: string;
  query: string;
}

export interface BIDatasetsResponse {
  generated_at: string;
  contract_version: string;
  datasets: BIDatasetEntry[];
}

export interface BIFieldDiscoveryEntry {
  raw_field: string;
  canonical_field: string;
  label_zh: string;
  description: string;
  value_type: string;
  unit: string;
  scale: number | null;
  enum_ref: string;
  storage_location: 'top_level' | 'data_json';
  query_name: string;
  is_metadata: boolean;
  is_core: boolean;
  aliases: string[];
  source_doc: string;
}

export interface BIFieldDiscoveryResponse {
  generated_at: string;
  dataset: string;
  source: string;
  data_type: string;
  contract_version: string;
  fields: BIFieldDiscoveryEntry[];
}

export interface BIEnumResponse {
  generated_at: string;
  enum_name: string;
  values: { code: string; label_zh: string }[];
}

// ─── Per-security coverage ───

export interface BICoverageReportTypeBucket {
  report_type: string;
  row_count: number;
  earliest_period: string;
  latest_period: string;
  latest_ann_date: string;
}

export interface BICoverageDataType {
  data_type: string;
  total_rows: number;
  earliest_period: string;
  latest_period: string;
  latest_ann_date: string;
  by_report_type?: BICoverageReportTypeBucket[];
}

export interface BICoverageDataset {
  dataset: string;
  source: string;
  data_types: BICoverageDataType[];
}

export interface BISecurityCoverageResponse {
  generated_at: string;
  security_id: number;
  symbol: string;
  market: string;
  datasets: BICoverageDataset[];
}

// ─── Raw query ───

export interface BIFieldMeta {
  name: string;
  raw_field: string;
  canonical_field: string;
  label_zh: string;
  value_type: string;
  unit: string;
  scale: number | null;
  enum_ref?: string;
  storage_location: string;
  is_metadata: boolean;
  is_core: boolean;
}

export interface BIRawQueryResponse {
  generated_at: string;
  dataset: string;
  source: string;
  data_type: string;
  rows: Record<string, string | number | null>[];
  fields: BIFieldMeta[];
  total: number;
  page: number;
  page_size: number;
}

// ─── DuPont analysis ───
//
// Structured DuPont decomposition computed by artemis. Amounts are in yuan,
// ratios are 0-1 floats; the page formats them to 亿元 / %.

export type DupontDirection = 'up' | 'down' | 'flat';

export interface BIDupontMetricNode {
  code: string;
  label: string;
  value: number | null;
  prev_value: number | null;
  delta: number | null;
  direction: DupontDirection | null;
  unit: 'ratio' | 'amount_yuan';
  available: boolean;
  note: string | null;
}

export interface BIDupontTreeNode extends BIDupontMetricNode {
  children: BIDupontTreeNode[];
}

export interface BIDriverItem {
  label: string;
  value: number | null;
  prev_value: number | null;
  note: string;
  direction: DupontDirection | null;
  unit: 'ratio' | 'amount_yuan';
}

export interface BIDetailEquation {
  result_label: string;
  result_value: number | null;
  expression: string;
  note: string;
  unit: 'ratio' | 'amount_yuan';
}

export interface BIDetailStackRow {
  label: string;
  raw_field: string;
  value: number | null;
}

export interface BIDetailStack {
  title: string;
  total: number | null;
  accent: string;
  rows: BIDetailStackRow[];
}

export type DupontPeriodKind = 'annual' | 'single_quarter' | 'ytd' | 'ttm';

export interface BIDupontResponse {
  generated_at: string;
  security_id: number;
  symbol: string;
  source: string;
  market: string;
  report_type: string;
  statement_code: string;
  period: string;
  prev_period: string | null;
  security_name: string | null;
  period_kind: DupontPeriodKind;
  target_reporting_period: string;
  extrapolated_full_year: BIDupontResponse | null;
  headline_drivers: BIDriverItem[];
  tree: BIDupontTreeNode;
  nodes: Record<string, BIDupontMetricNode>;
  detail_equations: BIDetailEquation[];
  detail_stacks: BIDetailStack[];
  notes: string[];
}

// ─── Company Quality raw-data pilot ───

export type CompanyQualityConfidence = 'high' | 'medium' | 'low' | 'excluded';

export interface CompanyQualityCache {
  owner: string;
  backend: 'memory' | 'redis' | 'computed' | string;
  ttl_seconds: number;
  ttl_remaining_seconds: number | null;
  generated_at: string | null;
  expires_at: string | null;
  manual_refresh_supported: boolean;
}

export interface CompanyQualityIndustry {
  category_id: number;
  code: string;
  name: string;
  level: number;
  taxonomy: string;
}

export interface CompanyQualityWatchlistItem {
  risk_flags?: string[];
  industry_rank_scope?: 'market' | 'swhy_l2';
  industry_rank_coverage?: { ranked: number; universe: number; coverage: number };
  security_id: number;
  symbol: string;
  name: string;
  exchange: string;
  industry: CompanyQualityIndustry | null;
  as_of_period: string | null;
  pilot_score: number | null;
  company_score: number | null;
  score_status?: 'published' | 'withheld';
  score_unpublished_reasons?: string[];
  core_exclusion_reasons?: string[];
  valid_metric_count?: number;
  metric_count?: number;
  missing_metrics?: { code: string; label: string; weight: number; reason_code: string }[];
  industry_percentile: number | null;
  pilot_band: string;
  coverage: number;
  confidence: CompanyQualityConfidence;
  eligible_for_pilot_watchlist: boolean;
  exclusion_reasons: string[];
  warnings: string[];
}

export interface CompanyQualityWatchlistResponse {
  scoring_window?: { start_period: string; end_period: string; annual_points: number; growth_years: number };
  ranking_coverage?: { universe: number; ranked: number; scope: string; industries: Array<{ category_id: number | null; name: string; universe: number; ranked: number; coverage: number }> };
  generated_at: string;
  as_of_period: string | null;
  version: string;
  status: 'pilot' | 'financial_v1';
  environment: string;
  financial_source: string;
  read_only: boolean;
  official_company_score_published: boolean;
  items: CompanyQualityWatchlistItem[];
  total: number;
  limit: number;
  offset: number;
  summary: {
    scored: number;
    pilot_95_plus: number;
    published?: number;
    average_score: number | null;
    industries: number;
  };
  cache: CompanyQualityCache;
  boundaries: string[];
}

export interface CompanyQualityIndustryOption extends CompanyQualityIndustry {
  company_count: number;
  scored_count: number;
  average_score: number | null;
  max_score: number | null;
}

export interface CompanyQualityIndustriesResponse {
  generated_at: string;
  as_of_period: string | null;
  items: CompanyQualityIndustryOption[];
  cache: CompanyQualityCache;
}

export interface CompanyQualityMetric {
  role?: 'scored' | 'evidence_only';
  code: string;
  label: string;
  module: string;
  weight: number;
  unit: 'ratio' | 'multiple';
  status: 'valid' | 'missing' | 'invalid' | 'risk';
  reason_code: string | null;
  raw_value: number | null;
  absolute_score: number | null;
  relative_score: number | null;
  metric_score: number | null;
  contribution: number | null;
  comparison?: {
    basis: 'raw_value' | 'absolute_score';
    unit: 'ratio' | 'multiple' | 'score';
    value: number;
    winsorized_value: number;
    winsor_lower: number;
    winsor_upper: number;
  };
  peer: {
    scope: 'market' | 'swhy_l2';
    category_id: number | null;
    sample_size: number;
    fallback: boolean;
  } | null;
  source_fields?: string[];
  reporting_periods?: string[];
  source_max_available_at?: string | null;
  calculation_flags?: string[];
  data_gaps?: Array<{
    affected_period: string;
    source_period: string;
    role: string;
    statement_type: string;
    statement_code: string | null;
    field: string;
    raw_value: unknown;
    reason_code: string;
    source_available_at: string | null;
  }>;
  evidence?: {
    method: string;
    status: string;
    reason_code: string | null;
    annual: Array<{period: string; weighted_shares_bonus_restated: number; reconstructed_adjusted_eps: number}>;
    bonus_events: Array<{ex_date: string; shares_per_share: number}>;
    limitation?: string;
  };
}

export interface CompanyQualityModule {
  code: string;
  label: string;
  final_weight: number;
  pilot_metric_weight: number;
  score: number | null;
  status: 'pilot' | 'computed' | 'pending';
  coverage?: number;
}

export interface CompanyQualityTrendPoint {
  period: string;
  revenue: number | null;
  adjusted_net_profit: number | null;
  operating_cashflow: number | null;
  roic: number | null;
  adjusted_roe: number | null;
  revenue_yoy: number | null;
  adjusted_net_profit_yoy: number | null;
  operating_cashflow_yoy: number | null;
  current_ratio: number | null;
  liabilities_to_assets: number | null;
  cash_to_short_debt: number | null;
}

export interface CompanyQualityYoyValue {
  current: number;
  previous: number;
  delta: number;
  growth: number | null;
}

export interface CompanyQualityCurrentPulse {
  latest_period: string;
  report_type: string;
  report_type_label: string;
  status: 'improving' | 'stable' | 'weakening';
  ttm: {
    revenue: number | null;
    adjusted_net_profit: number | null;
    operating_cashflow: number | null;
    roic: number | null;
    adjusted_roe: number | null;
  };
  ytd_yoy: {
    revenue: CompanyQualityYoyValue | null;
    adjusted_net_profit: CompanyQualityYoyValue | null;
    operating_cashflow: CompanyQualityYoyValue | null;
  };
  method: string;
}

export interface CompanyQualityQuarterlyTrendPoint {
  period: string;
  report_type: string;
  revenue_ytd: number | null;
  adjusted_net_profit_ytd: number | null;
  operating_cashflow_ytd: number | null;
  revenue_yoy: number | null;
  adjusted_net_profit_yoy: number | null;
}

export interface CompanyQualityOperatingTrendPoint {
  period: string;
  label?: string;
  revenue: number | null;
  adjusted_net_profit: number | null;
  operating_cashflow: number | null;
  revenue_yoy: number | null;
  adjusted_net_profit_yoy: number | null;
  operating_cashflow_yoy: number | null;
  gross_margin?: number | null;
  adjusted_net_margin?: number | null;
  roic?: number | null;
  adjusted_roe?: number | null;
  derivation?: string;
  source_periods?: string[];
  source_max_available_at?: string | null;
  missing_fields?: string[];
}

export interface CompanyQualityTrendViews {
  annual: CompanyQualityOperatingTrendPoint[];
  half_yearly: CompanyQualityOperatingTrendPoint[];
  quarterly: CompanyQualityOperatingTrendPoint[];
  ttm: CompanyQualityOperatingTrendPoint[];
  metadata: { history_start: string | null; history_end: string | null; score_window_years: number };
  growth_horizons: { years: number; start_period: string | null; end_period: string | null;
    revenue_cagr: number | null; adjusted_profit_cagr: number | null }[];
}

export interface CompanyQualityOperatingSignal {
  code: string;
  label: string;
  tone: 'positive' | 'neutral' | 'negative';
  evidence: Record<string, unknown>;
}

export interface CompanyQualityOperatingAnalysis {
  scope: 'company_operations_only';
  assessment: 'improving' | 'mixed' | 'weakening';
  latest_period: string | null;
  growth_direction: 'accelerating' | 'stable' | 'decelerating' | 'insufficient_data';
  facts: Record<string, number | null>;
  signals: CompanyQualityOperatingSignal[];
  limitations: string[];
}

export interface CompanyQualityAIReviewResponse {
  provider: string;
  requested_model: string;
  routed_model: string;
  anonymous_input: true;
  evidence_version: string;
  as_of_period: string | null;
  latest_period: string | null;
  review: Record<string, unknown>;
}

export interface CompanyQualityDetail extends CompanyQualityWatchlistItem {
  evidence_contract_version?: string;
  score_method?: Record<string, string>;
  scoring_window?: CompanyQualityWatchlistResponse['scoring_window'];
  risk_flags?: string[];
  supplemental_metrics?: Record<string, CompanyQualityMetric>;
  report_revision_warnings?: Array<{
    statement_type: string;
    period: string;
    reason_code: string;
    missing_fields: string[];
    retained_statement_code: string;
    retained_available_at: string | null;
    adjusted_available_at: string | null;
  }>;
  market: string;
  annual_periods: string[];
  metrics: Record<string, CompanyQualityMetric>;
  modules: CompanyQualityModule[];
  trend: CompanyQualityTrendPoint[];
  current_pulse: CompanyQualityCurrentPulse | null;
  quarterly_trend: CompanyQualityQuarterlyTrendPoint[];
  trend_views?: CompanyQualityTrendViews;
  elite_95_eligible?: boolean;
  operating_analysis: CompanyQualityOperatingAnalysis;
  cache: CompanyQualityCache;
  generated_at: string;
  version: string;
  status: 'pilot' | 'financial_v1';
  environment: string;
  financial_source: string;
  read_only: boolean;
  official_company_score_published: boolean;
  boundaries: string[];
}
