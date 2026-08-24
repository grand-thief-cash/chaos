import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { environment } from '../../../../environments/environment';

export interface ApiResponse<T> { data: T; }

export interface MacroSeries {
  series_id: number;
  series_code: string;
  name_zh: string;
  category: string;
  country_code: string;
  unit: string;
  enabled: boolean;
}

export interface IndustrySeries {
  series_id: number;
  series_code: string;
  industry_code: string;
  name_zh: string;
  country_code: string;
  metric_type: string;
  unit: string;
  enabled: boolean;
}

export interface CommoditySpotSeries {
  spot_id: number;
  spot_code: string;
  commodity_code: string;
  name_zh: string;
  market_code: string;
  currency: string;
  unit: string;
  enabled: boolean;
}

export interface SecurityIdentity {
  security_id: number;
  symbol: string;
  name: string;
  exchange: string;
  asset_type: string;
  market: string;
}

export interface RawObservation {
  security_id?: number;
  series_id?: number;
  spot_id?: number;
  observation_date?: string;
  quote_date?: string;
  trade_date?: string;
  source?: number | string;
  value?: number;
  price?: number;
  open?: number;
  high?: number;
  low?: number;
  close?: number;
  volume?: number;
  preclose?: number;
  pct_chg?: number;
  extra_json?: Record<string, unknown>;
}

export interface OpportunityChange {
  reference_date: string;
  reference_value: number;
  absolute_change: number;
  percent_change: number | null;
  direction: 'up' | 'down' | 'flat';
}

export interface OpportunityChangeSummary {
  domain: 'macro' | 'industry' | 'spot' | 'futures' | 'capex';
  identity_id: number;
  source: string;
  name: string;
  code: string;
  unit: string;
  change_type?: 'percentage_point' | 'absolute' | 'percent';
  coverage: {
    row_count: number;
    first_date: string | null;
    latest_date: string | null;
    freshness_days: number | null;
    freshness_status?: 'current' | 'stale' | 'empty';
  };
  latest: {
    date: string;
    value: number;
    start?: string;
    end?: string;
    duration_days?: number;
    period_kind?: 'ytd' | 'fy';
    period_label?: string;
    fiscal_period?: string;
    fiscal_year?: number | null;
    form?: string;
    filed?: string;
    tag?: string;
    accn?: string;
  } | null;
  direction: 'up' | 'down' | 'flat' | 'unknown';
  primary_period: 'previous' | '1m' | '3m' | '12m' | null;
  changes: Record<'previous' | '1m' | '3m' | '12m', OpportunityChange | null>;
  comparison_status?: 'aligned' | 'unavailable';
  comparison_reason?: string;
  note: string;
}

export type IndustryIndicatorPhase = 'leading' | 'coincident' | 'lagging';
export type IndustryIndicatorAvailability = 'direct' | 'proxy' | 'missing';
export type IndustryCausalEvidenceStatus = 'observed' | 'proxy' | 'missing';

export interface IndustryCausalChainNode {
  stage: number;
  title: string;
  logic: string;
  evidence_codes: string[];
  evidence_status: IndustryCausalEvidenceStatus;
}

export interface IndustryCardIndicator {
  code: string;
  name: string;
  phase: IndustryIndicatorPhase;
  availability: IndustryIndicatorAvailability;
  source: string;
  description: string;
  preferred_period?: 'previous' | '1m' | '3m' | '12m';
  max_freshness_days?: number;
  limitation?: string;
  next_action?: string;
  runtime_status: 'ready' | 'stale' | 'empty' | 'error' | 'missing';
  runtime_error?: string;
  summaries: OpportunityChangeSummary[];
}

export interface OpportunityIndustryCard {
  industry_code: 'pcb' | 'memory';
  name: string;
  thesis: string;
  validation_rule?: string;
  causal_chain?: IndustryCausalChainNode[];
  capability: Record<IndustryIndicatorAvailability, number>;
  indicator_count: number;
  indicators: IndustryCardIndicator[];
}

export interface OpportunityIndustryCardsPayload {
  generated_at: string;
  cards: OpportunityIndustryCard[];
}

@Injectable({ providedIn: 'root' })
export class OpportunityDiscoveryApiService {
  private readonly http = inject(HttpClient);
  private readonly base = environment.phoenixAApiBase;
  private readonly artemisBase = environment.artemisApiBase;

  listMacroSeries(): Observable<ApiResponse<MacroSeries[]>> {
    return this.http.get<ApiResponse<MacroSeries[]>>(`${this.base}/api/v2/macro-series`);
  }

  listIndustrySeries(): Observable<ApiResponse<IndustrySeries[]>> {
    return this.http.get<ApiResponse<IndustrySeries[]>>(`${this.base}/api/v2/industry-series`);
  }

  listCommoditySpots(): Observable<ApiResponse<CommoditySpotSeries[]>> {
    return this.http.get<ApiResponse<CommoditySpotSeries[]>>(`${this.base}/api/v2/commodity-spot-series`);
  }

  listSecurities(assetType: string, market: string, symbols: string[] = []): Observable<ApiResponse<SecurityIdentity[]>> {
    let params = new HttpParams()
      .set('asset_type', assetType)
      .set('market', market)
      .set('limit', '20000');
    if (symbols.length) params = params.set('symbol_list', symbols.join(','));
    return this.http.get<ApiResponse<SecurityIdentity[]>>(`${this.base}/api/v2/securities`, { params });
  }

  queryMacro(source: string, seriesId: number, startDate: string, endDate: string): Observable<ApiResponse<RawObservation[]>> {
    return this.queryDomain(`/api/v2/macro-indicators/${source}`, 'series_ids', seriesId, startDate, endDate);
  }

  queryIndustry(source: string, seriesId: number, startDate: string, endDate: string): Observable<ApiResponse<RawObservation[]>> {
    return this.queryDomain(`/api/v2/industry-indicators/${source}`, 'series_ids', seriesId, startDate, endDate);
  }

  queryCommodity(source: string, spotId: number, startDate: string, endDate: string): Observable<ApiResponse<RawObservation[]>> {
    return this.queryDomain(`/api/v2/commodity-spots/${source}`, 'spot_ids', spotId, startDate, endDate);
  }

  queryFutures(securityId: number, startDate: string, endDate: string): Observable<ApiResponse<RawObservation[]>> {
    const params = new HttpParams()
      .set('security_id', securityId)
      .set('start_date', startDate)
      .set('end_date', endDate)
      .set('period', 'daily')
      .set('adjust', 'nf')
      .set('limit', '5000');
    return this.http.get<ApiResponse<RawObservation[]>>(`${this.base}/api/v2/bars/futures/zh`, { params });
  }

  queryCapex(securityId: number, startDate: string, endDate: string): Observable<any> {
    const params = new HttpParams()
      .set('security_id', securityId)
      .set('period_start', startDate)
      .set('period_end', endDate)
      .set('page', '1')
      .set('page_size', '500');
    return this.http.get(`${this.base}/api/v2/financial/sec/cashflow`, { params });
  }

  queryChange(
    domain: OpportunityChangeSummary['domain'],
    identityId: number,
    source: string,
    startDate: string,
    endDate: string,
  ): Observable<ApiResponse<OpportunityChangeSummary>> {
    const params = new HttpParams()
      .set('domain', domain)
      .set('identity_id', identityId)
      .set('source', source)
      .set('start_date', startDate)
      .set('end_date', endDate);
    return this.http.get<ApiResponse<OpportunityChangeSummary>>(
      `${this.artemisBase}/workbench/opportunity-discovery/change`,
      { params },
    );
  }

  queryIndustryCards(
    startDate: string,
    endDate: string,
  ): Observable<ApiResponse<OpportunityIndustryCardsPayload>> {
    const params = new HttpParams()
      .set('start_date', startDate)
      .set('end_date', endDate);
    return this.http.get<ApiResponse<OpportunityIndustryCardsPayload>>(
      `${this.artemisBase}/workbench/opportunity-discovery/industry-cards`,
      { params },
    );
  }

  private queryDomain(path: string, idParam: string, id: number, startDate: string, endDate: string): Observable<ApiResponse<RawObservation[]>> {
    const params = new HttpParams()
      .set(idParam, id)
      .set('start_date', startDate)
      .set('end_date', endDate)
      .set('limit', '5000');
    return this.http.get<ApiResponse<RawObservation[]>>(`${this.base}${path}`, { params });
  }
}
