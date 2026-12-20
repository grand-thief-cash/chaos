import {CommonModule} from '@angular/common';
import {Component,Input} from '@angular/core';

type Metric={layer:string;alarms:number;hits:number;misses:number;false:number;lead:number|null;delta:number|null;interval:number[]|null};
type Case={start:string;end:string;breach:number|null;source_changes:number;delay:number|null;snapshot:string};
type Counts={eligible:number;signals:number;mature:number;failed:number;pending:number;missing:number;skipped:number};
export type Validation={
  paired?:{expected:number;full:Record<string,number>;groups:{rules:string;left:string;right:string;counts:Record<string,number>}[]};
  events:{expected:number;gaps:Record<string,number>;groups:{rules:string;metrics:Metric[];cases:Case[]}[]};
  folds:{rules:string|null;start:string;end:string;train:number;test:number;purged:number;excluded:number;
    holdout:boolean;majority:number|null;trend:number;ma:number}[];
  attempts:{parameter:string;value:number;baseline:boolean;groups:Record<string,Counts>}[];
};

@Component({standalone:true,selector:'app-us-validation',imports:[CommonModule],templateUrl:'./us-validation.html',
  styles:[`details{border-top:1px solid #dbe3ef;padding:.7rem 0} summary{font-weight:600;cursor:pointer}
    article{padding:.65rem;margin:.5rem 0;background:#f6f8fb;border-radius:6px}
    p{line-height:1.55;margin:.35rem 0} small,code{display:block;overflow-wrap:anywhere;white-space:normal}
    .scroll{overflow:auto}table{width:100%;white-space:nowrap}td,th{text-align:right;padding:.35rem}
    td:first-child,th:first-child{text-align:left}tr:nth-child(even){background:white}`]})
export class USValidation{
  @Input() data!:Validation;
  readonly label:Record<string,string>={
    ETF:'加行业与等权',PRICE:'价格',COMMON:'非共同样本',PENDING:'未成熟',BREADTH_CREDIT:'加广度和信用',EVENT:'再加确认事件',
    ALL:'全部五项',NO_BREADTH:'去广度',NO_CREDIT:'去信用',NO_SECTOR:'去行业',NO_VIX:'去波动',
    window:'突破窗口（日）',hold:'守稳（日）',breadth:'参与线（%）',recovery:'广度回升（pp）',credit:'信用警戒（bp）'
  };
  score(k:number|null,n:number){return n && k!=null?k+'/'+n+' · '+(100*k/n).toFixed(1)+'%':'无法评价';}
}
