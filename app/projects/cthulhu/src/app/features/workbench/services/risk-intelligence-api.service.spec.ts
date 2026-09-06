import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { environment } from '../../../../environments/environment';
import { RiskIntelligenceApiService } from './risk-intelligence-api.service';

describe('RiskIntelligenceApiService', () => {
  let service: RiskIntelligenceApiService;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    service = TestBed.inject(RiskIntelligenceApiService);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('queries Aegis with an explicit post-close snapshot and optional upper date', () => {
    service.getLatestDomesticMarketAssessment('POST_CLOSE', '2026-09-02').subscribe();

    const request = http.expectOne((candidate) =>
      candidate.url === `${environment.aegisApiBase}/api/v1/risk/domestic-market/assessments/latest`,
    );
    expect(request.request.method).toBe('GET');
    expect(request.request.params.get('snapshot_type')).toBe('POST_CLOSE');
    expect(request.request.params.get('as_of_date')).toBe('2026-09-02');
    request.flush({});
  });

  it('queries the bounded risk timeline without issuing per-date requests', () => {
    service.getDomesticMarketRiskTimeline('POST_CLOSE', '2026-09-04', 250).subscribe();

    const request = http.expectOne((candidate) =>
      candidate.url === `${environment.aegisApiBase}/api/v1/risk/domestic-market/assessments/timeline`,
    );
    expect(request.request.method).toBe('GET');
    expect(request.request.params.get('snapshot_type')).toBe('POST_CLOSE');
    expect(request.request.params.get('end_date')).toBe('2026-09-04');
    expect(request.request.params.get('lookback_days')).toBe('250');
    request.flush({});
  });

  it('queries a bounded level-three sibling risk scope', () => {
    service.getLatestIndustryAssessment(3, '270200', '2026-09-03').subscribe();

    const request = http.expectOne((candidate) =>
      candidate.url === `${environment.aegisApiBase}/api/v1/risk/industries/assessments/latest`,
    );
    expect(request.request.method).toBe('GET');
    expect(request.request.params.get('level')).toBe('3');
    expect(request.request.params.get('parent_code')).toBe('270200');
    expect(request.request.params.get('as_of_date')).toBe('2026-09-03');
    request.flush({});
  });

  it('searches the complete Shenwan hierarchy through Aegis', () => {
    service.searchIndustryCategories('PCB').subscribe();

    const request = http.expectOne((candidate) =>
      candidate.url === `${environment.aegisApiBase}/api/v1/risk/industries/categories/search`,
    );
    expect(request.request.method).toBe('GET');
    expect(request.request.params.get('query')).toBe('PCB');
    request.flush([]);
  });

  it('lists one bounded Shenwan hierarchy level for manual navigation', () => {
    service.listIndustryCategories(3, '270200').subscribe();

    const request = http.expectOne((candidate) =>
      candidate.url === `${environment.aegisApiBase}/api/v1/risk/industries/categories`,
    );
    expect(request.request.method).toBe('GET');
    expect(request.request.params.get('level')).toBe('3');
    expect(request.request.params.get('parent_code')).toBe('270200');
    request.flush([]);
  });
});
