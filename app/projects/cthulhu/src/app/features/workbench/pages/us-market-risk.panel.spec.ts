import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Observable, Subject, of, throwError } from 'rxjs';
import { USMarketRiskPanelComponent } from './us-market-risk.panel';
import { MacroRiskPageComponent } from './macro-risk.page';
import { USRiskApiService } from '../services/us-risk-api.service';
import { USChartSeries, USNotice, USRiskOverview } from '../models/us-risk.model';
import { US_RISK_FIXTURE } from '../tests/fixtures/us-risk-overview.fixture';
import { environment } from '../../../../environments/environment';

describe('US market risk view', () => {
  let api: jasmine.SpyObj<USRiskApiService>;
  let fixture: ComponentFixture<USMarketRiskPanelComponent>|undefined;
  let value: USRiskOverview;
  const empty: USChartSeries = {metric:'SPX',frequency:'daily',as_of:'2026-10-18T06:00:00Z',streams:[]};
  beforeEach(() => {
    localStorage.removeItem('chaos.us-risk.dismissed.v1');
    value=structuredClone(US_RISK_FIXTURE);
    api=jasmine.createSpyObj('USRiskApiService',['getOverview','getSeries']);
    api.getOverview.and.callFake(()=>of(value));api.getSeries.and.returnValue(of(empty));
    TestBed.configureTestingModule({imports:[USMarketRiskPanelComponent,MacroRiskPageComponent],
      providers:[provideHttpClient(),provideHttpClientTesting(),{provide:USRiskApiService,useValue:api}]});
  });
  afterEach(()=>{fixture?.destroy();fixture=undefined;localStorage.removeItem('chaos.us-risk.dismissed.v1');});
  function start(): void {fixture=TestBed.createComponent(USMarketRiskPanelComponent);fixture.detectChanges();tick(0);fixture.detectChanges();}
  function text(): string {return fixture!.nativeElement.textContent;}
  const execute=(work:()=>void)=>fakeAsync(()=>{try {work();} finally {fixture?.destroy();fixture=undefined;}});
  function notice(id: string,asset: string,transition: 'OPEN'|'UPGRADE'|'RESOLVE'='OPEN'): USNotice {
    return {notice_id:id,event_key:id,asset,source_session:'2026-10-16',received_at:'2026-10-18T05:00:00Z',transition,
      evidence:{level:transition==='UPGRADE'?2:1,phase:'PRESSURE',daily_return_pct:-2}};
  }

  it('puts independent market facts first, six macros next, with folded help at the bottom', execute(()=>{
    start();const root:HTMLElement=fixture!.nativeElement;
    expect(root.querySelectorAll('.market-card').length).toBe(3);
    expect(root.querySelectorAll('.macro-card').length).toBe(6);
    const markets=root.querySelector('.market-grid')!,help=root.querySelector('details')!;
    expect(markets.compareDocumentPosition(help)&Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(help.hasAttribute('open')).toBeFalse();
    expect(root.querySelector('[data-metric="DXY"]')?.textContent).toContain('暂无当前报价');
    expect(root.querySelector('[data-asset="SPX"]')?.textContent).toContain('持续压力');
    expect(root.querySelector('[data-metric="US10Y"]')?.textContent).toContain('-1.00 bp');
  }));

  it('keeps newer SOXX ETF quotes separate from older SOX/NDX daily states', execute(()=>{
    start();const root:HTMLElement=fixture!.nativeElement;
    const semis=root.querySelector('[data-asset="SOX"]')!.textContent!;
    expect(semis).toContain('SOXX ETF');expect(semis).toContain('USD/股');
    expect(semis).toContain('2026-10-16');expect(semis).toContain('SOX 日线 2026-10-15');
    expect(root.querySelector('[data-asset="NDX"]')?.textContent).toContain('NDX 日线 2026-10-15');
  }));

  it('shows zero and negative measurements without treating them as missing or inventing prior consensus', execute(()=>{
    const cpi=value.macro_factors.find(f=>f.code==='CPI')!;
    cpi.releases!.find(r=>r.metric==='CPI_HEADLINE_YOY_NSA')!.actual=0;
    const tenor=value.macro_factors.find(f=>f.code==='US2Y')!;
    tenor.latest!.value=-.1;tenor.change!.value=0;
    start();const root:HTMLElement=fixture!.nativeElement;
    expect(root.querySelector('.cpi-card .macro-value')?.textContent).toContain('0.0');
    expect(root.querySelector('[data-metric="US2Y"]')?.textContent).toContain('-0.10');
    expect(root.querySelector('[data-metric="US2Y"]')?.textContent).toContain('0.00 bp');
    const expectationCells=root.querySelectorAll('.cpi-table tbody tr td:nth-child(3)');
    expect(Array.from(expectationCells).every(c=>c.textContent?.trim()==='—')).toBeTrue();
  }));

  it('groups daily notices, persists dismissal across reopen, and keeps subsequent upgrade visible', execute(()=>{
    value.notices=[notice('spx-open','SPX'),notice('ndx-open','NDX')];start();
    expect(fixture!.nativeElement.querySelectorAll('.notice-bundle').length).toBe(1);
    expect(fixture!.nativeElement.querySelectorAll('.notice-row').length).toBe(2);
    fixture!.nativeElement.querySelector('.notice-bundle .dismiss').click();fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelectorAll('.notice-bundle').length).toBe(0);
    expect(value.market_channels[0].daily_state!.active).toBeTrue();
    fixture!.destroy();start();
    expect(fixture!.nativeElement.querySelectorAll('.notice-row').length).toBe(0);
    value={...value,notices:[...value.notices,notice('spx-upgrade','SPX','UPGRADE')]};
    fixture!.componentInstance.refresh();fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelectorAll('.notice-row').length).toBe(1);
    expect(text()).toContain('急跌升级');
    fixture!.componentInstance.restoreNotices();fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelectorAll('.notice-row').length).toBe(3);
  }));

  it('retains usable facts on refresh failure and lets the bottom update message close', execute(()=>{
    start();api.getOverview.and.returnValue(throwError(()=>new Error('offline')));
    fixture!.componentInstance.refresh();fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelectorAll('.market-card').length).toBe(3);
    expect(text()).toContain('已保留上次数据');
    const error=fixture!.nativeElement.querySelector('.fetch-error');error.querySelector('.dismiss').click();fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelector('.fetch-error')).toBeNull();
  }));

  it('does not overlap overview polls and destroys the polling subscription', execute(()=>{
    const pending=new Subject<USRiskOverview>();api.getOverview.and.returnValue(pending);start();
    tick(15000);expect(api.getOverview.calls.count()).toBe(1);
    pending.next(value);pending.complete();tick(15000);
    expect(api.getOverview.calls.count()).toBe(2);
    fixture!.destroy();fixture=undefined;tick(30000);expect(api.getOverview.calls.count()).toBe(2);
  }));

  it('cancels obsolete trend requests when metric changes and uses Brent quote time', execute(()=>{
    const cancelled:string[]=[];
    api.getSeries.and.callFake(metric=>new Observable<USChartSeries>(()=>()=>cancelled.push(metric)));
    start();fixture!.componentInstance.chooseMetric('BRENT');fixture!.detectChanges();
    expect(cancelled).toContain('SPX');expect(api.getSeries).toHaveBeenCalledWith('BRENT','quote',1);
    fixture!.componentInstance.chooseDays(7);expect(api.getSeries).toHaveBeenCalledWith('BRENT','quote',7);
  }));

  it('renders CPI prepare/actual/update separately from daily pressure and preserves zero actual', execute(()=>{
    value.notices=[
      {...notice('prepare','CPI'),kind:'CPI_PREPARE',metric:'CPI_HEADLINE_MOM_SA',transition:'PREPARE',scheduled_at:'2026-10-16T12:30:00Z',evidence:{}},
      {...notice('actual','CPI'),kind:'CPI_RELEASE',metric:'CPI_HEADLINE_MOM_SA',transition:'RELEASE',scheduled_at:'2026-10-16T12:30:00Z',evidence:{actual:0,pre_release_consensus:.2}},
      {...notice('update','CPI'),kind:'CPI_UPDATE',metric:'CPI_HEADLINE_MOM_SA',transition:'UPDATE',scheduled_at:'2026-10-16T12:30:00Z',evidence:{actual:.1,previous_source_actual:0}},
    ];start();
    expect(fixture!.nativeElement.querySelectorAll('.notice-bundle').length).toBe(3);
    expect(text()).toContain('CPI 即将公布');expect(text()).toContain('实际 0.0%');expect(text()).toContain('上个源版本 0.0%');
    expect(fixture!.nativeElement.querySelectorAll('.notice-row .loss').length).toBe(0);
  }));

  it('promotes current cash-quote acute pressure without changing the completed daily state', execute(()=>{
    value.market_channels[0].quote_acute_pressure=true;value.market_channels[0].has_current_session_quote=true;
    start();const card:HTMLElement=fixture!.nativeElement.querySelector('[data-asset="SPX"]');
    expect(card.classList.contains('high')).toBeTrue();expect(card.textContent).toContain('报价日急跌');
    expect(value.market_channels[0].daily_state!.level).toBe(1);
  }));

  it('opens the new view by default and preserves the original macro route view', execute(()=>{
    const wrapper=TestBed.createComponent(MacroRiskPageComponent);wrapper.detectChanges();tick(0);wrapper.detectChanges();
    expect(wrapper.nativeElement.querySelector('app-us-market-risk-panel')).not.toBeNull();
    (wrapper.nativeElement.querySelectorAll('nav button')[1] as HTMLButtonElement).click();wrapper.detectChanges();tick(0);wrapper.detectChanges();
    expect(wrapper.nativeElement.querySelector('app-legacy-macro-risk-panel')).not.toBeNull();
    expect(wrapper.nativeElement.querySelector('app-us-market-risk-panel')).toBeNull();
    const http=TestBed.inject(HttpTestingController);
    const request=http.expectOne(environment.aegisApiBase+'/api/v1/risk/macro/overview');
    expect(request.request.method).toBe('GET');request.flush(null);wrapper.destroy();http.verify();
  }));
});
