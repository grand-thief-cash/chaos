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
    api=jasmine.createSpyObj('USRiskApiService',['getOverview','getSeries','getCardSeries','getPressureHistory']);
    api.getPressureHistory.and.returnValue(of({as_of:"",days:30,basis:"ACTUAL_AS_OF_CHECKPOINTS",points:[]}));api.getCardSeries.and.returnValue(of({}));api.getOverview.and.callFake(()=>of(value));api.getSeries.and.returnValue(of(empty));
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

  it('shows a pressure gauge, concrete sources and separate VIX in both views',execute(()=>{
    value.risk_signal={version:'V1',as_of:value.as_of,level:'HIGH',data_status:'DEGRADED',expected_daily_session:'2026-11-06',affected_assets:['NDX'],stale_assets:['NDX'],missing_assets:[],evidence:[{asset:'NDX',session:'2026-11-05',kind:'DAILY_STATE',level:2}],volatility:{status:'STALE',signal:'RISING_SHARPLY',latest:{value:28.18,source:'cboe',observation_date:'2026-11-05'},change_points:11.57,change_pct:69.66}};
    start();expect(text()).toContain('高风险');expect(text()).toContain('28.18');expect(text()).toContain('2026-11-05');
    expect(fixture!.nativeElement.querySelector('.pressure-dashboard svg')).not.toBeNull();expect(text()).toContain('波动显著上升');expect(text()).not.toContain('不能据此确认');expect(fixture!.componentInstance.chartMetrics).toContain('VIX');
    value.notices=[notice('week-open','SPX')];
    fixture!.componentInstance.macroOnly=true;fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelectorAll('[data-pressure-asset="SPX"]').length).toBe(1);
    expect(fixture!.nativeElement.querySelector('.pressure-sources [data-pressure-asset="SPX"]').textContent).toContain('本周已记录 10-16');
    expect(text()).toContain('VIX');expect(fixture!.nativeElement.querySelector('.pressure-dashboard .vix-panel')).toBeNull();
  }));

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
    tick(60000);expect(api.getOverview.calls.count()).toBe(1);
    pending.next(value);pending.complete();tick(60000);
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
    expect(wrapper.nativeElement.querySelector('h2').textContent).toBe('宏观变化');
    (wrapper.nativeElement.querySelectorAll('nav button')[1] as HTMLButtonElement).click();wrapper.detectChanges();tick(0);wrapper.detectChanges();
    expect(wrapper.nativeElement.querySelectorAll('.market-card').length).toBe(3);
    (wrapper.nativeElement.querySelectorAll('nav button')[2] as HTMLButtonElement).click();wrapper.detectChanges();tick(0);wrapper.detectChanges();
    expect(wrapper.nativeElement.querySelector('app-legacy-macro-risk-panel')).not.toBeNull();
    expect(wrapper.nativeElement.querySelector('app-us-market-risk-panel')).toBeNull();
    const http=TestBed.inject(HttpTestingController);
    const request=http.expectOne(environment.aegisApiBase+'/api/v1/risk/macro/overview');
    expect(request.request.method).toBe('GET');request.flush(null);wrapper.destroy();http.verify();
  }));

  function ftQuote(): void {
    const factor=value.macro_factors.find(f=>f.code==='US10Y')!;
    factor.latest={...factor.latest!,source:'ft',provider_identity:'US10YT',frequency:'quote',
      source_at:'2026-10-16T21:05:00Z',declared_delay_minutes:20,published_day_change_pp:-.017,value:5.08};
    factor.change={value:-1.7,unit:'bp',baseline_kind:'published_day_change',baseline:null};
  }

  it('preserves published rate change and delayed source clock with quote and daily selection', execute(()=>{
    ftQuote();start();
    const card=fixture!.nativeElement.querySelector('[data-metric="US10Y"]');
    expect(card.textContent).toContain('延迟 ≥20 分钟');
    expect(card.textContent).toContain('-1.70 bp');expect(card.textContent).toContain('来源日变动');
    expect(card.textContent).toContain('本地');expect(card.textContent).not.toContain('较前收');
    fixture!.componentInstance.chooseMetric('US10Y');fixture!.detectChanges();
    expect(api.getSeries).toHaveBeenCalledWith('US10Y','quote',1);
    const buttons=fixture!.nativeElement.querySelectorAll('[aria-label="收益率观察频率"] button');
    buttons[1].click();fixture!.detectChanges();
    expect(api.getSeries).toHaveBeenCalledWith('US10Y','daily',90);
    fixture!.componentInstance.refresh();fixture!.detectChanges();
    expect(fixture!.componentInstance.frequency).toBe('daily');
    buttons[0].click();fixture!.detectChanges();
    expect(api.getSeries).toHaveBeenCalledWith('US10Y','quote',1);
  }));

  it('updates a selected rate chart when a newly available quote replaces the default daily view', execute(()=>{
    start();fixture!.componentInstance.chooseMetric('US10Y');fixture!.detectChanges();
    expect(api.getSeries).toHaveBeenCalledWith('US10Y','daily',90);
    value=structuredClone(value);ftQuote();fixture!.componentInstance.refresh();fixture!.detectChanges();
    expect(api.getSeries).toHaveBeenCalledWith('US10Y','quote',1);
    expect(fixture!.componentInstance.selectedDays).toBe(1);
  }));

  function jobs(): void {
    const base={event_key:'jobs',reference_period:'2026-09',scheduled_at:'2026-10-02T12:30:00Z',
      pre_release_consensus:null,published_consensus:90};
    value.employment={status:'AVAILABLE',history:[],releases:[
      {...base,metric:'NFP_PAYROLL_CHANGE_SA',unit:'thousand_persons',actual:29,previous:133,previous_revision_count:1},
      {...base,metric:'UNEMPLOYMENT_RATE_SA',unit:'percent',actual:4.2,previous:4.1}],upcoming:[
      {...base,metric:'NFP_PAYROLL_CHANGE_SA',scheduled_at:'2026-11-06T13:30:00Z',reference_period:'2026-10',actual:null,previous:29}]};
  }
  function startMacro(): void {
    fixture=TestBed.createComponent(USMarketRiskPanelComponent);fixture.componentRef.setInput('macroOnly',true);
    fixture.detectChanges();tick(0);fixture.detectChanges();
  }

  it('puts macro and employment facts first, events before trends, with seven-day rate quotes', execute(()=>{
    jobs();ftQuote();startMacro();const root:HTMLElement=fixture!.nativeElement;
    expect(root.querySelector('.market-grid')).toBeNull();
    expect(root.querySelectorAll('.macro-card').length).toBe(8);
    expect(root.querySelector('.employment-card')?.textContent).toContain('29 千人');
    expect(root.querySelector('.jobs-table')?.textContent).toContain('4.2');
    expect(root.querySelector('.jobs-table')?.textContent).toContain('修订 1 次');
    expect(text()).toContain('下一次就业数据');
    expect(root.querySelector('.events-panel')!.compareDocumentPosition(root.querySelector('.trend-panel')!)&Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(root.querySelector('details')!.hasAttribute('open')).toBeFalse();
    expect(fixture!.componentInstance.chartMetrics).not.toContain('SPX');
    expect(api.getSeries).toHaveBeenCalledWith('US10Y','quote',7);
    expect(Array.from(root.querySelectorAll('.jobs-table tbody tr td:nth-child(3)')).every(c=>c.textContent?.trim()==='—')).toBeTrue();
  }));

  it('shows downward macro upgrades with bp and payroll updates with count units', execute(()=>{
    jobs();value.notices=[
      {...notice('rate','US10Y','UPGRADE'),kind:'MACRO_CHANGE',metric:'US10Y',evidence:{level:2,change_value:-20,change_unit:'bp',direction:'DOWN',source_at:'2026-10-16T12:30:00Z',source_age_seconds:9000}},
      {...notice('jobs','JOBS'),kind:'ECON_UPDATE',metric:'NFP_PAYROLL_CHANGE_SA',transition:'UPDATE',evidence:{actual:0,unit:'thousand_persons',pre_release_consensus:90,previous_source_actual:0,previous_source_previous:133,previous:134}},
      notice('stock','SPX'),
    ];startMacro();
    expect(fixture!.nativeElement.querySelectorAll('.notice-row').length).toBe(2);
    expect(text()).toContain('变动升级');expect(text()).toContain('-20.00 bp');
    expect(fixture!.nativeElement.querySelector('.notice-row time').textContent).toContain('来源');
    expect(fixture!.nativeElement.querySelector('.notice-row time').textContent).toContain('10-16');
    expect(text()).toContain('收到');
    expect(text()).not.toContain('急跌升级');expect(text()).not.toContain('当日 —');
    expect(text()).toContain('实际 0 千人');expect(text()).toContain('公布前预期 90 千人');
    expect(text()).toContain('前值修订 133 → 134 千人');
    expect(text()).not.toContain('上个源版本 0 千人');
    expect(fixture!.nativeElement.querySelectorAll('.notice-row .loss').length).toBe(0);
  }));

  it('keeps partial macro facts usable when employment is still empty', execute(()=>{
    value.employment={status:'MISSING',releases:[],upcoming:[],history:[]};startMacro();
    expect(fixture!.nativeElement.querySelectorAll('.macro-card').length).toBe(8);
    expect(fixture!.nativeElement.querySelector('.employment-card .macro-value').textContent).toContain('—');
    expect(fixture!.nativeElement.querySelector('[data-metric="US10Y"]').textContent).toContain('-1.00 bp');
  }));

  function measuredBrent(): void {
    value.as_of='2026-10-18T22:11:17.636493Z';
    const factor=value.macro_factors.find(f=>f.code==='BRENT')!;
    factor.latest={...factor.latest!,metric:'BRENT',source:'eastmoney',provider_identity:'112.B00Y',frequency:'quote',
      source_at:'2026-10-19T06:01:00+08:00',first_seen_at:'2026-10-19T06:11:01.354026+08:00',
      received_at:'2026-10-19T06:11:01.616657+08:00',value:109.15};
  }

  it('shows age from the measured Brent source clock and keeps the price prominent', execute(()=>{
    measuredBrent();startMacro();const card:HTMLElement=fixture!.nativeElement.querySelector('[data-metric="BRENT"]');
    expect(card.querySelector('.macro-value')!.textContent).toContain('109.15');
    expect(card.querySelector('.source-age')!.textContent).toContain('距今10分钟');
    expect(card.textContent).toContain('来源时刻（本地）');
    expect(card.querySelector('.card-heading')!.textContent).not.toContain('最新报价');
    expect(card.querySelector('.macro-value')!.compareDocumentPosition(card.querySelector('.source-age')!)&Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  }));

  it('continues aging retained quotes when a refresh fails without changing any risk state', execute(()=>{
    let clock=1000;spyOn(performance,'now').and.callFake(()=>clock);
    measuredBrent();startMacro();const initial=value.market_channels[0].daily_state!.active;
    clock+=180000;api.getOverview.and.returnValue(throwError(()=>new Error('offline')));
    fixture!.componentInstance.refresh();fixture!.detectChanges();
    const card:HTMLElement=fixture!.nativeElement.querySelector('[data-metric="BRENT"]');
    expect(card.textContent).toContain('距今13分钟');expect(card.textContent).toContain('109.15');
    expect(value.market_channels[0].daily_state!.active).toBe(initial);
    expect(text()).toContain('已保留上次数据');
  }));

  it('uses server time instead of the browser wall clock and preserves old quote dates', execute(()=>{
    measuredBrent();spyOn(Date,'now').and.returnValue(0);startMacro();
    expect(fixture!.componentInstance.sourceAge(value.macro_factors.find(f=>f.code==='BRENT')!.latest)).toBe('距今10分钟');
    const row={...value.macro_factors.find(f=>f.code==='BRENT')!.latest!,source_at:'2026-10-16T20:58:46Z'};
    expect(fixture!.componentInstance.sourceAge(row)).toBe('距今2天1小时');
  }));

  it('does not invent an intraday age for daily, missing, invalid or future source clocks', execute(()=>{
    measuredBrent();startMacro();const row=value.macro_factors.find(f=>f.code==='BRENT')!.latest!;
    for (const input of [{...row,frequency:'daily' as const,source_at:null},{...row,source_at:null},
      {...row,source_at:'not-a-clock'},{...row,source_at:'2026-10-19T00:00:00Z'}]) {
      expect(fixture!.componentInstance.sourceAge(input)).toBe('');
    }
    expect(fixture!.componentInstance.sourceAge(null)).toBe('');
    expect(fixture!.nativeElement.querySelector('[data-metric="US30Y"] .source-age')).toBeNull();
    expect(fixture!.nativeElement.querySelector('[data-metric="BRENT"] .macro-value').textContent).toContain('109.15');
  }));

  it('shows official policy bounds and adjustment with the facts ahead of folded help', execute(()=>{
    value.policy={status:'AVAILABLE',history:[],latest:{status:'AVAILABLE',announced_at:'2026-09-16T18:00:00Z',
      target_lower_percent:3.75,target_upper_percent:4,announced_change_bp:25,action:'HIKE',source:'federalreserve',
      statement_url:'https://www.federalreserve.gov/newsevents/pressreleases/monetary20260916a.htm',first_seen_at:value.as_of,revision_count:0}};
    startMacro();const root:HTMLElement=fixture!.nativeElement,card=root.querySelector('.policy-card')!;
    expect(card.querySelector('.macro-value')!.textContent).toContain('3.75 — 4.00');
    expect(card.textContent).toContain('加息 · +25.00 bp');expect(card.textContent).toContain('公布');
    expect(card.compareDocumentPosition(root.querySelector('details')!)&Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(root.querySelector('details')!.hasAttribute('open')).toBeFalse();
    expect(root.querySelector('details a')!.getAttribute('href')).toContain('federalreserve.gov');
  }));

  it('keeps zero policy bounds and hold decisions visible while incomplete facts retain the other cards', execute(()=>{
    value.policy={status:'AVAILABLE',history:[],latest:{status:'AVAILABLE',announced_at:'2026-09-16T18:00:00Z',
      target_lower_percent:0,target_upper_percent:.25,announced_change_bp:0,action:'HOLD',source:'federalreserve',
      statement_url:null,first_seen_at:value.as_of,revision_count:0}};
    startMacro();const root:HTMLElement=fixture!.nativeElement;
    expect(root.querySelector('.policy-card')!.textContent).toContain('0.00 — 0.25');
    expect(root.querySelector('.policy-card')!.textContent).toContain('维持不变 · 0.00 bp');
    value.policy.latest!.target_lower_percent=null;value.policy.status='PARTIAL';fixture!.detectChanges();
    expect(root.querySelector('.policy-card')!.textContent).toContain('— — 0.25');
    expect(root.querySelector('[data-metric="US10Y"]')!.textContent).toContain('-1.00 bp');
  }));

  it('renders a policy release as one range notice rather than an isolated upper bound', execute(()=>{
    value.notices=[{...notice('policy','FOMC'),kind:'POLICY_RELEASE',metric:'FED_POLICY_TARGET_RANGE',transition:'RELEASE',
      scheduled_at:'2026-09-16T18:00:00Z',evidence:{target_lower_percent:3.75,target_upper_percent:4,announced_change_bp:25,action:'HIKE'}}];
    startMacro();const root:HTMLElement=fixture!.nativeElement;
    expect(root.querySelectorAll('.notice-row').length).toBe(1);
    expect(root.querySelector('.notice-row')!.textContent).toContain('目标 3.75% — 4.00%');
    expect(root.querySelector('.notice-row')!.textContent).toContain('+25.00 bp');
    expect(root.querySelector('.notice-row')!.textContent).not.toContain('实际');
    root.querySelector<HTMLButtonElement>('.notice-bundle button.dismiss')!.click();fixture!.detectChanges();
    expect(root.querySelectorAll('.notice-row').length).toBe(0);
  }));

  it('shows observed CPI pace with matching periods and preserves partial-window facts', execute(()=>{
    const cpi=value.macro_factors.find(f=>f.code==='CPI')!;
    cpi.inflation_pace=[{metric:'CPI_HEADLINE_MOM_SA',end_period:'2026-09',source:'eastmoney',
      recent_periods:['2026-07','2026-08','2026-09'],previous_periods:['2026-04','2026-05','2026-06'],
      recent:{cumulative_pct:1.1034,annualized_pct:4.4872},previous:{cumulative_pct:.6986,annualized_pct:2.8238},
      annualized_change_pp:1.6634,missing_periods:[]}];
    startMacro();const root:HTMLElement=fixture!.nativeElement;
    expect(root.querySelector('.pace-table')?.textContent).toContain('4.49');
    expect(root.querySelector('.pace-table')?.textContent).toContain('2.82');
    expect(root.querySelector('.pace-table')?.textContent).toContain('2026-07—2026-09');
    expect(root.querySelector('details')!.hasAttribute('open')).toBeFalse();
    cpi.inflation_pace[0].recent=null;fixture!.componentInstance.refresh();fixture!.detectChanges();
    expect(root.querySelector('.pace-table')?.textContent).not.toContain('4.49');
    expect(root.querySelector('.pace-table')?.textContent).toContain('2.82');
    expect(root.querySelector('.cpi-card .macro-value')?.textContent).toContain('3.7');
  }));

  it('keeps independent stock pressure visible in the default macro view', execute(()=>{
    value.market_channels[0].daily_state!.active=false;
    value.market_channels[0].daily_state!.session='2026-10-15';
    value.market_channels[0].quote_daily_pressure=false;
    value.market_channels[0].quote_acute_pressure=false;
    value.notices=[{...notice('stock-crossing','SPX'),kind:'INTRADAY'}];
    startMacro();const root:HTMLElement=fixture!.nativeElement;
    const strip=root.querySelector('[aria-label="独立股市压力"]')!;
    expect(strip).not.toBeNull();
    expect(strip.querySelector('[data-pressure-asset="SPX"]')!.textContent).toContain('日线待更新');
    expect(strip.querySelector('[data-pressure-asset="SPX"]')!.textContent).not.toContain('未越观察线');
    expect(strip.querySelector('[data-pressure-asset="SPX"]')!.textContent).toContain('本周已记录 10-16');
    expect(strip.querySelector('[data-pressure-asset="SOX"]')!.textContent).toContain('SOXX ETF');
  }));

  it('retains Monday pre-open macro records when equities still reference Friday', execute(()=>{
    const factor=value.macro_factors.find(f=>f.code==='BRENT')!;
    factor.latest!.observation_date='2026-10-19';factor.status='AFTER_CASH_REFERENCE';
    value.notices=[{...notice('monday-oil','BRENT'),kind:'MACRO_CHANGE',source_session:'2026-10-19',evidence:{change_value:3.1,change_unit:'percent'}}];
    startMacro();
    expect(fixture!.componentInstance.recentMacroNotice('BRENT')?.notice_id).toBe('monday-oil');
  }));

  it('does not carry last-week notices into Monday before any new daily value arrives', execute(()=>{
    value.macro_context_session='2026-10-19';
    value.notices=[{...notice('last-friday','US30Y'),kind:'MACRO_CHANGE'},notice('last-friday-stock','SPX')];
    startMacro();
    expect(fixture!.componentInstance.recentMacroNotice('US30Y')).toBeUndefined();
    expect(fixture!.componentInstance.recentMarketNotice('SPX')).toBeUndefined();
  }));

  it('distinguishes the latest daily band from weekly movement and retained crossing facts', execute(()=>{
    const rate=value.macro_factors.find(f=>f.code==='US10Y')!;
    rate.status='CURRENT_SESSION';rate.movement={level:0,direction:'UP',value:1.1,unit:'bp'};
    value.macro_contexts=[{code:'US10Y',status:'AVAILABLE',weekly:{value:-9,unit:'bp',start_date:'2026-10-09',end_date:'2026-10-16',
      baseline_value:5.09,current_value:5,basis:'DAILY_OBSERVATION'}}];
    value.notices=[{...notice('rate-week','US10Y'),kind:'MACRO_CHANGE',evidence:{change_value:-17,change_unit:'bp',direction:'DOWN'}}];
    startMacro();const card:HTMLElement=fixture!.nativeElement.querySelector('[data-metric="US10Y"]');
    expect(card.textContent).toContain('最新日变动未越线');
    expect(card.textContent).toContain('本周 -9.00 bp');
    expect(card.textContent).toContain('本周已记录 10-16 -17.00 bp 日变动越线');
    fixture!.nativeElement.querySelector('.notice-bundle .dismiss').click();fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelectorAll('.notice-row').length).toBe(0);
    expect(card.textContent).toContain('本周已记录');
  }));

  it('never labels an old or missing macro measurement as below the current threshold', execute(()=>{
    const rate=value.macro_factors.find(f=>f.code==='US10Y')!;
    rate.status='OLDER_OBSERVATION';rate.movement={level:1,direction:'DOWN',value:-10,unit:'bp'};
    startMacro();const card:HTMLElement=fixture!.nativeElement.querySelector('[data-metric="US10Y"]');
    expect(card.textContent).toContain('旧观测 · 待更新');
    expect(card.classList.contains('movement-watch')).toBeFalse();
    expect(card.textContent).not.toContain('未越线');
    expect(fixture!.componentInstance.movementLabel({code:'US2Y',status:'MISSING'})).toBe('等待观测');
    expect(fixture!.componentInstance.movementLabel({code:'US2Y',status:'CURRENT_SESSION',latest:rate.latest})).toBe('缺少可比日变动');
  }));

  it('preserves missing weekly baselines and filters last-week notices without inventing a zero', execute(()=>{
    value.macro_contexts=[{code:'BRENT',status:'MISSING_BASELINE',weekly:null}];
    value.notices=[{...notice('old-rate','US10Y'),kind:'MACRO_CHANGE',source_session:'2026-10-09',evidence:{change_value:20,change_unit:'bp'}}];
    startMacro();const card:HTMLElement=fixture!.nativeElement.querySelector('[data-metric="BRENT"]');
    expect(card.textContent).toContain('本周比较缺少上周末同源观测');
    expect(card.textContent).not.toContain('本周 0.00');
    expect(fixture!.componentInstance.recentMacroNotice('US10Y')).toBeUndefined();
  }));
});
