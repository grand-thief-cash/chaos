import {CommonModule} from '@angular/common';
import {Component, Input, inject, DestroyRef} from '@angular/core';
import {HttpClient, HttpContext} from '@angular/common/http';
import {takeUntilDestroyed} from '@angular/core/rxjs-interop';
import {environment} from '../../../../../environments/environment';
import {SKIP_GLOBAL_ERROR_NOTIFICATION} from '../../../../core/errors/error-notification.interceptor';

type Breakout={state:string;opened:string;line:number;price_date:string|null;ended?:string;
  etf:boolean|null;outcomes:Record<string,number|null>};
type Row = {symbol:string; breakout?:{status:string;events:Breakout[]}; close:number|null; count:number; daily_pct?:number|null; rs20:number|null; rs60:number|null;
  medium:string; long:string; rank:number|null; status:string};
type Capture={days:number;strategy_pct:number|null;benchmark_pct:number|null;ratio_pct:number|null};
type Shadow={status:string;start?:string;end?:string;periods?:number;benchmark_nav?:number;
  costs?:{bp:number;nav:number;max_drawdown_pct:number;changes:number;up:Capture;down:Capture;
          unit?:{full:boolean;nav:number;exposure_pct:number;max_drawdown_pct:number;fills:number;costs:number}[];
          idle_days:number;idle_pct:number|null;
          comparisons:{omitted:string;nav:number;difference:number;drawdown_pct:number;blocked:number}[]}[]};
export type Structure = {shadow?:Shadow; session:string; source:string; version:string; status?:string; rows?:Row[];
  sec50:number|null; sec50_previous:number|null; sec50_delta:number|null; sec200:number|null;
  leaders:string[]|null; entered:string[]; exited:string[]; turnover:{status:string; pct?:number}};
type Bench = {evaluated:number; start:string; end:string;
  quality:{comparisons:{kind:string;window:number;count:number;pending:number;median_return:number|null;median_worst:number|null}[];
    swings:Record<string,{kind:string;day:string;known:string}[]>};
  counts:{prior:number; short:number; extra:number; held:number; lead:number};
  rallies:{session:string; low:number; close:number; returns:Record<string,number|null>; breach:string|null}[];
  breaks:{session:string; prior:boolean; short:boolean; extra:boolean; held:boolean|null; lead:number|null}[]};

@Component({
  standalone:true, selector:'app-us-structure', imports:[CommonModule], templateUrl:'./us-structure.html',
  styleUrls:['./us-structure.scss']
})
export class USStructure {
  @Input() observed?:Structure;
  @Input() tools=false;
  private readonly http=inject(HttpClient);
  private readonly destroy=inject(DestroyRef);
  private readonly url=environment.aegisApiBase+'/api/v1/research/us/';
  private disposed=false;
  constructor() {this.destroy.onDestroy(()=>this.disposed=true);}
  private context() { return new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION,true); }
  preview?:Structure;
  bench?:Bench;
  error='';
  benchError=false;
  checking=false;
  loading=false;
  readonly groups:Record<string,string>={prior:'原条件',short:'十日首破',extra:'仅新增'};
  readonly trend:Record<string,string>={UP:'向上',DOWN:'向下',UNKNOWN:'预热中',TRANSITION:'过渡'};
  readonly phases:Record<string,string>={WARMUP:'预热',NONE:'暂无突破',FAILED:'三日内失败',WATCH:'等待三日',HELD:'守住三日',ENDED:'已回落'};
  readonly reason:Record<string,string>={UNAVAILABLE:'行情接口暂不可用',MISSING:'没有合格的总回报输入',
    INVALID:'记录异常，已停止排名',STALE:'当日数据未到'};
  number(x:number|null|undefined, unit='') {return x==null?'—':x.toFixed(2)+unit;}
  reset() {this.preview=undefined;this.error='';}
  async review(file:File|undefined, source:string, license_id:string, approved:boolean) {
    this.reset();
    if(!file || !approved || !source.trim() || !license_id.trim() || file.size>2500000) {
      this.error='请选择不超过 2.5 MB 的文件，填写来源、许可并确认处理权限。'; return;
    }
    this.checking=true;
    let csv:string;
    try {csv=await file.text();} catch {this.error='文件无法读取';this.checking=false;return;}
    if(this.disposed) return;
    this.http.post<Structure>(this.url+'etf-preview',{csv,source:source.trim(),license_id:license_id.trim(),approved},
      {context:this.context()}).pipe(takeUntilDestroyed(this.destroy)).subscribe({
        next:r=>{this.preview=r;this.checking=false;},
        error:e=>{this.checking=false;this.error='校验未通过 · '+(typeof e.error?.detail==='string'?e.error.detail:'请检查文件和连接');}
      });
  }
  replay() {
    this.loading=true; this.benchError=false; this.bench=undefined;
    this.http.get<Bench>(this.url+'benchmark',{context:this.context()}).pipe(takeUntilDestroyed(this.destroy)).subscribe({
      next:r=>{this.bench=r;this.loading=false;},
      error:()=>{this.loading=false;this.benchError=true;}
    });
  }
}
