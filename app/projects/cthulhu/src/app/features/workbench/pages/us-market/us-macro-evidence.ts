import {CommonModule} from '@angular/common';
import {Component, Input} from '@angular/core';

type Side={metric:string;unit:string;actual:number|null;previous:number|null;revisions:number;
  available:string|null;source:string|null;observation:string|null;expectation:number|null;
  forecast:string|null;frozen:string|null;delta:number|null};
export type Pair={name:string;status:string;recent:{period:string;scheduled:string;
  split:boolean|null;sides:(Side|null)[]}[]};

@Component({
  standalone:true, selector:'app-us-macro-evidence', imports:[CommonModule],
  templateUrl:'./us-macro-evidence.html',
  styles:[`
    :host{display:block;margin:1rem 0;overflow-wrap:anywhere}
    summary{cursor:pointer;font-weight:600}
    article{border-left:2px solid #8899a8;padding-left:.8rem;margin:1rem 0}
    article.active{border-color:#d99136}
    p{margin:.4rem 0;line-height:1.6}
    code{font-size:.8rem;white-space:normal}
  `]
})
export class USMacroEvidence {
  @Input() pairs:Pair[]=[];
  readonly title:Record<string,string>={CPI_MOM:'CPI 季调月率',CPI_YOY:'CPI 未季调年率',JOBS:'非农与失业率'};
  readonly status:Record<string,string>={OPEN:'本期分歧',CONTINUING:'连续两期分歧',ENDED:'本期分歧消失',
    NO_SPLIT:'未见反向信号',INSUFFICIENT:'证据不足',INVALID:'口径或来源待核',STALE:'超过 45 日，待更新'};
  get active(){return this.pairs.filter(p=>['OPEN','CONTINUING'].includes(p.status)).length;}
  label(p:Pair,index:number){
    return p.name==='JOBS'?['新增非农','失业率'][index]:['整体','核心'][index];
  }
  value(side:Side,number:number|null,change=false){
    return number==null?'—':number+(side.unit==='percent'?(change?' 个百分点':'%'):' 千人');
  }
}
