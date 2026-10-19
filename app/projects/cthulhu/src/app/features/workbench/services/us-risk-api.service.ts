import { HttpClient, HttpContext, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { environment } from '../../../../environments/environment';
import { USChartSeries, USRiskNoticeFeed, USRiskOverview } from '../models/us-risk.model';
import { SKIP_GLOBAL_ERROR_NOTIFICATION } from '../../../core/errors/error-notification.interceptor';

@Injectable({ providedIn: 'root' })
export class USRiskApiService {
  private readonly http = inject(HttpClient);

  getNotices(): Observable<USRiskNoticeFeed> {
    return this.http.get<USRiskNoticeFeed>(environment.aegisApiBase + '/api/v1/risk/us/notices', {
      params: new HttpParams().set('macro_events', 'true').set('policy_events', 'true'),
      context: new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION, true),
    });
  }
  getOverview(): Observable<USRiskOverview> {
    return this.http.get<USRiskOverview>(environment.aegisApiBase + '/api/v1/risk/us/overview', {
      params: new HttpParams().set('macro_events', 'true').set('policy_events', 'true'),
    });
  }
  getSeries(metric: string, frequency: 'daily'|'quote', days: number): Observable<USChartSeries> {
    const params = new HttpParams().set('metric', metric).set('frequency', frequency).set('days', days);
    return this.http.get<USChartSeries>(environment.aegisApiBase + '/api/v1/risk/us/series', {params});
  }
}
