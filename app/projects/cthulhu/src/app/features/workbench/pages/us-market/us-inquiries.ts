import {CommonModule} from '@angular/common';
import {Component, Input} from '@angular/core';

type Issuer={symbol:string;cue:string;source:string;locator:string;accession:string;id:string};
type Card={id:string;topic:string;subject:string;refs:string[];check:string;due:string|null;
  values:Record<string,string|boolean|number>;horizon:number;unit:string};
export type Cross={cards:Card[];gaps:{topic:string;fields:string[]}[];issuers:Issuer[];
  extra:Record<string,{source:string;locator:string;basis:string;id:string}>};
type Result={state:string;due?:string;bp5?:number;bp20?:number;positive?:number;negative?:number;
  evidence?:string[];observed?:number;corrected?:string;spx?:number;value?:number|boolean};
export type Docket={months:{month:string;topic:string;rules:string;total:number;counts:Record<string,number>}[];
  gaps:Record<string,number>;cards:(Card & {session:string;snapshot:string;captured:string;rules:string;result:Result})[]};

@Component({selector:'app-us-inquiries',standalone:true,imports:[CommonModule],
  templateUrl:'./us-inquiries.html',styles:[`
    :host{display:block;overflow-wrap:anywhere;margin:10px 0}
    details{padding:.55rem 0;border-top:1px solid #dbe3ef}
    summary{font-weight:600;cursor:pointer}
    article{padding:.6rem .8rem;background:#f4f7fb;border-radius:6px;margin:.5rem 0}
    p{line-height:1.6;margin:.35rem 0}
    code{display:block;white-space:normal;font-size:.8rem}
    small{display:block;margin:.45rem 0}
    button{margin:.3rem;padding:.3rem;border:1px solid #8b9db3;border-radius:4px;background:white}
    button[aria-pressed=true]{background:#254767;color:white}
  `]})
export class USInquiries {
  @Input() cross?:Cross;
  @Input() docket?:Docket;
  filter='';
  readonly topic:Record<string,string[]>={
    NARROW:['上涨中行业收窄','领先范围缩小','短期轮动','第 10 日看最后五天，至少三天行业数 ≤6 且等权差 ≤−2 pp 支持，至少三天 ≥8 且等权差 ≥0 反驳。'],
    CREDIT:['价格上涨与信用走阔','风险在信用市场先显现','短期流动性扰动','记录第 5、20 个不同信用观察日。第 20 日利差高于起点支持，低于起点反驳。'],
    SUPPORT:['政策生效后信用仍走阔','传导仍需时间','实际使用范围有限','另查覆盖对象及实际用量。第 20 个信用观察日仍高于起点支持持续承压，低于起点反驳。'],
    RATES:['实际利率下降而 QQQ 落后','盈利预期抵消估值支持','行业风险或汇率变化','20 个交易日后 QQQ 对 SPY 的 20 日相对收益仍为负支持，否则反驳。'],
    EARNINGS:['价格上涨与盈利下修','盈利压力可能持续','价格提前反映修复','第 20 个交易日核对同口径持续下修标记，仍下修支持，停止下修反驳。'],
    ORDERS:['公司订单措辞相反','需求问题局限于个别公司','同业也在放缓','先在事件复核中锁定三家同产品同行。60 个自然日内至少两份独立且可比的同向披露才可判断，沉默不算反证。'],
    JOBS:['非农与失业率','劳动力市场内部不一致','短期抽样波动'],
    CPI_MOM:['通胀月率','价格压力结构不同','短期基数或成分扰动'],
    CPI_YOY:['通胀年率','价格压力结构不同','短期基数或成分扰动']
  };
  readonly label:Record<string,string>={
    up:'指数中期向上',sec:'行业数',prior:'前次行业数',ew:'等权差 pp',qqq:'QQQ 相对收益 pp',
    real20:'实际利率 20 日变化 bp',cuts:'盈利持续下修',support:'政策已生效',hy:'信用利差 %',hy_day:'信用日',
    delta:'信用变化 bp',filings:'订单原始披露',peers:'可比同行及反向措辞',matched:'同次发布与事前预期',
    b50:'真实广度',PENDING:'未到期',REVIEW:'到期待复核',SUPPORTED:'支持',REJECTED:'反驳',DISPUTED:'依据变更待核',
    INSUFFICIENT:'证据不足',MIXED:'混合',OBSERVATIONS:'有效信用日',SESSIONS:'交易日',CALENDAR:'自然日',RELEASE:'次同口径发布',
    UP:'上升',DOWN:'减弱',DELAY:'延期'
  };
  get rows(){return this.docket?.cards.filter(c=>!this.filter||c.result.state===this.filter)??[];}
  get states(){return Array.from(new Set(this.docket?.cards.map(c=>c.result.state)));}
}
