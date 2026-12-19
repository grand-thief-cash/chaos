import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed, fakeAsync, tick } from '@angular/core/testing';
import { USRiskApiService } from './us-risk-api.service';
import { SKIP_GLOBAL_ERROR_NOTIFICATION } from '../../../core/errors/error-notification.interceptor';
import { environment } from '../../../../environments/environment';

describe('USRiskApiService',()=>{
  let service:USRiskApiService;let http:HttpTestingController;
  beforeEach(()=>{TestBed.configureTestingModule({providers:[provideHttpClient(),provideHttpClientTesting()]});service=TestBed.inject(USRiskApiService);http=TestBed.inject(HttpTestingController);});
  afterEach(()=>http.verify());
  it('manual update triggers collectors and waits for their completion',fakeAsync(()=>{
    let done=false;service.refreshInputs().subscribe(()=>done=true);
    http.expectOne(environment.cronjobApiBase+'/tasks?limit=200').flush({items:[{id:59,name:'us_risk_quotes_once'},{id:63,name:'us_risk_daily_history'}]});
    http.expectOne(environment.cronjobApiBase+'/tasks/59/trigger').flush({run_id:1});
    http.expectOne(environment.cronjobApiBase+'/tasks/63/trigger').flush({run_id:2});tick(0);
    http.expectOne(environment.cronjobApiBase+'/runs/1').flush({status:'RUNNING'});
    http.expectOne(environment.cronjobApiBase+'/runs/2').flush({status:'SUCCESS'});expect(done).toBeFalse();tick(2000);
    http.expectOne(environment.cronjobApiBase+'/runs/1').flush({status:'SUCCESS'});
    http.expectOne(environment.cronjobApiBase+'/runs/2').flush({status:'SUCCESS'});expect(done).toBeTrue();
  }));

  it('reads actual overview via Aegis without browser writes',()=>{
    service.getOverview().subscribe();const r=http.expectOne(request=>request.url===environment.aegisApiBase+'/api/v1/risk/us/overview');
    expect(r.request.method).toBe('GET');expect(r.request.params.get('macro_events')).toBe('true');expect(r.request.params.get('policy_events')).toBe('true');expect(r.request.params.get('risk_signal')).toBe('true');
    expect(r.request.params.get('macro_context')).toBe('true');r.flush({});
  });
  it('uses a lightweight quiet GET for global background notices',()=>{
    service.getNotices().subscribe();const r=http.expectOne(request=>request.url===environment.aegisApiBase+'/api/v1/risk/us/notices');
    expect(r.request.method).toBe('GET');expect(r.request.params.get('macro_events')).toBe('true');expect(r.request.params.get('policy_events')).toBe('true');expect(r.request.context.get(SKIP_GLOBAL_ERROR_NOTIFICATION)).toBeTrue();
    expect(r.request.params.has('macro_context')).toBeFalse();r.flush({});
  });
  it('keeps metric and quote/daily frequency explicit on trend requests',()=>{
    service.getSeries('BRENT','quote',7).subscribe();
    const r=http.expectOne(request=>request.url===environment.aegisApiBase+'/api/v1/risk/us/series');
    expect(r.request.method).toBe('GET');expect(r.request.params.get('metric')).toBe('BRENT');
    expect(r.request.params.get('frequency')).toBe('quote');expect(r.request.params.get('days')).toBe('7');r.flush({});
  });
});
