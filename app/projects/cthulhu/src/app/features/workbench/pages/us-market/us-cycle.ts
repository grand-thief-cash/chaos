import {CommonModule} from '@angular/common';
import {Component, Input, OnChanges, inject} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {HttpClient} from '@angular/common/http';
import {environment} from '../../../../../environments/environment';

interface Turn {
  start:string; extreme:string; anchor:number; line:number|null; previous:boolean|null; peak:number;
  blocked:boolean; ended:string|null; confirmed:string|null; deadline:number|null;
  attempts:{route:string;line:number;held:number;remaining:number|null;start:string}[];
  warnings:Record<string,boolean|null>;
}
interface Frame {
  market:string; day:string; duration:{market:number;medium:number}; medium:string; short:string; long:string;
  health:{best:number;worst:number;missing:number}; tags:string[]; events:string[]; alerts:string[];
  evidence:{plus:boolean|null;minus:boolean|null;b50:number|null;delta_b50:number|null;ew20:number|null;sec50:number|null;rise:number|null;fall:number|null};
  turns:Record<string,Turn|null>;
}
export interface Cycle {
  status:string; stale?:boolean; history:Frame[]; latest?:Frame; series?:{day:string;close:number}[];
  events:{day:string;round:string;kind:string;anchor:number}[];
}
const labels:Record<string,string>={
  UP:'中期上涨',DOWN:'中期下跌',RANGE:'区间震荡',TRANSITION:'趋势切换',PULLBACK:'上涨中回调',REBOUND:'下跌中反弹',UNKNOWN:'样本不足',
  B1:'深跌预警',B2:'卖压衰竭预警',B3:'价格止跌',B4:'阶段底初步形成',B5:'中期上转',B6:'上涨趋势确立',BF:'底部失效',
  T1:'过热',T2:'动能衰减',T3:'内部恶化',T4:'阶段顶初步形成',T5:'中期下转',T6:'下跌趋势确立',TF:'顶部失效',
  OPEN:'开始观察',EXTREME:'更新极值',DIRECT:'首次越线',RETEST:'回踩尝试',STRUCTURE:'价格结构成立',RESET:'极值更新，取消尝试',
  CANCELLED:'价格撤销',TIMEOUT:'等待超时',WINDOW_END:'参与未确认',NO_BREADTH:'广度缺失，到期',QUIET:'观察结束',
  TOUCH:'触及失效线',UNBLOCKED:'受阻解除',BLOCKED:'受阻',REVERSED:'反转失败',CONTINUED:'原趋势恢复',EXPIRED:'未延续',
  R01:'广泛上涨',R02:'集中型上涨',R03:'上涨伴随多重风险',R04:'区间轮动',R05:'趋势内回调',R06:'下跌扩散',R07:'卖压衰竭候选',
  R08:'高压力',R09:'阶段修复',R10:'新趋势',R11:'股强经济弱',R12:'股弱经济修复',R13:'高估值低波动',R14:'高波动单边行情',
  L10:'首次跌破十日低点',L20:'首次跌破二十日低点',DROP:'急跌',H20:'首次突破二十日高点',SURGE:'急涨'
};
@Component({standalone:true,selector:'app-us-cycle',imports:[CommonModule,FormsModule],
  templateUrl:'./us-cycle.html',styleUrls:['./us-cycle.scss']})
export class USCycle implements OnChanges {
  @Input() cycle?:Cycle;
  @Input() prices:{session:string;value:number}[]=[];
  readonly sides=['B','T'];
  readonly labels=labels;
  private readonly http=inject(HttpClient);
  selected?:Cycle;
  index=0;
  mode='';
  error=false;
  path='';
  marks:{x:number;y:number;index:number;label:string}[]=[];
  private token=0;
  ngOnChanges(){this.example('');}
  get current(){return this.selected?.history[this.index];}
  get prior(){return this.selected?.history[this.index-1];}
  describe(codes:string[]){return codes.map(c=>labels[c]||c).join('、');}
  status(v:Turn){
    if(v.ended)return labels[v.ended];
    if(v.blocked)return '受阻';
    if(v.peak)return '已确认';
    if(v.attempts.some(a=>a.remaining!==null))return '价格成立，等待参与';
    return v.attempts.length?'价格尝试':'观察中';
  }
  example(name:string){
    const id=++this.token;
    this.error=false;this.mode=name;this.selected=undefined;
    if(!name){this.show(this.cycle);return;}
    this.http.get<Cycle>(environment.aegisApiBase+'/api/v1/research/us/cycle-example',{params:{case:name}})
      .subscribe({next:r=>{if(id===this.token)this.show(r);},error:()=>{if(id===this.token)this.error=true;}});
  }
  show(c?:Cycle){
    this.selected=c;this.marks=[];this.path='';
    if(!c?.history.length)return;
    this.index=c.history.length-1;
    const lookup=new Map(this.prices.map(p=>[p.session,p.value]));
    c.series?.forEach(p=>lookup.set(p.day,p.close));
    const points=c.history.map(h=>lookup.get(h.day));
    if(points.some(v=>v==null))return;
    const min=Math.min(...points as number[]),max=Math.max(...points as number[]);
    this.path=points.map((v,i)=>{
      const x=10+680*i/Math.max(1,this.index),y=116-(v!-min)*100/(max-min||1);
      const h=c.history[i],label=this.describe([...h.events,...h.alerts]);
      if(label)this.marks.push({x,y,index:i,label:h.day+' '+label});
      return x+','+y;
    }).join(' ');
  }
}
