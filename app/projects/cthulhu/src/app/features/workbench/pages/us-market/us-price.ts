import {Cross,USInquiries} from './us-inquiries';
import {Opportunity, USOpportunities} from './us-opportunities';
import {Cycle, USCycle} from './us-cycle';
import {map} from 'rxjs';
import {USStructure, Structure} from './us-structure';
import {CommonModule} from '@angular/common';
import {HttpClient, HttpContext} from '@angular/common/http';
import {Pair, USMacroEvidence} from './us-macro-evidence';
type Revision={sha256:string;captured:string;rules:string;has_note:boolean};
import {Component, inject, Input, OnChanges, Output, EventEmitter} from '@angular/core';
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
type Outlook={direction:Direction; participation:string; credit:string; sector_count:number|null; equal_weight:number|null;
  counter:string; check:string; focus:string[]; urgent:string[]; hidden:number};
export type Question={title:string;topic:string;boundary:string;main:string;rival:string;test:string;invalidation:string;
  tags:string[];sources:{key:string;label:string;ref:string;symbol?:string;source?:string;published?:string;available?:string;locator?:string}[]};
export type Inquiry={question:Question;session:string;snapshot:string;version:string;rules:string;model:string;source?:string};
type Research={status:string;version:string;created:string;snapshot:string;hidden:number;
  audit?:{model:string;elapsed_ms:number;tokens?:number;calls?:number;session?:string;prompt:string};
  gaps?:string[];questions?:Question[]};
type Report = {
  outlook?:Outlook;
  opportunities?:Opportunity[]; cycle?:Cycle; rules?:string;
  session:string; cutoff:string; edition:string; basis:string|null; daily_current:boolean;
  quote:Point|null; close:Point|null; vix:Point|null; history:Point[]; errors:Record<string,string>;
  health?:{best:number; worst:number; missing:number};
  watches?:{status:string;trend?:boolean;trend_etf?:boolean;defense?:boolean;defense_etf?:boolean;equal_weight?:number;sector_count?:number};
  recovery?:{start:string;peak:string;high:number;low:number;low_day:string;elapsed:number;state:string;band:string};
  market:string; focus:string[]; flat?:{session:string; market:string; directions:Direction[]; leaving:(string|null)[]; h10:number|null; l10:number|null};
  volatility?:{level:string;change5:number|null;from_peak_pct:number|null};
  inquiries?:Cross;
  context?:{system_risk?:string;system_review?:{rules:number;active:number;overdue:number;complete:boolean;
    received?:string|null;digest?:string|null;invalid?:boolean};macro?:Pair[];etf:Structure;hy_error?:string;hy:{state:string;progress:number;peak_gap_bp?:number|null;relief_days?:number;relief?:boolean|null;session?:string;value?:number;delta_bp?:number|null;stale?:boolean};
    policy:{status:string;announced_at?:string;statement_url?:string;target_lower_percent?:number;target_upper_percent?:number;revision_count?:number}};
  price:{rv20:number|null;alerts:string[];strength:number|null;momentum:string;trends:Trend[]; count:number; r1:number|null; r20:number|null; r60:number|null;
    previous_r20:number|null; delta_pp:number|null; d63:number|null; h10:number|null; l10:number|null;
    breakout:Line|null; breakdown:Line|null};
  changes:{period:number; before:Direction; after:Direction}[];
};

@Component({
  standalone:true, selector:'app-us-price', imports:[USInquiries,CommonModule, USMacroEvidence, USStructure, USCycle, USOpportunities],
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
  readonly notes:Record<string,string>={SYSTEM:'系统性风险已确认',BF:'底部判断失效',TF:'顶部判断失效',FROZEN:'信用冻结',CAUTION:'信用警惕',
    B4:'底部进入 B4',B5:'底部进入 B5',B6:'底部进入 B6',T4:'顶部进入 T4',T5:'顶部进入 T5',T6:'顶部进入 T6',
    NARROW:'行业与等权同步偏弱',ROTATION:'领先行业变化',FEED:'来源异常，先核对数据',STALE:'当日正式收盘尚未确认',DIRECTION:'趋势方向发生变化',SUPPORT:'支撑或日跌幅触发观察',BREAKOUT:'首次突破十日高点',BREAKOUT_FAILED:'突破失效',BREAKDOWN_FAILED:'破位后收复',BREAKOUT_HELD:'连续三日站上突破线',BREAKDOWN_HELD:'连续三日低于破位线'};
  readonly risk:Record<string,string>={FROZEN:'冻结新增',CAUTION:'警惕，暂停新增',UNKNOWN:'待核',NORMAL:'常规',ELEVATED:'偏高',HIGH:'高',EXTREME:'极高'};
  readonly windows = ['短期','中期','长期'];
  readonly editions = [{key:'preliminary', title:'封存初报'}, {key:'archive', title:'封存归档'}, {key:'revision',title:'封存修订'}, {key:'latest', title:'当前重算'}];
  readonly speeds:Record<string,string> = {FLAT:'持平',UNCHANGED:'速度不变',POSITIVE:'收益为正',NEGATIVE:'收益为负',
    TURNED_POSITIVE:'20 日收益转正',TURNED_NEGATIVE:'20 日收益转负',UP_FASTER:'上涨加速',UP_SLOWER:'上涨减速',
    DOWN_FASTER:'下跌加速',DOWN_SLOWER:'下跌减速',UNKNOWN:'动能待补齐'};
  readonly states = {WATCH:'观察中', FAILED:'已失效', HELD:'连续 3 日成立'};
  edition = 'latest';
  report?:Report;
  failed = false;
  @Output() review=new EventEmitter<Inquiry>();
  research?:Research;
  readonly researchStates:Record<string,string>={HERMES:'Hermes Agent · 待人工验证',TEMPLATE:'规则模板',
    UNAVAILABLE:'模型未响应 · 规则模板',CONFLICT:'模型输出未通过 · 规则模板',
    INSUFFICIENT:'暂无符合条件的线索',INVALID:'附注核验失败，已隐藏',MISSING:'尚无可核验附注'};
  readonly tags:Record<string,string>={FEW_SECTORS:'至多 6 个行业在均线上方',BROAD_SECTORS:'至少 8 个行业在均线上方',
    MIXED_SECTORS:'7 个行业在均线上方',EQUAL_LAGS:'等权落后至少 2 pp',EQUAL_LEADS:'等权未落后',EQUAL_MIXED:'等权落后不足 2 pp',
    INDEX_UP:'指数中期向上',INDEX_DOWN:'指数中期向下',INDEX_TRANSITION:'指数处于过渡期',GROWTH_LEADS:'成长代理较强',
    SMALL_LEADS:'小盘代理较强',ANNOUNCED_HIKE:'公告上调',ANNOUNCED_CUT:'公告下调',ANNOUNCED_HOLD:'公告维持',
    NO_MATCHED_CREDIT:'同期信用缺证',WIDENING:'利差扩大',NOT_WIDER:'利差未扩大',VOL_RISING:'VIX 上升',VOL_FALLING:'VIX 下降',
    OPPOSING_ORDER_CUES:'订单措辞相反',UNVERIFIED:'可比性待核'};
  readonly participation:Record<string,string>={BROAD:'较广',NARROW:'收窄',MIXED:'不一致',UNKNOWN:'待核'};
  readonly challenges:Record<string,string>={SHORT_HISTORY:'收盘历史不足',NARROW:'行业参与偏少且等权落后，指数上涨可能不广泛',
    REPAIR:'多数行业已站上均线，指数跌势可能未覆盖多数行业',MISSING_ETF:'缺少同日行业或等权证据',
    TREND_RISK:'若跌破支撑，原有升势需复核',BOUNCE:'若收复均线，原有跌势需复核',UNSETTLED:'方向尚未确立'};
  readonly next:Record<string,string>={CLOSE:'等待当日正式收盘与连续样本',PARTICIPATION:'检查行业参与和等权能否同步改善',
    RESTORE:'检查是否收复均线并持续',CREDIT:'核对利差和连续缓解天数',SUPPORT:'观察十日低点能否守住',CONFIRM:'等待均线与斜率同向确认'};
  propose(question:Question){
    const r=this.report, study=this.research;
    if(!r || !study || study.snapshot!==this.fingerprint)return;
    this.review.emit({question,session:r.session,snapshot:study.snapshot,version:study.version,
      rules:r.rules || '未知',model:study.status==='HERMES' && study.audit?
        study.audit.model+' / '+study.audit.session+' / '+study.audit.prompt:'规则模板',
      source:question.sources.find(s=>s.source)?.source});
  }
  participationDelta(r:Report){
    const etf=r.context?.etf;
    if(r.outlook?.sector_count==null || etf?.sec50_previous==null)return '行业变化待核';
    const delta=r.outlook.sector_count-etf.sec50_previous;
    return delta===0?'行业数持平':'行业数'+(delta>0?'增加 ':'减少 ')+Math.abs(delta)+' 个';
  }
  priceWatch(r:Report){
    return r.opportunities?.filter(t=>t.layers?.some(l=>l.price===true)).map(t=>t.symbol) ?? [];
  }
  count(r:Report,state:string){
    return r.opportunities?.filter(t=>t.decisions.some(d=>d.strategy!=='CORE' && d.state===state)).length;
  }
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
      ['系统事件审核',this.reviewStatus(a),this.reviewStatus(b)],
      ['信用状态',a.context?.hy?.state,b.context?.hy?.state],
      ['行情依据编号',a.close?.id,b.close?.id],
    ].filter(v=>v[1]!==v[2]);
  }
  revisions:Revision[]=[];
  requested='';
  fingerprint='';
  recalc=false;
  path = '';
  constructor() {
    this.load.pipe(switchMap(()=>{
      const base=environment.aegisApiBase+'/api/v1/research/us/';
      const context=new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION,true);
      const params:Record<string,string>={session:this.day.session,edition:this.edition};
      if(this.requested)params['fingerprint']=this.requested;
      if(this.edition!=='latest' && !this.recalc){
        return this.http.get<{report:Report;brief?:Brief;research?:Research;captured:string;sha256:string;revisions?:Revision[]}>(base+'snapshot',{params,context})
          .pipe(map(saved=>{
            if(this.requested && saved.sha256!==this.requested)return null;
            this.revisions=saved.revisions || [];
            this.research=saved.research;
            if(this.research?.audit && this.research.snapshot!==saved.sha256)this.research=undefined;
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
  select(key:string,recalc=false,hash='') {
    this.requested=key==='revision'?hash:'';
    this.revisions=[];
    this.original=recalc&&this.captured?this.report:undefined;
    this.research=undefined;this.brief=undefined;this.captured='';this.fingerprint='';this.recalc=recalc;
    this.edition=key;
    this.report=undefined;
    this.failed=false;
    this.load.next();
  }
  reviewStatus(report:Report){
    const ctx=report.context;
    if(ctx?.system_risk==='CONFIRMED')return '中断仍生效';
    if(ctx?.system_review?.invalid)return '记录校验失败';
    if(ctx?.system_risk==='CLEAR' && ctx.system_review?.complete)return '当日复核通过';
    return '待核';
  }
  fmt(value:number|null|undefined, unit='%') { return value==null?'—':value.toFixed(2)+unit; }
}
