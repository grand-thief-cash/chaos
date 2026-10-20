import {inject, Injectable} from '@angular/core';
import {HttpClient, HttpContext, HttpParams} from '@angular/common/http';
import {environment} from '../../../environments/environment';
import {SKIP_GLOBAL_ERROR_NOTIFICATION} from '../../core/errors/error-notification.interceptor';

export type RunStatus = 'QUEUED'|'RUNNING'|'SUCCEEDED'|'FAILED'|'CANCELLED'|'EXPIRED';
export interface LetoAttempt {
  id: string; stage: string; selected_model: string; actual_model: string|null;
  provider: string; status: string; error_code: string|null; provider_ms: number|null;
  input_tokens: number|null; output_tokens: number|null; usage_unknown: boolean;
}
export interface LetoRun {
  run_id: string; caller: string; operation: string; status: RunStatus;
  client_reference: string|null; created_at: string; error_code: string|null;
  model_execution: {actual_model?: string; fallback_used?: boolean; format_repaired?: boolean};
  usage: {input_tokens: number|null; output_tokens: number|null; reserved_tokens: number; usage_unknown: boolean};
  timing: {queue_ms: number|null; provider_ms: number; total_ms: number|null};
  attempts: LetoAttempt[];
}
export interface LetoSummary {
  environment: string;
  statuses: {status: RunStatus; count: number}[];
  usage_24h: {caller: string; provider: string; actual_model: string|null; attempts: number;
    input_tokens: number; output_tokens: number; unknown_usage: number; p95_provider_ms: number|null}[];
}
export interface LetoModel {
  name: string; provider: string; model: string; protocol: string; identity: string;
  pdf_direct: boolean; maximum_output_tokens: number;
  credentials: {id: string; concurrency: number; rpm: number; tpm: number; daily_tokens: number}[];
}
export interface LetoCaller {
  name: string; models: string[]; operation_prefixes: string[];
  concurrency: number; queue_limit: number; daily_tokens: number;
}

@Injectable({providedIn: 'root'})
export class LetoApiService {
  private readonly http = inject(HttpClient);
  private readonly base = environment.letoApiBase.replace(/\/$/, '') + '/admin/api';
  private options() { return {context: new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION, true)}; }
  summary() { return this.http.get<LetoSummary>(this.base + '/summary', this.options()); }
  models() { return this.http.get<LetoModel[]>(this.base + '/models', this.options()); }
  callers() { return this.http.get<LetoCaller[]>(this.base + '/callers', this.options()); }
  runs(filters: {caller: string; status: string; client_reference: string}) {
    let params = new HttpParams().set('limit', 100);
    for (const [key, value] of Object.entries(filters)) if (value.trim()) params = params.set(key, value.trim());
    return this.http.get<LetoRun[]>(this.base + '/runs', {...this.options(), params});
  }
  run(id: string) { return this.http.get<LetoRun>(this.base + '/runs/' + encodeURIComponent(id), this.options()); }
  cancel(id: string) { return this.http.post<{status: RunStatus}>(this.base + '/runs/' + encodeURIComponent(id) + '/cancel', {}, this.options()); }
}
