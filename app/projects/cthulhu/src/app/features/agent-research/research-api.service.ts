import {inject, Injectable} from '@angular/core';
import {HttpClient, HttpContext} from '@angular/common/http';
import {map} from 'rxjs';
import {environment} from '../../../environments/environment';
import {SKIP_GLOBAL_ERROR_NOTIFICATION} from '../../core/errors/error-notification.interceptor';
import {ResearchPeriod, ResearchPeriodDetail, ResearchReport} from './research.models';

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
}
