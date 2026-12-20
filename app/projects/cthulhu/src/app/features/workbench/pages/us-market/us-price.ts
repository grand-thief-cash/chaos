import {Opportunity, USOpportunities} from './us-opportunities';
import {Cycle, USCycle} from './us-cycle';
import {map} from 'rxjs';
import {USStructure, Structure} from './us-structure';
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
type Brief = {status:string; created?:string; model?:string; elapsed_ms?:number; version:string;
  direction:Direction; cards:{code:string; refs:string[]}[]};
type Report = {
  opportunities?:Opportunity[]; cycle?:Cycle; rules?:string;
  session:string; cutoff:string; edition:string; basis:string|null; daily_current:boolean;
  quote:Point|null; close:Point|null; vix:Point|null; history:Point[]; errors:Record<string,string>;
  health?:{best:number; worst:number; missing:number};
  watches?:{status:string;trend?:boolean;trend_etf?:boolean;defense?:boolean;defense_etf?:boolean;equal_weight?:number;sector_count?:number};
  recovery?:{start:string;peak:string;high:number;low:number;low_day:string;elapsed:number;state:string;band:string};
  market:string; focus:string[]; flat?:{session:string; market:string; directions:Direction[]; leaving:(string|null)[]; h10:number|null; l10:number|null};
  volatility?:{level:string;change5:number|null;from_peak_pct:number|null};
  context?:{etf:Structure;hy_error?:string;hy:{state:string;progress:number;peak_gap_bp?:number|null;relief_days?:number;relief?:boolean|null;session?:string;value?:number;delta_bp?:number|null;stale?:boolean};
    policy:{status:string;announced_at?:string;statement_url?:string;target_lower_percent?:number;target_upper_percent?:number;revision_count?:number}};
  price:{rv20:number|null;alerts:string[];strength:number|null;momentum:string;trends:Trend[]; count:number; r1:number|null; r20:number|null; r60:number|null;
    previous_r20:number|null; delta_pp:number|null; d63:number|null; h10:number|null; l10:number|null;
    breakout:Line|null; breakdown:Line|null};
  changes:{period:number; before:Direction; after:Direction}[];
};

@Component({
  standalone:true, selector:'app-us-price', imports:[CommonModule, USStructure, USCycle, USOpportunities],
  templateUrl:'./us-price.html', styleUrls:['./us-price.scss'],
})
export class USPrice implements OnChanges {
  @Input({required:true}) day!: {session:string; preliminary:string; archive:string};
  @Input({required:true}) at!: string;
  private readonly http = inject(HttpClient);
  private readonly load = new Subject<void>();
  readonly direction = direction;
  state(value?:boolean|null) {return value==null?'待核':value?'满足':'未满足';}
  readonly market:Record<string,string>={UP:'中期上涨',DOWN:'中期下跌',PULLBACK:'中期上涨中的短线回调',REBOUND:'下跌趋势中的反弹',RANGE:'区间震荡',TRANSITION:'趋势切换中',UNKNOWN:'中期样本不足'};
  readonly notes:Record<string,string>={FEED:'来源异常，先核对数据',STALE:'当日正式收盘尚未确认',DIRECTION:'趋势方向发生变化',SUPPORT:'支撑或日跌幅触发观察',BREAKOUT:'首次突破十日高点',BREAKOUT_FAILED:'突破失效',BREAKDOWN_FAILED:'破位后收复',BREAKOUT_HELD:'连续三日站上突破线',BREAKDOWN_HELD:'连续三日低于破位线'};
  readonly risk:Record<string,string>={FROZEN:'冻结新增',CAUTION:'警惕，暂停新增',UNKNOWN:'待核',NORMAL:'常规',ELEVATED:'偏高',HIGH:'高',EXTREME:'极高'};
  readonly windows = ['短期','中期','长期'];
  readonly editions = [{key:'preliminary', title:'封存初报'}, {key:'archive', title:'封存归档'}, {key:'latest', title:'最新修订'}];
  readonly speeds:Record<string,string> = {FLAT:'持平',UNCHANGED:'速度不变',POSITIVE:'收益为正',NEGATIVE:'收益为负',
    TURNED_POSITIVE:'20 日收益转正',TURNED_NEGATIVE:'20 日收益转负',UP_FASTER:'上涨加速',UP_SLOWER:'上涨减速',
    DOWN_FASTER:'下跌加速',DOWN_SLOWER:'下跌减速',UNKNOWN:'动能待补齐'};
  readonly states = {WATCH:'观察中', FAILED:'已失效', HELD:'连续 3 日成立'};
  edition = 'latest';
  report?:Report;
  failed = false;
  brief?:Brief;
  readonly reviewStates:Record<string,string>={OFF:'规则顺序',VERIFIED:'模型排序已核验',CONFLICT:'模型冲突 · 已恢复规则顺序',
    UNAVAILABLE:'模型不可用 · 使用规则顺序',INVALID:'解读校验失败 · 使用规则顺序'};
  readonly questions:Record<string,string[]>={
    STALE:['核对当日收盘','旧收盘无法证实当天走势。','核实正式收盘的可用时间，再比较修订版。'],
    INVALIDATED:['原顶底结论失效','价格已越过锁定极值。','查阅该轮冻结线，保留原判断，等待独立新轮次。'],
    TREND:['趋势是否延续','短期反向变化也可能只是波动。','对照后续收盘与 50 日均线斜率及确认天数。'],
    PARTICIPATION:['上涨或下跌是否广泛','指数方向可能只反映少数权重股。','核对行业参与和等权强弱，缺成分证据时保留待核。'],
    VOLATILITY:['波动是否同步','波动变化也可能来自短期避险。','先核对观察日，再结合后续波动和信用变化复核。']};
  citation(id:string){
    return [this.report?.close,this.report?.vix].find(p=>p?.id===id);
  }
  captured='';
  original?:Report;
  get changes(){
    const a=this.original,b=this.report;
    if(!a || !b || a.session!==b.session)return [];
    return [
      ['规则版本',a.rules,b.rules],['价格依据日',a.basis,b.basis],
      ['主行情',this.market[a.market],this.market[b.market]],
      ['收盘',a.close?.value,b.close?.value],['动能变化',a.price?.delta_pp,b.price?.delta_pp],
      ['行业参与',a.context?.etf?.sec50,b.context?.etf?.sec50],
      ['信用状态',a.context?.hy?.state,b.context?.hy?.state],
      ['行情依据编号',a.close?.id,b.close?.id],
    ].filter(v=>v[1]!==v[2]);
  }
  fingerprint='';
  recalc=false;
  path = '';
  constructor() {
    this.load.pipe(switchMap(()=>{
      const base=environment.aegisApiBase+'/api/v1/research/us/';
      const context=new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION,true);
      const params={session:this.day.session,edition:this.edition};
      if(this.edition!=='latest' && !this.recalc){
        return this.http.get<{report:Report;brief?:Brief;captured:string;sha256:string}>(base+'snapshot',{params,context})
          .pipe(map(saved=>{
            this.brief=saved.brief;this.captured=saved.captured;
            this.fingerprint=saved.sha256;
            return saved.report;
          }),catchError(()=>of(null)));
      }
      return this.http.get<Report>(base+'report',{params:{...params,as_of:this.at},context})
        .pipe(catchError(()=>of(null)));
    }),takeUntilDestroyed()).subscribe(r=>{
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
  select(key:string,recalc=false) {
    this.original=recalc&&this.captured?this.report:undefined;
    this.brief=undefined;this.captured='';this.fingerprint='';this.recalc=recalc;
    this.edition=key;
    this.report=undefined;
    this.failed=false;
    this.load.next();
  }
  fmt(value:number|null|undefined, unit='%') { return value==null?'—':value.toFixed(2)+unit; }
}
