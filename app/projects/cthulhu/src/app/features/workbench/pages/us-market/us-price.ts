import {CommonModule} from '@angular/common';
import {HttpClient, HttpContext} from '@angular/common/http';
import {Component, inject, Input, OnChanges} from '@angular/core';
import {takeUntilDestroyed} from '@angular/core/rxjs-interop';
import {Subject, switchMap, of, catchError} from 'rxjs';
import {environment} from '../../../../../environments/environment';
import {SKIP_GLOBAL_ERROR_NOTIFICATION} from '../../../../core/errors/error-notification.interceptor';

const direction = {UP:'向上', DOWN:'向下', TRANSITION:'过渡', UNKNOWN:'待补齐'};
type Direction = keyof typeof direction;
type Point = {session:string; value:number; id:string; source:string; available_at:string};
type Line = {state:'WATCH'|'FAILED'|'HELD'; start:string; day:number; line:number};
type Trend = {period:number; ma:number|null; slope_pct:number|null; direction:Direction;
  missing:number; window:number; up?:number; down?:number; required:number};
type Report = {
  session:string; cutoff:string; edition:string; basis:string|null; daily_current:boolean;
  quote:Point|null; close:Point|null; vix:Point|null; history:Point[]; errors:Record<string,string>;
  price:{momentum:string;trends:Trend[]; count:number; r1:number|null; r20:number|null; r60:number|null;
    previous_r20:number|null; delta_pp:number|null; d63:number|null; h10:number|null; l10:number|null;
    breakout:Line|null; breakdown:Line|null};
  changes:{period:number; before:Direction; after:Direction}[];
};

@Component({
  standalone:true, selector:'app-us-price', imports:[CommonModule],
  templateUrl:'./us-price.html', styleUrls:['./us-price.scss'],
})
export class USPrice implements OnChanges {
  @Input({required:true}) day!: {session:string; preliminary:string; archive:string};
  @Input({required:true}) at!: string;
  private readonly http = inject(HttpClient);
  private readonly load = new Subject<void>();
  readonly direction = direction;
  readonly windows = ['短期','中期','长期'];
  readonly editions = [{key:'preliminary', title:'初报'}, {key:'archive', title:'归档时点'}, {key:'latest', title:'最新修订'}];
  readonly speeds:Record<string,string> = {FLAT:'持平',UNCHANGED:'速度不变',POSITIVE:'收益为正',NEGATIVE:'收益为负',
    TURNED_POSITIVE:'20 日收益转正',TURNED_NEGATIVE:'20 日收益转负',UP_FASTER:'上涨加速',UP_SLOWER:'上涨减速',
    DOWN_FASTER:'下跌加速',DOWN_SLOWER:'下跌减速',UNKNOWN:'动能待补齐'};
  readonly states = {WATCH:'观察中', FAILED:'已失效', HELD:'连续 3 日成立'};
  edition = 'latest';
  report?:Report;
  failed = false;
  path = '';
  constructor() {
    this.load.pipe(switchMap(() => this.http.get<Report>(environment.aegisApiBase+'/api/v1/research/us/report',{
      params:{session:this.day.session, edition:this.edition, as_of:this.at},
      context:new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION,true)
    }).pipe(catchError(()=>of(null)))),takeUntilDestroyed()).subscribe(r=>{
      this.failed = !r;
      if (!r) return;
      this.report = r;
      const series=r.history.slice(0,63).reverse().map(p=>p.value);
      const min=Math.min(...series), span=Math.max(...series)-min;
      this.path=series.length<2?'':series.map((v,i)=>[i*400/(series.length-1),span?76-(v-min)*70/span:41].join(',')).join(' ');
    });
  }
  pending(key:string) {
    return key!=='latest' && Date.parse(key==='archive'?this.day.archive:this.day.preliminary)>Date.parse(this.at);
  }
  ngOnChanges() { this.select(this.pending(this.edition)?'latest':this.edition); }
  select(key:string) {
    this.edition=key;
    this.report=undefined;
    this.failed=false;
    this.load.next();
  }
  fmt(value:number|null, unit='%') { return value===null?'—':value.toFixed(2)+unit; }
}
