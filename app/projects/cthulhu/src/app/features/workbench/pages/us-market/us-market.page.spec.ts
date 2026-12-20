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
    http.verify();
  });
});
