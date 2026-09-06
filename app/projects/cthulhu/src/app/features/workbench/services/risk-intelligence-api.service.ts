import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { environment } from '../../../../environments/environment';
import {
  DomesticMarketRiskAssessment,
  DomesticMarketRiskTimeline,
  RiskSnapshotType,
} from '../models/risk-intelligence.model';

@Injectable({ providedIn: 'root' })
export class RiskIntelligenceApiService {
  private readonly http = inject(HttpClient);
  private readonly apiBase = environment.aegisApiBase;

  getLatestDomesticMarketAssessment(
    snapshotType: RiskSnapshotType = 'POST_CLOSE',
    asOfDate?: string,
  ): Observable<DomesticMarketRiskAssessment> {
    let params = new HttpParams().set('snapshot_type', snapshotType);
    if (asOfDate) {
      params = params.set('as_of_date', asOfDate);
    }
    return this.http.get<DomesticMarketRiskAssessment>(
      `${this.apiBase}/api/v1/risk/domestic-market/assessments/latest`,
      { params },
    );
  }

  getDomesticMarketRiskTimeline(
    snapshotType: RiskSnapshotType = 'POST_CLOSE',
    endDate?: string,
    lookbackDays = 250,
  ): Observable<DomesticMarketRiskTimeline> {
    let params = new HttpParams()
      .set('snapshot_type', snapshotType)
      .set('lookback_days', lookbackDays);
    if (endDate) {
      params = params.set('end_date', endDate);
    }
    return this.http.get<DomesticMarketRiskTimeline>(
      `${this.apiBase}/api/v1/risk/domestic-market/assessments/timeline`,
      { params },
    );
  }
}
