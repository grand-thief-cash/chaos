import { CommonModule } from '@angular/common';
import { Component, Input, TemplateRef, OnInit, DestroyRef, inject } from '@angular/core';
import { UnifiedRiskSignal, riskLabel } from '../models/unified-risk.model';
import { USMarketChannel } from '../models/us-risk.model';
import { BehaviorSubject,combineLatest,timer,switchMap,filter,catchError,of } from 'rxjs';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NgxEchartsModule } from 'ngx-echarts';
import type { EChartsOption } from 'echarts';
import { PressureHistory } from '../models/pressure-history.model';
import { USRiskApiService } from '../services/us-risk-api.service';
import { CardTrend } from '../models/card-trend';
import { MarketMiniTrendComponent } from './market-mini-trend.component';
@Component({selector:'app-us-risk-dashboard',standalone:true,imports:[CommonModule,MarketMiniTrendComponent,NgxEchartsModule],templateUrl:'./us-risk-dashboard.component.html',styleUrls:['./us-risk-dashboard.component.scss']})
export class USRiskDashboardComponent implements OnInit {
 private readonly api=inject(USRiskApiService);private readonly destroy=inject(DestroyRef);
 private readonly windows=new BehaviorSubject(30);
 history:PressureHistory|null=null;historyChart:EChartsOption|null=null;
 historyDays=30;historyMode:'level'|'drawdown'='level';
 ngOnInit():void {
  combineLatest([this.windows,timer(0,300000)]).pipe(filter(()=>!document.hidden),
   switchMap(([days])=>this.api.getPressureHistory(days).pipe(catchError(()=>of(null)))),takeUntilDestroyed(this.destroy),
  ).subscribe(value=>{if(value){this.history=value;this.updateHistory();}});
 }
 chooseHistory(days:number):void{this.historyDays=days;this.windows.next(days);}
 chooseMode(mode:'level'|'drawdown'):void{this.historyMode=mode;this.updateHistory();}
 private updateHistory():void {
  if(!this.history)return;
  const first=this.history.points.findIndex(p=>p.degree!==null||Object.keys(p.assets).length);
  const points=first<0?[]:this.history.points.slice(first);
  if(!points.length){this.historyChart=null;return;}
  const draw=this.historyMode==='drawdown',labels=['平稳','修复','承压','高压'];
  const channels=[{code:'ALL',name:'整体',color:'#be5961'},{code:'SPX',name:'标普',color:'#6995c3'},{code:'NDX',name:'科技',color:'#b79a55'},{code:'SOX',name:'半导体',color:'#8c76b4'}];
  const chosen=draw?channels.slice(1):channels;
  const changes=(code:string)=>points.map((p,i)=>{
   const value=code==='ALL'?p.degree:p.assets[code]?.degree;
   const before=i?(code==='ALL'?points[i-1].degree:points[i-1].assets[code]?.degree):null;
   if(value===null||value===undefined||before===null||before===undefined||value===before)return null;
   return {name:value===0?'解除':value<before?'修复':'升级',coord:[p.date,value]};
  }).filter(Boolean).slice(-3);
  this.historyChart={animation:false,grid:{left:draw?32:30,right:24,top:31,bottom:24},
   legend:{top:0,left:0,itemWidth:12,itemHeight:3,textStyle:{fontSize:10,color:'#768398'},selected:draw?{}:{整体:true,标普:false,科技:false,半导体:false}},
   tooltip:{trigger:'axis',confine:true,textStyle:{fontSize:11},formatter:(args:any)=>{
    const p=points[args[0]?.dataIndex];if(!p)return '';
    return p.date+'<br/>'+args.map((a:any)=>a.marker+a.seriesName+'：'+(a.value===null?'—':draw?Number(a.value).toFixed(2)+'%':labels[a.value])).join('<br/>')+
     (!draw?'<br/>'+['SPX','NDX','SOX'].filter(k=>p.assets[k]).map(k=>this.name(k)+' '+labels[p.assets[k].degree]).join(' · '):'');
   }},
   xAxis:{type:'category',boundaryGap:false,data:points.map(p=>p.date),axisLabel:{fontSize:10,color:'#8a96a8',formatter:(v:string)=>v.slice(5)},axisLine:{lineStyle:{color:'#e7ecf3'}},axisTick:{show:false}},
   yAxis:{type:'value',min:0,...(draw?{}:{max:3,interval:1}),axisLabel:{fontSize:10,color:'#8a96a8',formatter:(v:number)=>draw?v+'%':labels[v]||''},splitLine:{lineStyle:{color:'#eef1f6',type:'dashed'}}},
   series:chosen.map(c=>({name:c.name,type:'line',step:draw?false:'end',showSymbol:false,connectNulls:false,
    lineStyle:{width:c.code==='ALL'?2.5:1.8,color:c.color},itemStyle:{color:c.color},
    markPoint:draw?undefined:{symbol:'circle',symbolSize:5,label:{show:true,fontSize:9,formatter:'{b}',color:c.color},data:changes(c.code) as any},
    areaStyle:c.code==='ALL'?{color:'#be5961',opacity:.07}:undefined,
    data:points.map(p=>c.code==='ALL'?p.degree:p.assets[c.code]?(draw?Math.max(0,-p.assets[c.code].drawdown_pct):p.assets[c.code].degree):null)}))};
 }

 @Input({required:true}) signal!:UnifiedRiskSignal;
 @Input() weeklyPressure: TemplateRef<{$implicit: string}> | null = null;
 @Input() channels:USMarketChannel[]=[];
 @Input() cardTrends:Record<string,CardTrend|null>={};
 riskLabel=riskLabel;
 gaugeAngle(level:string):number{return ({NORMAL:-65,WATCH:0,HIGH:65,RECOVERING:0} as Record<string,number>)[level] || 0;}
 pressureRows(signal:UnifiedRiskSignal){return ['SPX','NDX','SOX'].map(asset=>({asset,quote:this.channels.find(c=>c.asset===asset)?.quote,evidence:signal.evidence.find(e=>e.asset===asset&&e.kind==='DAILY_STATE')||signal.evidence.find(e=>e.asset===asset)}));}
 name(code:string):string{return ({SPX:'标普 500',NDX:'纳斯达克 100',SOX:'半导体'} as Record<string,string>)[code]||code;}
 number(value:number|null|undefined):string{return value===null||value===undefined||!Number.isFinite(value)?'—':value.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});}
 change(value:number|null|undefined,unit='%'):string{return value===null||value===undefined||!Number.isFinite(value)?'—':(value>0?'+':'')+this.number(value)+' '+unit;}
 vixLabel(signal?:string):string{return ({RISING_SHARPLY:'波动显著上升',FALLING_SHARPLY:'波动明显回落',STABLE:'波动变化较小'} as Record<string,string>)[signal||'']||'等待行情';}
}
