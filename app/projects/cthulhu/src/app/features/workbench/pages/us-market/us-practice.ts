import {CommonModule} from '@angular/common';
import {Component} from '@angular/core';

export const prompts=['中期方向','参与变化','当前机会','主要反证或缺口','下一步'];
export const choices=[
  ['上涨','下跌','震荡','待核'],
  ['改善','转弱','持平','待核'],
  ['趋势观察','防御观察','区间观察','暂停判断'],
  ['等权落后','反弹未改中期','上沿压力','下沿风险','关键源中断','旧证据失效','锁定极值被突破'],
  ['核对参与能否扩大','等待中期转强','核对区间边界','恢复后核实原报','按更正重评','结束原顶部轮次'],
];

interface Exercise {facts:string; key:number[]}
export const cards:Exercise[]=[
  {facts:'中期向上。站上 50 日线的行业由 6 增至 8 个，等权仍落后 2.4 个百分点。',key:[0,0,0,0,0]},
  {facts:'中期向下。行业参与由 7 降至 4 个，短期反弹两日，中期尚未转强。',key:[1,1,1,1,1]},
  {facts:'震荡区间 90–110，收盘 109。行业参与连续两日均为 6 个。',key:[2,2,2,2,2]},
  {facts:'中期上行，行业参与从 9 降至 6 个，等权落后 3 个百分点。',key:[0,1,0,0,0]},
  {facts:'中期下行，反弹未能收复中期均线。行业参与由 3 个增加至 5 个。',key:[1,0,1,1,1]},
  {facts:'震荡区间 100–112，收盘 101。站上 50 日线的行业数由 7 降至 5。',key:[2,1,2,3,2]},
  {facts:'中期向上。等权落后 2.1 个百分点，参与的行业数仍为 8 个。',key:[0,2,0,0,0]},
  {facts:'中期向下，短期回升但未扭转中期。连续两日有 4 个行业在 50 日线上方。',key:[1,2,1,1,1]},
  {facts:'区间震荡 200–220，收盘 219。参与行业数由 4 升到 7。',key:[2,0,2,2,2]},
  {facts:'中期向上，行业参与由 5 升至 8 个。原 T4 锁定高点 100，今天收盘 100.01。',key:[0,0,0,6,5]},
  {facts:'正式收盘和 ETF 同时断流，仅有昨日方向，今日尚无可核实价格。',key:[3,3,3,4,3]},
  {facts:'来源撤回作为行情与参与判断基础的原始数据，新版尚未核实。',key:[3,3,3,5,4]},
];

export function score(card:Exercise, answers:number[], seconds:number){
  return seconds>=0 && seconds<=30 && card.key.every((value,i)=>value===answers[i]);
}

@Component({
  standalone:true, selector:'app-us-practice', imports:[CommonModule],
  templateUrl:'./us-practice.html',
  styles:[`
    summary{cursor:pointer;font-weight:600} p{margin:10px 0}
    .form{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(170px,100%),1fr));gap:10px}
    select,button{padding:6px;max-width:100%} select{display:block;width:100%}
    button{cursor:pointer;margin:10px 8px 0 0} article{padding:8px 0;border-top:1px solid #94a3b850}
    h3:focus{outline-offset:4px}
  `]
})
export class USPractice {
  readonly prompts=prompts;
  readonly choices=choices;
  deck:Exercise[]=[];
  results:{card:Exercise;answers:number[];seconds:number;pass:boolean}[]=[];
  selected:number[]=[];
  started=0;
  get current():Exercise|undefined {return this.deck[this.results.length];}
  get hits(){return this.results.filter(r=>r.pass).length;}
  start(){
    this.deck=cards.slice();
    for(let i=this.deck.length-1;i>0;i--){
      const j=Math.floor(Math.random()*(i+1));
      [this.deck[i],this.deck[j]]=[this.deck[j],this.deck[i]];
    }
    this.results=[];
    this.reset();
  }
  reset(){
    this.selected=prompts.map(()=>-1);
    this.started=performance.now();
  }
  next(title:HTMLElement){
    const card=this.current;
    if(!card || this.selected.includes(-1))return;
    const seconds=(performance.now()-this.started)/1000;
    this.results.push({card,answers:this.selected,seconds,pass:score(card,this.selected,seconds)});
    this.reset();
    title.focus();
  }
}
