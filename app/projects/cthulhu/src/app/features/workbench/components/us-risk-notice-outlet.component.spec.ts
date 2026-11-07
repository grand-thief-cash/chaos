import { Component, NgZone } from '@angular/core';
import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { of, Subject, throwError } from 'rxjs';
import { AppComponent } from '../../../app.component';
import { USRiskApiService } from '../services/us-risk-api.service';
import { USRiskNoticeDeliveryService } from '../services/us-risk-notice-delivery.service';
import { USRiskNoticeStore } from '../services/us-risk-notice-store.service';
import { USNotice, USRiskNoticeFeed } from '../models/us-risk.model';
import { USMarketRiskPanelComponent } from '../pages/us-market-risk.panel';
import { US_RISK_FIXTURE } from '../tests/fixtures/us-risk-overview.fixture';

@Component({selector:'test-task-page',standalone:true,template:'<h1>任务页面</h1>'}) class TaskPage {}
@Component({selector:'test-quote-page',standalone:true,template:'<h1>行情页面</h1>'}) class QuotePage {}
const key='chaos.us-risk.dismissed.v1';
const at='2026-10-18T04:00:00Z';
function notice(id:string, received=at):USNotice {return {notice_id:id,event_key:id,asset:'SPX',source_session:'2026-10-16',received_at:received,transition:'UPGRADE',kind:'INTRADAY',evidence:{level:2,daily_return_pct:-2}};}

describe('Global US risk delivery in the real app root',()=>{
  let fixture:ComponentFixture<AppComponent>|undefined;
  let api:jasmine.SpyObj<USRiskApiService>;
  let feed:USRiskNoticeFeed;
  function configure():void {
    api=jasmine.createSpyObj('api',['getNotices','getOverview','getSeries','getCardSeries','getPressureHistory']);
    api.getNotices.and.callFake(()=>of(feed));
    api.getOverview.and.returnValue(of({...structuredClone(US_RISK_FIXTURE),notices:feed.notices}));
    api.getPressureHistory.and.returnValue(of({as_of:"",days:30,basis:"ACTUAL_AS_OF_CHECKPOINTS",points:[]}));api.getCardSeries.and.returnValue(of({}));api.getSeries.and.returnValue(of({metric:'SPX',frequency:'daily',as_of:at,streams:[]}));
    TestBed.configureTestingModule({imports:[AppComponent,TaskPage,QuotePage,USMarketRiskPanelComponent],providers:[
      provideRouter([{path:'tasks',component:TaskPage},{path:'quotes',component:QuotePage}]),{provide:USRiskApiService,useValue:api}]});
  }
  function start():void {fixture=TestBed.createComponent(AppComponent);fixture.detectChanges();tick(0);fixture.detectChanges();}
  const run=(work:()=>void)=>fakeAsync(()=>{try {work();} finally {fixture?.destroy();fixture=undefined;TestBed.resetTestingModule();}});
  beforeEach(()=>{localStorage.removeItem('chaos.us-risk.closed-summary.v1');localStorage.removeItem(key);feed={as_of:at,notices:[notice('new'),notice('archive','2026-10-17T04:00:00Z')],source_errors:{}};configure();});
  afterEach(()=>localStorage.removeItem(key));

  it('shows risk unavailable when the very first request fails',run(()=>{
    api.getNotices.and.returnValue(throwError(()=>new Error('offline')));start();
    expect(fixture!.nativeElement.querySelector('.persistent-risk').textContent).toContain('行情连接失败');
  }));

  it('applies a summary close received from another tab',run(()=>{
    feed={...feed,risk_signal:{version:'V1',as_of:at,level:'HIGH',data_status:'CURRENT',expected_daily_session:'2026-10-16',affected_assets:['NDX'],stale_assets:[],missing_assets:[],evidence:[],volatility:{status:'MISSING',latest:null,change_points:null,change_pct:null}}};
    start();localStorage.setItem('chaos.us-risk.closed-summary.v1',JSON.stringify(['HIGH',['NDX'],[]]));
    window.dispatchEvent(new StorageEvent('storage',{key:'chaos.us-risk.closed-summary.v1'}));fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelector('.persistent-risk')).toBeNull();
  }));

  it('closes the summary across refresh and reopen, while a risk escalation resurfaces',run(()=>{
    feed={...feed,risk_signal:{version:'V1',as_of:at,level:'WATCH',data_status:'CURRENT',expected_daily_session:'2026-10-16',affected_assets:['NDX'],stale_assets:[],missing_assets:[],evidence:[],volatility:{status:'MISSING',latest:null,change_points:null,change_pct:null}}};
    start();fixture!.nativeElement.querySelector('.summary-close').click();fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelector('.persistent-risk')).toBeNull();tick(60000);fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelector('.persistent-risk')).toBeNull();
    fixture!.destroy();fixture=undefined;TestBed.resetTestingModule();configure();start();
    expect(fixture!.nativeElement.querySelector('.persistent-risk')).toBeNull();
    feed={...feed,risk_signal:{...feed.risk_signal!,level:'HIGH'}};tick(60000);fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelector('.persistent-risk').textContent).toContain('高风险');
  }));

  it('keeps active risk visible on reopen despite old dismissed notices and preserves it during outage',run(()=>{
    localStorage.setItem(key,JSON.stringify(['new']));
    feed={...feed,notices:[notice('archive','2026-10-17T04:00:00Z')],risk_signal:{version:'V1',as_of:at,level:'HIGH',data_status:'DEGRADED',expected_daily_session:'2026-10-16',affected_assets:['NDX'],stale_assets:['NDX'],missing_assets:[],evidence:[],volatility:{status:'MISSING',latest:null,change_points:null,change_pct:null}}};
    start();expect(fixture!.nativeElement.querySelector('.persistent-risk').textContent).toContain('高风险');
    expect(fixture!.nativeElement.querySelector('.risk-notice-outlet')).toBeNull();
    TestBed.inject(USRiskNoticeDeliveryService).dismissAll();fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelector('.persistent-risk')).not.toBeNull();
    api.getNotices.and.returnValue(throwError(()=>new Error('offline')));tick(60000);fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelector('.persistent-risk').textContent).toContain('高风险');
  }));

  it('survives actual route navigation and receives a new CPI fact outside the risk page',run(()=>{
    start();const router=TestBed.inject(Router);TestBed.inject(NgZone).run(()=>router.navigateByUrl('/tasks'));tick();fixture!.detectChanges();
    expect(fixture!.nativeElement.textContent).toContain('任务页面');
    expect(fixture!.nativeElement.querySelectorAll('.notice-card').length).toBe(1);
    expect(fixture!.nativeElement.querySelectorAll('.notice-card.high').length).toBe(1);
    TestBed.inject(NgZone).run(()=>router.navigateByUrl('/quotes'));tick();fixture!.detectChanges();
    const actual:USNotice={...notice('cpi'),asset:'CPI',kind:'CPI_RELEASE',metric:'CPI_HEADLINE_MOM_SA',transition:'RELEASE',scheduled_at:at,evidence:{actual:0,pre_release_consensus:.2}};
    feed={...feed,notices:[actual,...feed.notices]};tick(60000);fixture!.detectChanges();
    expect(fixture!.nativeElement.textContent).toContain('行情页面');
    expect(fixture!.nativeElement.textContent).toContain('总体环比 0%');
    expect(fixture!.nativeElement.textContent).toContain('事前预期 0.2%');
    expect(fixture!.nativeElement.querySelectorAll('.notice-card').length).toBe(2);
    expect(fixture!.nativeElement.querySelector('a').getAttribute('href')).toBe('/workbench/risk/macro');
  }));

  it('shares closes with the risk panel immediately and persists them across an app reopen',run(()=>{
    start();const panel=TestBed.createComponent(USMarketRiskPanelComponent);panel.detectChanges();tick(0);panel.detectChanges();
    const before=panel.nativeElement.querySelectorAll('.notice-row').length;
    fixture!.nativeElement.querySelector('.notice-card header button').click();fixture!.detectChanges();panel.detectChanges();
    expect(panel.nativeElement.querySelectorAll('.notice-row').length).toBe(before-1);
    expect(fixture!.nativeElement.querySelector('.risk-notice-outlet')).toBeNull();
    panel.destroy();fixture!.destroy();fixture=undefined;TestBed.resetTestingModule();configure();start();
    expect(fixture!.nativeElement.querySelector('.risk-notice-outlet')).toBeNull();
    feed={...feed,notices:[notice('later-upgrade'),...feed.notices]};tick(60000);fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelectorAll('.notice-card').length).toBe(1);
  }));

  it('retains displayed facts through an outage and retries without repeated copies',run(()=>{
    start();api.getNotices.and.returnValue(throwError(()=>new Error('offline')));tick(60000);fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelectorAll('.notice-card').length).toBe(1);
    api.getNotices.and.callFake(()=>of(feed));tick(30000);fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelectorAll('.notice-card').length).toBe(1);
    expect(fixture!.nativeElement.querySelectorAll('.notice-card p').length).toBe(1);
  }));

  it('does not overlap polls, starts once, and immediately refreshes when the document returns',run(()=>{
    const pending=new Subject<USRiskNoticeFeed>();api.getNotices.and.returnValue(pending);start();
    TestBed.inject(USRiskNoticeDeliveryService).start();tick(15000);expect(api.getNotices.calls.count()).toBe(1);
    // The request times out after 25s, allowing the next tick to retry.
    tick(45000);expect(api.getNotices.calls.count()).toBe(2);
    pending.next(feed);pending.complete();
    const calls=api.getNotices.calls.count();document.dispatchEvent(new Event('visibilitychange'));expect(api.getNotices.calls.count()).toBe(calls+1);
  }));

  it('uses server receipt freshness, excludes future/old archive notices and survives malformed storage',run(()=>{
    // The server clock is deliberately independent from the browser wall clock.
    localStorage.setItem(key,'bad JSON');
    feed={...feed,notices:[notice('old','2026-10-18T03:44:59Z'),notice('future','2026-10-18T04:00:01Z'),notice('fresh')]};
    start();expect(fixture!.nativeElement.querySelectorAll('.notice-card p').length).toBe(1);
    fixture!.nativeElement.querySelector('.outlet-heading button').click();fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelector('.risk-notice-outlet')).toBeNull();
  }));

  it('synchronizes a close from another tab without waiting for another network response',run(()=>{
    start();localStorage.setItem(key,JSON.stringify(['new']));
    window.dispatchEvent(new StorageEvent('storage',{key,newValue:JSON.stringify(['new'])}));fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelector('.risk-notice-outlet')).toBeNull();
  }));

  it('keeps an in-memory close when browser storage is unavailable',run(()=>{
    start();spyOn(Storage.prototype,'setItem').and.throwError('storage unavailable');
    TestBed.inject(USRiskNoticeStore).dismiss([notice('new')]);tick(60000);fixture!.detectChanges();
    expect(fixture!.nativeElement.querySelector('.risk-notice-outlet')).toBeNull();
  }));

  it('delivers one dismissible official policy range outside the macro page',run(()=>{
    feed={...feed,notices:[{...notice('fomc'),asset:'FOMC',metric:'FED_POLICY_TARGET_RANGE',kind:'POLICY_RELEASE',transition:'RELEASE',
      scheduled_at:at,evidence:{level:0,target_lower_percent:3.75,target_upper_percent:4,announced_change_bp:25,action:'HIKE'}}]};
    start();const root:HTMLElement=fixture!.nativeElement;
    expect(root.querySelectorAll('.notice-card').length).toBe(1);
    expect(root.textContent).toContain('美联储政策 3.75% — 4% · 加息 +25 bp');
    expect(root.querySelectorAll('.notice-card.high').length).toBe(0);
    root.querySelector<HTMLButtonElement>('.notice-card header button')!.click();fixture!.detectChanges();
    expect(root.querySelector('.risk-notice-outlet')).toBeNull();
  }));

  it('renders macro direction and employment count revisions outside the risk route',run(()=>{
    feed={...feed,notices:[
      {...notice('macro'),asset:'US10Y',metric:'US10Y',kind:'MACRO_CHANGE',evidence:{level:2,change_value:-20,change_unit:'bp',direction:'DOWN',source_at:'2026-10-16T12:30:00Z',source_age_seconds:9000}},
      {...notice('payroll'),asset:'JOBS',metric:'NFP_PAYROLL_CHANGE_SA',kind:'ECON_UPDATE',transition:'UPDATE',
        evidence:{actual:29,unit:'thousand_persons',previous_source_previous:133,previous:134}},
    ]};start();const text=fixture!.nativeElement.textContent;
    expect(text).toContain('宏观变动');expect(text).toContain('变动升级');expect(text).toContain('-20 bp');
    expect(text).toContain('来源 '+new Date('2026-10-16T12:30:00Z').toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}));
    expect(text).toContain('收到');expect(text).not.toContain('急跌升级');expect(text).toContain('非农就业 29 千人');
    expect(text).toContain('前值 133 → 134 千人');expect(text).not.toContain('29%');
  }));
});
