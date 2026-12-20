import {provideHttpClient} from '@angular/common/http';
import {HttpTestingController, provideHttpClientTesting} from '@angular/common/http/testing';
import {TestBed} from '@angular/core/testing';
import {USMarketPage} from './us-market.page';

describe('US research availability', () => {
  function setup() {
    TestBed.configureTestingModule({imports:[USMarketPage],providers:[provideHttpClient(),provideHttpClientTesting()]});
    const fixture = TestBed.createComponent(USMarketPage);
    const http = TestBed.inject(HttpTestingController);
    fixture.detectChanges();
    const request = (size:number) => http.expectOne(r => r.url.endsWith('/research/us/capabilities') &&
      r.method === 'GET' && r.params.get('days') === String(size));
    const root:HTMLElement = fixture.nativeElement;
    const day = {session:'2026-11-27',close:'2026-11-27T13:00:00-05:00',preliminary:'2026-11-27T13:30:00-05:00',
      quote:{status:'ON_TIME',available_at:'2026-11-27T18:21:37Z'},spx:{status:'LATE'},vix:{status:'RATE_LIMITED'},
      quote_matches_first_daily:false};
    const stat = {due:2,on_time:1,late:1};
    const data = {as_of:'2026-11-28T01:40:00Z',sessions:[day,{...day,session:'2026-11-25',quote_matches_first_daily:null}],
      summary:{quote:stat,spx:stat,vix:{...stat,on_time:null}},errors:{vix:'RATE_LIMITED'},etf_pool:['RSP']};
    return {fixture,http,root,request,data};
  }

  it('checks raw ETF bars on demand and distinguishes an empty result from a failed source',()=>{
    const {fixture,http,root,request,data}=setup();
    request(20).flush(data);fixture.detectChanges();
    http.expectOne(r=>r.params.get('edition')==='latest').flush({}, {status:503,statusText:'offline'});
    root.querySelector<HTMLButtonElement>('.inventory')!.click();
    http.expectOne(r=>r.url.endsWith('/etf-inventory')).flush({session:'2026-11-27',window:234,
      rows:[{symbol:'SPY',status:'EMPTY',count:0},{symbol:'RSP',status:'UNAVAILABLE'}]});
    fixture.detectChanges();
    expect(root.textContent).toContain('无日线');
    expect(root.textContent).toContain('来源异常');
    http.verify();
  });

  it('switches cutoffs without retaining stale prices or using a quote as a close',()=>{
    const {fixture,http,root,request,data}=setup();
    request(20).flush(data);fixture.detectChanges();
    const first=http.expectOne(r=>r.params.get('edition')==='latest');
    root.querySelector<HTMLButtonElement>('app-us-price button')!.click();
    expect(first.cancelled).toBeTrue();
    const early=http.expectOne(r=>r.params.get('edition')==='preliminary');
    expect(early.request.params.get('session')).toBe('2026-11-27');
    expect(early.request.url).toContain('/research/us/snapshot');
    early.flush({captured:'2026-11-27T18:31Z',sha256:'fixture',report:{history:[],quote:{value:123},price:{trends:[],count:0,r1:null,r20:null,previous_r20:null,
      delta_pp:null,r60:null,d63:null,h10:null,l10:null},errors:{},changes:[]}});
    fixture.detectChanges();
    expect(root.textContent).toContain('123.00');
    expect(root.textContent).toContain('暂无可用日线');
    http.verify();
  });

  it('shows both clocks, partial sources and discrepancies without converting failure into zero',()=>{
    const {fixture,http,root,request,data}=setup();
    request(20).flush(data);fixture.detectChanges();
    expect(root.textContent).toContain('限流');
    expect(root.textContent).toContain('13:30 初报');
    expect(root.textContent).toContain('北京 11-28 02:21:37');
    expect(root.textContent).toContain('不一致，需复核');
    root.querySelector<HTMLButtonElement>('button[aria-label="2026-11-25"]')!.click();
    fixture.detectChanges();
    expect(root.textContent).toContain('证据不足');
    http.match(r=>r.url.endsWith('/research/us/report')).filter(r=>!r.cancelled)
      .forEach(r=>r.flush({}, {status:503,statusText:'offline'}));
    http.verify();
  });

  it('preserves a stale read on refresh failure and changes windows without mixing data',()=>{
    const {fixture,http,root,request,data}=setup();
    request(20).flush(data);fixture.detectChanges();
    root.querySelector<HTMLButtonElement>('.refresh')!.click();
    request(20).flush({}, {status:503,statusText:'offline'});fixture.detectChanges();
    expect(root.textContent).toContain('仍显示上次检查结果');
    expect(root.textContent).toContain('2026-11-27');
    root.querySelector<HTMLButtonElement>('nav button')!.click();fixture.detectChanges();
    expect(root.querySelector('table')).toBeNull();
    request(5).flush(data);fixture.detectChanges();
    expect(root.querySelector('table')).not.toBeNull();
    http.match(r=>r.url.endsWith('/research/us/report')).filter(r=>!r.cancelled)
      .forEach(r=>r.flush({}, {status:503,statusText:'offline'}));
    http.verify();
  });
});
