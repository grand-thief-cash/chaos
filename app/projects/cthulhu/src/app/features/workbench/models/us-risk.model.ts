import { UnifiedRiskSignal } from './unified-risk.model';
export interface USObservation {
  observation_id: string;
  metric: string;
  source: string;
  provider_identity: string;
  frequency: 'daily' | 'quote';
  observation_date: string;
  source_at: string | null;
  received_at: string;
  first_seen_at: string;
  value: number;
  unit: string;
  symbol?: string;
  kind?: 'index' | 'etf';
  change_pct?: number | null;
  published_day_change_pp?: number | null;
  declared_delay_minutes?: number;
}
export interface USDailyState {
  state_id: string;
  session: string;
  active: boolean;
  level: number;
  phase: string;
  warmup: boolean;
  quiet_sessions: number;
  close: number;
}
export interface USMarketChannel {
  asset: string;
  quote: USObservation | null;
  daily_state: USDailyState | null;
  quote_daily_pressure: boolean | null;
  quote_acute_pressure?: boolean | null;
  has_current_session_quote: boolean;
  quote_is_same_cash_index: boolean;
}
export interface CPIRelease {
  metric: string;
  event_key: string;
  reference_period: string | null;
  scheduled_at: string;
  actual: number | null;
  previous: number | null;
  pre_release_consensus: number | null;
  published_consensus: number | null;
  actual_available_at?: string | null;
  unit?: string;
  actual_revision_count?: number;
  previous_revision_count?: number;
}
export interface USMacroFactor {
  code: string;
  status: string;
  latest?: USObservation | null;
  change?: {value: number; unit: string; baseline_kind: string; baseline: number | null} | null;
  releases?: CPIRelease[];
  inflation_pace?: CPIInflationPace[];
  movement?: {level:number; direction:'UP'|'DOWN'|'UNCHANGED'; value:number; unit:string} | null;
}
export interface USMacroContext {
  code: string;
  status: string;
  source?: string;
  provider_identity?: string;
  frequency?: 'daily'|'quote';
  weekly: {value:number; unit:string; start_date:string; end_date:string;
    baseline_value:number; current_value:number; basis:string} | null;
}
export interface USNotice {
  notice_id: string;
  event_key: string;
  source_session: string;
  received_at: string;
  asset: string;
  transition: 'OPEN' | 'UPGRADE' | 'RESOLVE' | 'PREPARE' | 'RELEASE' | 'UPDATE';
  kind?: 'INTRADAY'|'CPI_PREPARE'|'CPI_RELEASE'|'CPI_UPDATE'|'MACRO_CHANGE'|'ECON_PREPARE'|'ECON_RELEASE'|'ECON_UPDATE'|'POLICY_RELEASE'|'POLICY_UPDATE';
  metric?: string;
  scheduled_at?: string | null;
  evidence: {level?: number; phase?: string; daily_return_pct?: number; actual?: number | null; pre_release_consensus?: number | null; surprise_pp?: number | null; previous_source_actual?: number | null;
    source_at?:string|null; source_age_seconds?:number; unit?:string; change_value?:number; change_unit?:string; direction?:string; previous?:number|null; previous_source_previous?:number|null; reference_period?:string|null;
    target_lower_percent?:number; target_upper_percent?:number; announced_change_bp?:number; action?:string;
    previous_target_lower_percent?:number; previous_target_upper_percent?:number};
}
export interface USPolicyDecision {
  status:string;
  announced_at:string;
  target_lower_percent:number|null;
  target_upper_percent:number|null;
  announced_change_bp:number|null;
  action:'HIKE'|'CUT'|'HOLD'|null;
  source:string;
  statement_url:string|null;
  first_seen_at:string;
  revision_count:number;
}
export interface CPIInflationPace {
  metric: string;
  end_period: string;
  source: string;
  recent_periods: string[];
  previous_periods: string[];
  recent: {cumulative_pct:number; annualized_pct:number} | null;
  previous: {cumulative_pct:number; annualized_pct:number} | null;
  annualized_change_pp: number | null;
  missing_periods: string[];
}
export interface USRiskOverview {
  risk_signal?: UnifiedRiskSignal;
  as_of: string;
  expected_session: string;
  macro_context_session?: string;
  market_channels: USMarketChannel[];
  macro_factors: USMacroFactor[];
  macro_contexts?: USMacroContext[];
  upcoming_releases: CPIRelease[];
  pending_releases: CPIRelease[];
  notices: USNotice[];
  source_errors: Record<string, string>;
  calendar: {quote_session: string; completed_session: string; stage: string};
  event_worker?: {enabled: boolean; last_success: string | null; errors: Record<string,string>};
  daily_worker: {enabled: boolean; last_success: string | null; errors: Record<string,string>};
  employment?: {status:string; releases:CPIRelease[]; upcoming:CPIRelease[]; history:CPIRelease[]};
  policy?: {status:string; latest:USPolicyDecision|null; history:USPolicyDecision[]};
}

export interface USRiskNoticeFeed {
  risk_signal?: UnifiedRiskSignal;
  as_of: string;
  notices: USNotice[];
  source_errors: Record<string, string>;
}
export interface USChartSeries {
  metric: string;
  frequency: 'daily' | 'quote';
  as_of: string;
  streams: {source: string; provider_identity: string; unit: string;
    points: {date: string; source_at: string | null; value: number; observation_id: string}[]}[];
}
