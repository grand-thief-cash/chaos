import { USRiskDashboardComponent } from '../components/us-risk-dashboard.component';
import { MarketMiniTrendComponent } from '../components/market-mini-trend.component';
import { cardTrend, CardTrend } from '../models/card-trend';
import { riskLabel, assetLabel } from '../models/unified-risk.model';
import { CommonModule } from '@angular/common';
import { Component, DestroyRef, Input, OnInit, inject } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { BehaviorSubject, Subject, catchError, combineLatest, exhaustMap, filter, finalize, merge, of, switchMap, timer } from 'rxjs';
import { NgxEchartsModule } from 'ngx-echarts';
import type { EChartsOption } from 'echarts';
import { USRiskApiService } from '../services/us-risk-api.service';
import { USRiskNoticeStore } from '../services/us-risk-notice-store.service';
import { CPIRelease, USChartSeries, USMacroFactor, USMarketChannel, USNotice, USObservation, USRiskOverview } from '../models/us-risk.model';
import { NOTICE_GROUP_LABELS, noticeName, noticeReleaseUnit, noticeTransition, policyAction } from '../models/us-risk-notice-text';

interface NoticeBundle { session: string; label: string; received: string; events: USNotice[]; }
const CPI_METRICS = [
  ['CPI_HEADLINE_YOY_NSA', '总体同比'], ['CPI_HEADLINE_MOM_SA', '总体环比'],
  ['CPI_CORE_YOY_NSA', '核心同比'], ['CPI_CORE_MOM_SA', '核心环比'],
];

@Component({
  selector: 'app-us-market-risk-panel', standalone: true,
  imports: [CommonModule, NgxEchartsModule,USRiskDashboardComponent,MarketMiniTrendComponent],
  templateUrl: './us-market-risk.panel.html',
  styleUrls: ['./us-market-risk.panel.scss'],
})
export class USMarketRiskPanelComponent implements OnInit {
  @Input() macroOnly = false;
  riskLabel=riskLabel; assetLabel=assetLabel;
  cardTrends:Record<string,CardTrend|null>={};
  collecting=false; collectionMessage='';
  collectInputs():void {
    if(this.collecting)return;this.collecting=true;this.collectionMessage='';
    this.api.refreshInputs().pipe(takeUntilDestroyed(this.destroy),finalize(()=>this.collecting=false)).subscribe({next:()=>{this.collectionMessage='采集完成';this.refresh();},error:()=>this.collectionMessage='采集失败，点击重试'});
  }
  gaugeAngle(level:string):number {return ({NORMAL:-65,WATCH:0,HIGH:65,RECOVERING:0} as Record<string,number>)[level] || 0;}
  pressureRows(signal: import('../models/unified-risk.model').UnifiedRiskSignal) {
    return ['SPX','NDX','SOX'].map(asset=>({asset,quote:this.data?.market_channels.find(c=>c.asset===asset)?.quote,evidence:signal.evidence.find(e=>e.asset===asset && e.kind==='DAILY_STATE') || signal.evidence.find(e=>e.asset===asset)}));
  }
  vixLabel(signal?:string):string {return ({RISING_SHARPLY:'波动显著上升',FALLING_SHARPLY:'波动明显回落',STABLE:'波动变化较小'} as Record<string,string>)[signal || ''] || '等待行情';}

  private readonly api = inject(USRiskApiService);
  private readonly destroy = inject(DestroyRef);
  private readonly refreshRequests = new Subject<void>();
  private readonly trendRequests = new BehaviorSubject({metric:'SPX', frequency:'daily' as 'daily'|'quote', days:90});
  private readonly noticeStore = inject(USRiskNoticeStore);
  data: USRiskOverview|null = null;
  private overviewReceivedTick: number|null = null;
  loading = false; error = ''; trendError = ''; trendLoading = false;
  chart: EChartsOption|null = null;
  trend: USChartSeries|null = null;
  selectedMetric = 'SPX'; selectedDays = 90;
  selectedFrequency: 'daily'|'quote'|null = null;
  get chartMetrics(): string[] {return this.macroOnly?['VIX','US10Y','US2Y','US30Y','BRENT','DXY']:['SPX','NDX','SOX','VIX','BRENT','US2Y','US10Y','US30Y','DXY'];}

  ngOnInit(): void {
    if (this.macroOnly) {this.selectedMetric='US10Y';this.requestTrend();}
    merge(timer(0,60000), this.refreshRequests).pipe(
      filter(() => !document.hidden),
      exhaustMap(() => {
        this.loading=true;
        return this.api.getOverview().pipe(
          catchError(() => {this.error='更新暂未成功，已保留上次数据';return of(null);}),
          finalize(() => this.loading=false),
        );
      }),
      takeUntilDestroyed(this.destroy),
    ).subscribe(result => {if (result) {
      const previousFrequency=this.frequency;this.data=result;this.overviewReceivedTick=performance.now();this.error='';
      if (this.frequency!==previousFrequency) {this.selectedDays=this.defaultDays(this.frequency);this.chart=null;this.trend=null;this.requestTrend();}
    }});
    merge(timer(0,300000),this.refreshRequests).pipe(
      filter(()=>!document.hidden),
      exhaustMap(()=>this.api.getCardSeries()),takeUntilDestroyed(this.destroy),
    ).subscribe(results=>{for(const [metric,data] of Object.entries(results))if(data)this.cardTrends[metric]=cardTrend(data);});
    combineLatest([this.trendRequests,timer(0,300000)]).pipe(
      filter(() => !document.hidden),
      switchMap(([selection]) => {
        this.trendLoading=true;
        return this.api.getSeries(selection.metric,selection.frequency,selection.days).pipe(
          catchError(() => {this.trendError='趋势暂未更新';return of(null);}),
          finalize(() => this.trendLoading=false),
        );
      }),
      takeUntilDestroyed(this.destroy),
    ).subscribe(result => {if (result) {this.trend=result;this.chart=result.streams.some(s=>s.points.length)?this.chartOption(result):null;this.trendError='';}});
  }

  refresh(): void {this.refreshRequests.next();this.requestTrend();}
  chooseMetric(metric: string): void {
    this.selectedMetric=metric;this.selectedFrequency=null;this.selectedDays=this.defaultDays(this.frequency);
    this.chart=null;this.trend=null;this.requestTrend();
  }
  chooseDays(days: number): void {this.selectedDays=days;this.chart=null;this.trend=null;this.requestTrend();}
  private requestTrend(): void {this.trendRequests.next({metric:this.selectedMetric,frequency:this.frequency,days:this.selectedDays});}
  private defaultDays(frequency: 'daily'|'quote'): number {return frequency==='quote'?(this.macroOnly?7:1):90;}
  get frequency(): 'daily'|'quote' {
    if (this.selectedFrequency) return this.selectedFrequency;
    if (['BRENT','DXY'].includes(this.selectedMetric)) return 'quote';
    return this.data?.macro_factors.find(f=>f.code===this.selectedMetric)?.latest?.frequency==='quote'?'quote':'daily';
  }
  get isRate(): boolean {return ['US2Y','US10Y','US30Y'].includes(this.selectedMetric);}
  chooseFrequency(frequency: 'daily'|'quote'): void {
    this.selectedFrequency=frequency;this.selectedDays=this.defaultDays(frequency);
    this.chart=null;this.trend=null;this.requestTrend();
  }
  get windows(): number[] {return this.frequency==='quote'?[1,7,30]:[30,90,365];}
  name(code: string): string {
    return ({VIX:'VIX 波动率',SPX:'标普 500',NDX:'纳斯达克 100',SOX:'半导体',BRENT:'Brent 原油',US2Y:'美国 2 年国债',US10Y:'美国 10 年国债',US30Y:'美国 30 年国债',DXY:'美元指数 DXY',CPI:'美国 CPI'} as Record<string,string>)[code] || code;
  }
  unit(unit: string): string {return ({percent:'%',index_points:'点',usd_per_share:'USD/股',usd_per_barrel:'USD/桶',bp:'bp',thousand_persons:'千人'} as Record<string,string>)[unit] || unit;}
  number(value: number|null|undefined, digits=2): string {return value===null || value===undefined || !Number.isFinite(value)?'—':value.toLocaleString('en-US',{minimumFractionDigits:digits,maximumFractionDigits:digits});}
  change(value: number|null|undefined, unit='%'): string {return value===null || value===undefined || !Number.isFinite(value)?'—':`${value>0?'+':''}${this.number(value)} ${this.unit(unit)}`;}
  sourceAge(row: USObservation|null|undefined): string {
    if (row?.frequency!=='quote' || !row.source_at || !this.data?.as_of) return '';
    const source=Date.parse(row.source_at), snapshot=Date.parse(this.data.as_of);
    if (!Number.isFinite(source) || !Number.isFinite(snapshot)) return '';
    // Anchor to server time; browser clock/timezone and failed refreshes must
    // not make an old quote look new. performance.now advances monotonically.
    const elapsed=this.overviewReceivedTick===null?0:Math.max(0,performance.now()-this.overviewReceivedTick);
    const seconds=Math.floor((snapshot+elapsed-source)/1000);
    if (seconds<0) return '';
    if (seconds<60) return '距今不足1分钟';
    if (seconds<3600) return `距今${Math.floor(seconds/60)}分钟`;
    if (seconds<86400) return `距今${Math.floor(seconds/3600)}小时${Math.floor(seconds%3600/60)?Math.floor(seconds%3600/60)+'分':''}`;
    return `距今${Math.floor(seconds/86400)}天${Math.floor(seconds%86400/3600)?Math.floor(seconds%86400/3600)+'小时':''}`;
  }
  level(ch: USMarketChannel): string {
    if (ch.has_current_session_quote && ch.quote_acute_pressure) return 'high';
    if (ch.daily_state?.active) return ch.daily_state.level===2?'high':'watch';
    return ch.has_current_session_quote && ch.quote_daily_pressure?'watch':'neutral';
  }
  stateLabel(ch: USMarketChannel): string {
    if (ch.has_current_session_quote && ch.quote_acute_pressure) return '报价日急跌';
    if (ch.daily_state?.warmup) return '日线积累中';
    if (ch.daily_state?.active) return ch.daily_state.phase==='RECOVERING'?'修复中':ch.daily_state.level===2?'高压力':'持续压力';
    if (ch.has_current_session_quote && ch.quote_daily_pressure) return '日跌幅越线';
    if (ch.daily_state && ch.daily_state.session < (this.data?.calendar.completed_session || '')) return '日线待更新';
    return ch.daily_state?'未越观察线':ch.quote?'行情已更新':'等待行情';
  }
  movementLabel(factor: USMacroFactor): string {
    if (!factor.latest) return '等待观测';
    if (!['CURRENT_SESSION','AFTER_CASH_REFERENCE'].includes(factor.status)) return '旧观测 · 待更新';
    if (!factor.movement) return '缺少可比日变动';
    return factor.movement.level===2?'最新日变动较大':factor.movement.level===1?'最新日变动明显':'最新日变动未越线';
  }
  movementLevel(factor: USMacroFactor): number {
    return ['CURRENT_SESSION','AFTER_CASH_REFERENCE'].includes(factor.status)?factor.movement?.level || 0:0;
  }
  contextFor(code: string) {return this.data?.macro_contexts?.find(c=>c.code===code);}
  recentMacroNotice(code: string): USNotice|undefined {
    if (!this.data) return undefined;
    const latest=this.data.macro_factors.find(f=>f.code===code)?.latest?.observation_date || '';
    const reference=this.data.macro_context_session || this.data.expected_session;
    const session=latest>reference?latest:reference;
    const day=new Date(session+'T12:00:00Z');
    day.setUTCDate(day.getUTCDate()-(day.getUTCDay()+6)%7);
    const start=day.toISOString().slice(0,10);
    // A dismissed popup does not erase the recorded fact from a metric card.
    return this.data.notices.filter(e=>e.kind==='MACRO_CHANGE' && e.asset===code && e.source_session>=start && e.source_session<=session)
      .sort((a,b)=>b.source_session.localeCompare(a.source_session)||Date.parse(b.received_at)-Date.parse(a.received_at))[0];
  }
  recentMarketNotice(asset: string): USNotice|undefined {
    if (!this.data) return undefined;
    const session=this.data.macro_context_session || this.data.expected_session, day=new Date(session+'T12:00:00Z');
    day.setUTCDate(day.getUTCDate()-(day.getUTCDay()+6)%7);
    const start=day.toISOString().slice(0,10);
    return this.data.notices.filter(e=>e.asset===asset && (!e.kind || e.kind==='INTRADAY')
      && ['OPEN','UPGRADE'].includes(e.transition) && e.source_session>=start && e.source_session<=session)
      .sort((a,b)=>b.source_session.localeCompare(a.source_session)||Date.parse(b.received_at)-Date.parse(a.received_at))[0];
  }
  get cpi(): USMacroFactor|undefined {return this.data?.macro_factors.find(f=>f.code==='CPI');}
  get macros(): USMacroFactor[] {return this.data?.macro_factors.filter(f=>f.code!=='CPI') || [];}
  get cpiRows(): {label:string; release:CPIRelease|undefined}[] {
    return CPI_METRICS.map(([metric,label])=>({label,release:this.cpi?.releases?.find(r=>r.metric===metric)}));
  }
  get cpiHeadline(): CPIRelease|undefined {return this.cpi?.releases?.find(r=>r.metric==='CPI_HEADLINE_YOY_NSA');}
  get nextCPI(): CPIRelease|undefined {return this.data?.upcoming_releases[0];}
  get pendingCPI(): boolean {return !!this.data?.pending_releases.length;}
  get jobsRows(): {label:string; digits:number; release:CPIRelease|undefined}[] {
    return [{label:'非农（千人）',digits:0,release:this.data?.employment?.releases.find(r=>r.metric==='NFP_PAYROLL_CHANGE_SA')},
      {label:'失业率（%）',digits:1,release:this.data?.employment?.releases.find(r=>r.metric==='UNEMPLOYMENT_RATE_SA')}];
  }
  get payroll(): CPIRelease|undefined {return this.jobsRows[0].release;}
  get nextJobs(): CPIRelease|undefined {return this.data?.employment?.upcoming[0];}
  get policyDecision() {return this.data?.policy?.latest;}
  policyAction = policyAction;
  get bundles(): NoticeBundle[] {
    const groups=new Map<string,NoticeBundle>();
    for (const event of this.data?.notices || []) {
      if (this.macroOnly && (!event.kind || event.kind==='INTRADAY')) continue;
      if (this.noticeStore.isDismissed(event.notice_id)) continue;
      const kind=event.kind || 'DAILY_CLOSE';
      const key=kind+'|'+(event.scheduled_at || event.source_session);
      let group=groups.get(key);
      if (!group) {group={session:event.source_session,label:NOTICE_GROUP_LABELS[kind] || kind,received:event.received_at,events:[]};groups.set(key,group);}
      group.events.push(event);
      if (new Date(event.received_at)>new Date(group.received)) group.received=event.received_at;
    }
    return [...groups.values()].sort((a,b)=>new Date(b.received).getTime()-new Date(a.received).getTime());
  }
  dismiss(bundle: NoticeBundle): void {
    this.noticeStore.dismiss(bundle.events);
  }
  get hasDismissed(): boolean {return !!this.data?.notices.some(e=>this.noticeStore.isDismissed(e.notice_id));}
  restoreNotices(): void {this.noticeStore.restore();}
  transition = noticeTransition;
  eventName = noticeName;
  releaseUnit = noticeReleaseUnit;
  releaseDigits(event: USNotice): number {return this.releaseUnit(event)==='%'?1:0;}
  get sourceProblems(): string[] {
    return [...Object.keys(this.data?.source_errors || {}),...Object.keys(this.data?.daily_worker?.errors || {}),...Object.keys(this.data?.event_worker?.errors || {})];
  }
  private chartOption(result: USChartSeries): EChartsOption {
    const daily=result.frequency==='daily';
    const dates=[...new Set(result.streams.flatMap(s=>s.points.map(p=>daily?p.date:p.source_at!)))].sort();
    return {textStyle:{fontFamily:'"Microsoft YaHei","Noto Sans SC",sans-serif'},color:['#1677ff','#9c6ade','#d46b08'],tooltip:{trigger:'axis'},legend:{bottom:0},
      grid:{left:64,right:24,top:24,bottom:70},
      xAxis:daily?{type:'category',data:dates,axisLabel:{formatter:(v:string)=>v.slice(5)}}:{type:'time'},
      yAxis:{type:'value',scale:true,name:this.unit(result.streams[0]?.unit || '')},
      dataZoom:[{type:'inside'},{type:'slider',bottom:28,height:16}],
      series:result.streams.map(s=>{
        const byDate=new Map(s.points.map(p=>[p.date,p.value]));
        return {name:`${s.provider_identity} · ${s.source}`,type:'line' as const,showSymbol:s.points.length<3,
          connectNulls:false,sampling:'lttb' as const,
          data:daily?dates.map(d=>byDate.get(d)??null):s.points.map(p=>[p.source_at!,p.value])};
      })};
  }
}
