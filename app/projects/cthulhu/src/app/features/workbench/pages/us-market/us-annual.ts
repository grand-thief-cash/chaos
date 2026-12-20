import {USValidation,Validation} from './us-validation';
import {Docket,USInquiries} from './us-inquiries';
import {CommonModule} from '@angular/common';
import {HttpClient,HttpContext} from '@angular/common/http';
import {Component,inject} from '@angular/core';
import {takeUntilDestroyed} from '@angular/core/rxjs-interop';
import {catchError,of,Subject,switchMap} from 'rxjs';
import {environment} from '../../../../../environments/environment';
import {SKIP_GLOBAL_ERROR_NOTIFICATION} from '../../../../core/errors/error-notification.interceptor';

interface Comparison {horizon:number;hits:number;days:number;model:number;average:number;previous:number;matched:number;pending:number;missing:number}
interface Cell {origin:string;target:string;count:number;total:number;excluded:number;bounds:number[]|null;quarters:number[][]}
interface Example {strategy:string;etf:string;session:string;symbol:string;rules:string;status:string;entry?:string;
  due?:string;remaining?:number;reason?:string;exit?:string;handoff?:string;band?:string;adverse?:number;snapshot:string;
  costs?:{bp:number;net:number;spy:number;excess:number;vs_hold:number;fees:number;drawdown:number;turnover:number}[]}
interface Block {signal:string;entry:string;state:string;release?:string;reentry?:string;delay?:number;
  before?:Record<string,{start:string;change:number;adverse:number}|null>;
  windows:Record<string,{status:string;remaining?:number;due?:string;avoided?:number;missed?:number;adverse?:number}>}
interface Arm {nav:number;difference:number;max_drawdown_pct:number;excluded_days:number;blocks:Block[]}
type PathMetric={net:number;drawdown:number;cost:number;exposure:number;turnover:number;vol:number;underwater:number;
  sharpe:number|null;sortino:number|null;tail:number;exits:number;early:number};
type PathCost={bp:number;risk_excess?:number;net:number;base:number;excess:number;spy:number;ma:number;avoided?:number;constituents:PathMetric[]};
interface ResearchPath{risk?:{start:string;end:string;trend:number;ma:number;annual:number}|null;
  kind:string;rules:string;start:string;snapshot:string;status:string;end?:string;remaining?:number;
  symbols?:string[];bounds?:number[];midpoint?:string;reason?:string;costs?:PathCost[]}
interface Annual {paths?:ResearchPath[];validation?:Validation;docket?:Docket;enabled:boolean;year:number;years:number[];coverage:Record<string,number>;expected:number;
  groups:{rules:string;days:number;directions:Record<string,number>;comparisons:Comparison[];matrix:Cell[]}[];
  warnings:{rules:string;market:string;days:number;original:number;expanded:number;extra:number;seen:number;
    recovered:number;lead1:number;lead2:number;windows:{session:string;worst:(number|null)[]}[]}[];
  experiments:Example[];
  credit:{missing:Record<string,number>;isolated:number;segments:{rules:string;start:string;end:string;
    studies:{bp:number;pressure_days:number;paths:Record<string,Arm>}[]}[]}}
@Component({standalone:true,selector:'app-us-annual',imports:[USValidation,USInquiries,CommonModule],
  templateUrl:'./us-annual.html',styleUrls:['./us-annual.scss']})
export class USAnnual {
  private http=inject(HttpClient);
  private years=new Subject<string>();
  data?:Annual;
  failed=false;
  loading=false;
  bp=5;
  etfOnly=false;
  labels:Record<string,string>={OK:'收盘可核',INVALID:'校验失败',MISSING:'未封存',LATE:'跨日补跑',STALE:'收盘未齐',
    TREND:'趋势',DEFENSE:'防御',SECTOR:'行业',UPPER:'上沿退出',LOWER:'下沿失守',REGIME:'状态结束',TIME:'到期退出',
    UP:'向上',DOWN:'向下',TRANSITION:'过渡',UNKNOWN:'待核',PULLBACK:'回调',REBOUND:'反弹',RANGE:'震荡',
    BREAKOUT:'突破',SHALLOW:'浅调',REGULAR:'常规调',MET:'支持',WATCH:'未满足',LOW_BREACH:'低点失守',
    TREND_DOWN:'标的中期向下',LINE_FAILED:'连续两日未守住突破线',EXPIRED:'到期',PRICE:'价格或方向',
    REVIEW:'系统事件审核',PARTICIPATION:'行业连续样本',SIGNAL:'候选状态',CREDIT:'信用读数',
    FROZEN:'冻结',CAUTION:'警惕',PENDING:'未成熟',INSUFFICIENT:'到期缺证',MATURE:'已成熟'};
  constructor(){
    this.years.pipe(switchMap(year=>this.http.get<Annual>(environment.aegisApiBase+'/api/v1/research/us/annual',
      {params:year?{year}:{},context:new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION,true)})
      .pipe(catchError(()=>of(null)))),takeUntilDestroyed()).subscribe(r=>{
        this.data=r??undefined;this.loading=false;this.failed=!r;
      });
  }
  load(year=''){
    this.loading=true;this.data=undefined;this.failed=false;
    this.years.next(year);
  }
  get experiments(){
    return this.data?.experiments.filter(r=>!this.etfOnly || r.etf==='MET')??[];
  }
  pct(v?:number|null){return v==null?'—':v.toFixed(2)+'%';}
  score(n:number,total:number){return total?n+'/'+total+' · '+this.pct(100*n/total):'无样本';}
  pathCost(row:ResearchPath){return row.costs?.find(v=>v.bp===this.bp);}
  cost(row:Example){return row.costs?.find(v=>v.bp===this.bp);}
}
