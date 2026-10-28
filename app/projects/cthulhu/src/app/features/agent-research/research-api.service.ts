import {inject, Injectable} from '@angular/core';
import {HttpClient, HttpContext} from '@angular/common/http';
import {map} from 'rxjs';
import {environment} from '../../../environments/environment';
import {SKIP_GLOBAL_ERROR_NOTIFICATION} from '../../core/errors/error-notification.interceptor';
import {ResearchPeriod, ResearchPeriodDetail, ResearchReport, ResearchPrompt, ResearchPromptDocument} from './research.models';

@Injectable({providedIn: 'root'})
export class ResearchApiService {
  private readonly http = inject(HttpClient);
  private readonly base = environment.hermesResearchApiBaseUrl.replace(/\/$/, '');
  private readonly options = {context: new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION, true)};
  periods() {
    return this.http.get<{data: {items: ResearchPeriod[]}}>(this.base + '/periods', this.options).pipe(map(response => response.data.items));
  }
  period(period: string) {
    return this.http.get<{data: ResearchPeriodDetail}>(this.base + '/periods/' + encodeURIComponent(period), this.options).pipe(map(response => response.data));
  }
  report(runId: string, topicId: string) {
    return this.http.get<{data: ResearchReport}>(this.base + '/reports/' + encodeURIComponent(runId) + '/' + encodeURIComponent(topicId), this.options).pipe(map(response => response.data));
  }
  prompt(runId: string, topicId: string) {
    return this.http.get<{data: ResearchPrompt}>(this.base + '/reports/' + encodeURIComponent(runId) + '/' + encodeURIComponent(topicId) + '/prompt', this.options).pipe(map(response => {
      const value = response.data;
      let query = value.query;
      // Parse JSON only to recover archived document metadata. Never execute input or fetch current templates.
      if (typeof query === 'string') { try { query = JSON.parse(query); } catch { /* An original plain-text query remains plain text. */ } }
      const embedded = query && typeof query === 'object' ? (query as Record<string, unknown>)['分层提示文件'] : undefined;
      const fallback = (value as Record<string, unknown>)['prompt_documents'];
      const documents = Array.isArray(value.documents) ? value.documents : Array.isArray(embedded) ? embedded : Array.isArray(fallback) ? fallback : [];
      return {...value, documents: documents.filter(item => item && typeof item === 'object') as ResearchPromptDocument[]};
    }));
  }
}
