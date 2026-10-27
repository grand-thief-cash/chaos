import {provideHttpClient} from '@angular/common/http';
import {HttpTestingController, provideHttpClientTesting} from '@angular/common/http/testing';
import {TestBed} from '@angular/core/testing';
import {ResearchApiService} from './research-api.service';
import {environment} from '../../../environments/environment';
import {SKIP_GLOBAL_ERROR_NOTIFICATION} from '../../core/errors/error-notification.interceptor';

describe('ResearchApiService', () => {
  let service: ResearchApiService;
  let http: HttpTestingController;
  beforeEach(() => {TestBed.configureTestingModule({providers: [provideHttpClient(), provideHttpClientTesting()]}); service = TestBed.inject(ResearchApiService); http = TestBed.inject(HttpTestingController);});
  afterEach(() => http.verify());
  it('unwraps period catalogs using only quiet same-origin GET requests without credentials', () => {
    let result: unknown;
    service.periods().subscribe(value => result = value);
    const request = http.expectOne(environment.hermesResearchApiBaseUrl + '/periods');
    expect(request.request.method).toBe('GET');
    expect(request.request.headers.has('Authorization')).toBeFalse();
    expect(request.request.context.get(SKIP_GLOBAL_ERROR_NOTIFICATION)).toBeTrue();
    request.flush({data: {items: [{period: '2026-W43', completed: 2, total: 7}]}});
    expect(result).toEqual([{period: '2026-W43', completed: 2, total: 7}]);
  });
  it('encodes report identifiers and unwraps the report envelope', () => {
    let result: unknown;
    service.report('run/one', 'company?a').subscribe(value => result = value);
    const request = http.expectOne(environment.hermesResearchApiBaseUrl + '/reports/run%2Fone/company%3Fa');
    expect(request.request.method).toBe('GET');
    request.flush({data: {title: '牧原周期研究', report: {'机会评估': '等待新证据'}}});
    expect(result).toEqual({title: '牧原周期研究', report: {'机会评估': '等待新证据'}});
  });
  it('loads a period independently of published reports', () => {
    service.period('2026-W43').subscribe(value => expect(value.reports[0].status).toBe('failed'));
    const request = http.expectOne(environment.hermesResearchApiBaseUrl + '/periods/2026-W43');
    expect(request.request.method).toBe('GET');
    request.flush({data: {period: '2026-W43', reports: [{status: 'failed', error: '超时'}]}});
  });
});
