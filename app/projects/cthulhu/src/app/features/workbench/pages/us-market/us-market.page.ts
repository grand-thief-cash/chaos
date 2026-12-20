import {USTextCheck} from './us-text-check';
import {USOperator} from './us-operator';
import {USPractice} from './us-practice';
import {USQuality} from './us-quality';
import {USReview, Trial} from './us-review';
import {USStructure} from './us-structure';
import {USPrice} from './us-price';
import {CommonModule} from '@angular/common';
import {HttpClient, HttpContext} from '@angular/common/http';
import {Component, inject, OnInit, DestroyRef} from '@angular/core';
import {takeUntilDestroyed} from '@angular/core/rxjs-interop';
import {catchError, map, of, Subject, switchMap} from 'rxjs';
import {environment} from '../../../../../environments/environment';
import {SKIP_GLOBAL_ERROR_NOTIFICATION} from '../../../../core/errors/error-notification.interceptor';

const labels = {
  ON_TIME: '按时', LATE: '迟到', MISSING: '未到', PENDING: '未截止',
  RATE_LIMITED: '限流', INVALID: '记录异常', UNAVAILABLE: '连接失败', INCOMPLETE: '分页不全',
};
type Stream = 'quote' | 'spx' | 'vix';
type Arrival = {status: keyof typeof labels; available_at?: string; source_at?: string; id?: string};
type Day = Record<Stream, Arrival> & {
  session: string; close: string; preliminary: string; archive: string;
  vix_at_archive: string | null; quote_matches_first_daily: boolean | null;
};
interface Audit {
  as_of: string; calendar_version: string; sessions: Day[]; etf_pool: string[];
  summary: Record<Stream, {due:number; on_time:number|null; late:number|null; source:string; instrument:string}>;
  errors: Partial<Record<Stream, keyof typeof labels>>;
}

@Component({
  standalone: true,
  selector: 'app-us-market',
  imports: [USTextCheck, USOperator, CommonModule, USReview, USStructure, USPrice, USQuality, USPractice],
  templateUrl: './us-market.page.html',
  styleUrls: ['./us-market.page.scss'],
})
export class USMarketPage implements OnInit {
  private readonly http = inject(HttpClient);
  private readonly refresh = new Subject<void>();
  readonly environment = environment.production ? '生产环境' : '开发环境 · 仅验证功能';
  readonly streams: {key: Stream; title:string; cutoff:string}[] = [
    {key:'quote', title:'SPX 收盘后报价', cutoff:'收盘后 30 分钟'},
    {key:'spx', title:'SPX 日线', cutoff:'美东 20:30'},
    {key:'vix', title:'VIX 日线', cutoff:'美东 20:30'},
  ];
  readonly labels = labels;
  readonly symbols = {ON_TIME:'✓', LATE:'↗', MISSING:'–', PENDING:'…', RATE_LIMITED:'!', INVALID:'!', UNAVAILABLE:'!', INCOMPLETE:'!'};
  readonly samples = [
    ['SPY','https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-500-etf-trust-spy'],
    ['RSP','https://www.invesco.com/us/en/financial-products/etfs/invesco-sp-500-equal-weight-etf.html'],
    ['XLK','https://www.ssga.com/us/en/intermediary/etfs/state-street-technology-select-sector-spdr-etf-xlk'],
  ];
  days = 20;
  loading = false;
  failed = false;
  audit?: Audit;
  selected?: Day;
  comparable = 0;
  matched = 0;
  private readonly clocks = ['America/New_York','Asia/Shanghai'].map(timeZone =>
    new Intl.DateTimeFormat('sv-SE', {timeZone, year:'numeric', month:'2-digit',day:'2-digit',
      hour:'2-digit',minute:'2-digit',second:'2-digit', hourCycle:'h23'}));

  trial?:Trial;
  checkingTrial=false;
  trialFailed=false;
  checkTrial(){
    this.checkingTrial=true;
    this.trialFailed=false;
    this.trial=undefined;
    this.http.get<Trial>(environment.aegisApiBase+'/api/v1/research/us/trial',{
      context:new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION,true),
    }).pipe(catchError(()=>of(null))).subscribe(value=>{
      this.checkingTrial=false;
      if(value) this.trial=value;
      else this.trialFailed=true;
    });
  }
  constructor() {
    this.refresh.pipe(
      switchMap(() => this.http.get<Audit>(environment.aegisApiBase + '/api/v1/research/us/capabilities', {
        params: {days:this.days}, context:new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION,true),
      }).pipe(map(value => value.sessions?.length ? value : null),catchError(() => of(null)))),
      takeUntilDestroyed()
    ).subscribe(result => {
      this.loading = false;
      this.failed = !result;
      if (!result) return;
      this.audit = result;
      this.selected = result.sessions.find(d => d.session === this.selected?.session) ?? result.sessions[0];
      this.comparable = result.sessions.filter(d => d.quote_matches_first_daily !== null).length;
      this.matched = result.sessions.filter(d => d.quote_matches_first_daily === true).length;
    });
  }

  readonly inventoryLabels:Record<string,string> = {EMPTY:'无日线',RAW_ONLY:'仅原价',INVALID:'记录异常',
    UNAVAILABLE:'来源异常',UNREGISTERED:'未登记',AMBIGUOUS:'编号冲突',RATE_LIMITED:'限流'};
  inventory?:{session:string;window:number;rows:{symbol:string;exchange?:string;security_id?:number;
    status:string;count?:number;contiguous?:number;last?:string;close?:number}[]};
  checking=false;
  unavailable=false;
  private readonly destroyRef=inject(DestroyRef);

  checkInventory() {
    if(this.checking) return;
    this.inventory=undefined;
    this.checking=true;
    this.unavailable=false;
    this.http.get<NonNullable<typeof this.inventory>>(environment.aegisApiBase+'/api/v1/research/us/etf-inventory',{
      context:new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION,true)
    }).pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next:value=>{this.inventory=value;this.checking=false;},
      error:()=>{this.checking=false;this.unavailable=true;}
    });
  }

  ngOnInit() { this.reload(); }
  reload(days = this.days) {
    if (days !== this.days) this.audit = undefined;
    this.days = days;
    this.failed = false;
    this.loading = true;
    this.refresh.next();
  }

  time(value?: string, beijing = false): string {
    return value ? this.clocks[beijing ? 1 : 0].format(new Date(value)).slice(5) : '—';
  }
}
