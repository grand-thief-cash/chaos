import {USAnnual} from './us-annual';
import {CommonModule} from '@angular/common';
import {Component, inject} from '@angular/core';
import {HttpClient, HttpContext} from '@angular/common/http';
import {takeUntilDestroyed} from '@angular/core/rxjs-interop';
import {Subject, catchError, of, switchMap} from 'rxjs';
import {environment} from '../../../../../environments/environment';
import {SKIP_GLOBAL_ERROR_NOTIFICATION} from '../../../../core/errors/error-notification.interceptor';

type Result = {status:string; remaining?:number; due?:string; return_pct?:number;
  worst_pct?:number; best_pct?:number; breach?:string|null};
type Signal = {symbol?:string; decision?:string; blockers?:string[]; change?:string; kind:string; layer:string; session:string; rules:string; snapshot:string;
  round?:string; anchor?:number; windows:Record<string,Result>};
type Journal = {enabled:boolean; version:string; coverage:Record<string,number>; total:number;
  monthly:{month:string; rules:string; days:number; changes:number; mature:number; reversed:number;
           transition:number; unknown:number}[]; events:Signal[]};

@Component({
  standalone:true, selector:'app-us-quality', imports:[CommonModule, USAnnual],
  templateUrl:'./us-quality.html',
  styles:[`
    summary,button,select{cursor:pointer} summary{font-weight:600} p,section{margin:10px 0}
    label{display:inline-block;margin:6px 12px 6px 0} select,button{padding:5px;max-width:100%}
    article{border-top:1px solid #94a3b850;padding:12px 0} code{overflow-wrap:anywhere}
    .outcomes{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(190px,100%),1fr));gap:12px}
    .outcomes div{padding:8px;border-left:3px solid #8296ae} small{display:block;margin-top:4px}
  `],
})
export class USQuality {
  private http=inject(HttpClient);
  private requests=new Subject<void>();
  data?:Journal;
  loading=false;
  failed=false;
  kind=''; layer=''; rule=''; status='';
  windows=['5','20','60'];
  labels:Record<string,string>={P:'标的价格',E:'标的 ETF',C:'完整策略',
    INITIALIZED:'初始化',REVIEW:'限制变化',NEW:'新触发',FIRST_VISIBLE:'首次可见',LAPSED:'失效',RESTORED:'资格恢复',
    RESTRICTED:'受限',PENDING_DECISION:'条件未齐',OBSERVE:'观察',OK:'可用',LATE:'跨日补跑',MISSING:'未封存',STALE:'收盘未齐',
    INVALID:'校验失败',PRICE:'价格',CYCLE:'顶底轮次',PENDING:'未成熟',INSUFFICIENT:'到期缺证',MATURE:'已成熟'};
  constructor(){
    this.requests.pipe(switchMap(()=>this.http.get<Journal>(environment.aegisApiBase+'/api/v1/research/us/evaluations',
      {context:new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION,true)}).pipe(catchError(()=>of(null)))),
      takeUntilDestroyed()).subscribe(data=>{
        this.loading=false;
        this.failed=!data;
        this.data=data??undefined;
        this.kind=this.layer=this.rule=this.status='';
      });
  }
  studies?:{bp:number;pressure_days:number;paths:Record<string,{nav:number;difference:number;
    max_drawdown_pct:number;excluded_days:number}>}[];
  busy=false;
  simulate(){
    this.busy=true;
    this.http.get<{mode:string;studies:USQuality['studies']}>(environment.aegisApiBase+'/api/v1/research/us/credit-example',
      {context:new HttpContext().set(SKIP_GLOBAL_ERROR_NOTIFICATION,true)}).subscribe({
        next:r=>{this.studies=r.mode==='SIMULATED'?r.studies:undefined;this.busy=false;},
        error:()=>{this.busy=false;}
      });
  }
  refresh(){
    this.loading=true;
    this.requests.next();
  }
  options(key:'rules'|'kind'|'layer'){
    return [...new Set(this.data?.events?.map(e=>e[key])??[])];
  }
  get filtered(){
    return (this.data?.events??[]).filter(e=>(!this.rule||e.rules===this.rule)&&(!this.kind||e.kind===this.kind)
      &&(!this.layer||e.layer===this.layer)&&(!this.status||Object.values(e.windows).some(w=>w.status===this.status)));
  }
}
