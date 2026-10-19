import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { USRiskApiService } from './us-risk-api.service';
import { SKIP_GLOBAL_ERROR_NOTIFICATION } from '../../../core/errors/error-notification.interceptor';
import { environment } from '../../../../environments/environment';

describe('USRiskApiService',()=>{
  let service:USRiskApiService;let http:HttpTestingController;
  beforeEach(()=>{TestBed.configureTestingModule({providers:[provideHttpClient(),provideHttpClientTesting()]});service=TestBed.inject(USRiskApiService);http=TestBed.inject(HttpTestingController);});
  afterEach(()=>http.verify());
  it('reads actual overview via Aegis without browser writes',()=>{
    service.getOverview().subscribe();const r=http.expectOne(request=>request.url===environment.aegisApiBase+'/api/v1/risk/us/overview');
    expect(r.request.method).toBe('GET');expect(r.request.params.get('macro_events')).toBe('true');expect(r.request.params.get('policy_events')).toBe('true');r.flush({});
  });
  it('uses a lightweight quiet GET for global background notices',()=>{
    service.getNotices().subscribe();const r=http.expectOne(request=>request.url===environment.aegisApiBase+'/api/v1/risk/us/notices');
    expect(r.request.method).toBe('GET');expect(r.request.params.get('macro_events')).toBe('true');expect(r.request.params.get('policy_events')).toBe('true');expect(r.request.context.get(SKIP_GLOBAL_ERROR_NOTIFICATION)).toBeTrue();r.flush({});
  });
  it('keeps metric and quote/daily frequency explicit on trend requests',()=>{
    service.getSeries('BRENT','quote',7).subscribe();
    const r=http.expectOne(request=>request.url===environment.aegisApiBase+'/api/v1/risk/us/series');
    expect(r.request.method).toBe('GET');expect(r.request.params.get('metric')).toBe('BRENT');
    expect(r.request.params.get('frequency')).toBe('quote');expect(r.request.params.get('days')).toBe('7');r.flush({});
  });
});
