import { CommonModule } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { Component, DestroyRef, OnInit, inject } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, filter, of, switchMap, timer } from 'rxjs';
import { NzAlertModule } from 'ng-zorro-antd/alert';
import { NzButtonModule } from 'ng-zorro-antd/button';
import { NzCardModule } from 'ng-zorro-antd/card';
import { NzTagModule } from 'ng-zorro-antd/tag';
import { NgxEchartsModule } from 'ngx-echarts';
import type { EChartsOption } from 'echarts';
import { environment } from '../../../../environments/environment';

interface Metric { name: string; value: number|null; unit: string; level: string; watch: number|null; elevated: number|null; }
interface Factor { code: string; title: string; value: number|null; unit: string; level: string; metrics: Metric[]; reason: string; source: string; observed_at: string|null; reference_period?: string; instrument?: string; frequency?: string; provider_url?: string; }
interface Point { time: string; value: number; }
interface Alert { alert_id: string; created_at: string; factor_code: string; event_type: string; severity: string; evidence: {factors: Factor[]}; }
interface Overview { evaluated_at: string; level: string; ruleset_version: string; factors: Factor[]; series: Record<string,Point[]>; alerts: Alert[]; worker: {last_success:string|null;last_error:string|null}; }

@Component({
 selector: 'app-legacy-macro-risk-panel', standalone: true,
 imports: [CommonModule,NzAlertModule,NzButtonModule,NzCardModule,NzTagModule,NgxEchartsModule],
 template: `
 <main class="page">
  <header><div><h2>宏观风险 <nz-tag [nzColor]="color(data?.level || 'UNKNOWN')">{{label(data?.level || 'UNKNOWN')}}</nz-tag></h2><span class="muted">美国通胀 · Brent 原油 · 美国10年国债</span></div><button nz-button (click)="refresh()" [nzLoading]="loading">刷新</button></header>
  <section class="cards" *ngIf="data as d">
   <nz-card *ngFor="let f of d.factors">
    <div class="factor-title">{{f.title}} <nz-tag [nzColor]="color(f.level)">{{label(f.level)}}</nz-tag></div>
    <div class="value">{{f.value === null ? '—' : (f.value | number:(f.code === 'US10Y' ? '1.2-4' : '1.2-2'))}}<small>{{f.unit}}{{f.code === 'CPI' ? ' 同比' : ''}}</small></div>
    <div class="metrics"><div *ngFor="let m of f.metrics"><span>{{m.name}}</span><strong [class.pressure]="m.level !== 'NORMAL'">{{m.value === null ? '—' : (m.value | number:'1.2-2')}}{{m.value === null ? '' : m.unit}}</strong></div></div>
    <p class="reason">{{f.reason}}</p>
    <div class="muted">{{f.reference_period || (f.observed_at | date:'MM-dd HH:mm')}} · {{f.instrument || f.source}}</div>
   </nz-card>
  </section>
  <section class="chart-grid" *ngIf="data">
   <nz-card nzTitle="Brent 现货趋势 · EIA / FRED"><div echarts [options]="charts['BRENT_DAILY']" class="chart"></div></nz-card>
   <nz-card nzTitle="美国10年国债收益率 · 日频"><div echarts [options]="charts['US10Y_DAILY']" class="chart"></div></nz-card>
   <nz-card nzTitle="美国 CPI 指数 · 季调月频"><div echarts [options]="charts['CPI']" class="chart"></div></nz-card>
   <nz-card nzTitle="最新采样"><div class="tabs"><button nz-button [nzType]="intraday === 'BRENT_QUOTE' ? 'primary' : 'default'" (click)="choose('BRENT_QUOTE')">Brent</button><button nz-button [nzType]="intraday === 'US10Y_QUOTE' ? 'primary' : 'default'" (click)="choose('US10Y_QUOTE')">10年国债</button></div><div echarts [options]="charts[intraday]" class="chart intraday"></div></nz-card>
  </section>
  <nz-card nzTitle="预警事件" *ngIf="data as d"><p *ngIf="!d.alerts.length" class="muted">暂无新事件</p><div class="event" *ngFor="let a of d.alerts"><time>{{a.created_at | date:'MM-dd HH:mm'}}</time><nz-tag [nzColor]="color(a.severity)">{{label(a.severity)}}</nz-tag><strong>{{factorName(a.factor_code)}}</strong><span>{{eventReason(a)}}</span></div></nz-card>
  <nz-alert *ngIf="error" nzType="error" [nzMessage]="error" nzCloseable (nzOnClose)="error = ''" class="bottom"></nz-alert>
  <details class="bottom" *ngIf="data as d"><summary>数据来源与规则 · {{d.evaluated_at | date:'MM-dd HH:mm'}} 更新</summary><div class="source" *ngFor="let f of d.factors"><strong>{{f.title}}</strong> · {{f.source}} · 源时间 {{f.observed_at | date:'yyyy-MM-dd HH:mm:ss'}}<a *ngIf="f.provider_url" [href]="f.provider_url" target="_blank" rel="noopener noreferrer">查看来源</a></div><p>油价按涨幅、美债按基点、CPI 按核心环比提示压力。盘中报价与日频现货独立计算，预警由后台保存。{{d.ruleset_version}}</p><p *ngIf="d.worker.last_error">后台最近一次处理：{{d.worker.last_error}}；最近成功：{{d.worker.last_success | date:'MM-dd HH:mm'}}</p></details>
  <p *ngIf="loading && !data" class="muted">读取宏观数据…</p>
 </main>`,
 styles: [`
 .page{padding:20px;background:#f5f7fa;min-height:100%}header{display:flex;justify-content:space-between;align-items:center;margin-bottom:18px}h2{font-size:23px;margin:0 0 4px}h2 nz-tag{vertical-align:middle;margin-left:10px}.muted{font-size:12px;color:#788394}.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;margin-bottom:16px}.factor-title{display:flex;justify-content:space-between;align-items:center;font-weight:600;font-size:15px}.value{font-size:38px;font-weight:650;font-variant-numeric:tabular-nums;line-height:1.5;letter-spacing:-1px}.value small{font-size:13px;color:#788394;margin-left:8px;font-weight:400;letter-spacing:0}.metrics{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:10px 0}.metrics span{display:block;font-size:12px;color:#788394}.metrics strong{font-size:16px;font-variant-numeric:tabular-nums}.pressure{color:#d46b08}.reason{min-height:22px;margin:14px 0 8px;font-size:13px}.chart-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;margin-bottom:16px}.chart{height:260px}.intraday{height:225px}.tabs{display:flex;gap:8px}.event{display:flex;align-items:baseline;gap:12px;padding:12px 0;border-bottom:1px solid #f0f0f0}.event time{color:#788394;white-space:nowrap}.event span{font-size:13px}.bottom{display:block;margin-top:18px}details{color:#667085;font-size:12px}summary{cursor:pointer}.source{margin:10px 0}.source a{margin-left:10px}@media(max-width:1000px){.cards{grid-template-columns:1fr}.chart-grid{grid-template-columns:1fr}.event{flex-wrap:wrap}}`],
})
export class LegacyMacroRiskPanelComponent implements OnInit {
 private readonly http=inject(HttpClient); private readonly destroy=inject(DestroyRef);
 data: Overview|null=null; loading=false; error=''; charts: Record<string,EChartsOption>={}; intraday='BRENT_QUOTE';
 ngOnInit():void{timer(0,60000).pipe(filter(()=>!document.hidden),switchMap(()=>this.load()),takeUntilDestroyed(this.destroy)).subscribe(d=>this.apply(d));}
 private load(){this.loading=true;return this.http.get<Overview>(environment.aegisApiBase+'/api/v1/risk/macro/overview').pipe(catchError(()=>{this.error='宏观数据读取失败，请稍后刷新';return of(null);}));}
 refresh():void{this.load().pipe(takeUntilDestroyed(this.destroy)).subscribe(d=>this.apply(d));}
 private apply(d:Overview|null):void{this.loading=false;if(!d)return;this.data=d;this.error='';for(const code of ['BRENT_DAILY','US10Y_DAILY','BRENT_QUOTE','US10Y_QUOTE'])this.charts[code]=this.option([{name:code.startsWith('BRENT')?'Brent':'10年收益率',points:d.series[code]||[]}]);if (!(d.series['US10Y_QUOTE']||[]).length) this.charts['US10Y_QUOTE']=this.option([{name:'10年国债（日频）',points:d.series['US10Y_DAILY']||[]}]);this.charts['CPI']=this.option([{name:'总 CPI',points:d.series['CPI_HEADLINE_SA']||[]},{name:'核心 CPI',points:d.series['CPI_CORE_SA']||[]}]);}
 choose(code:string):void{this.intraday=code;}
 private option(lines:{name:string;points:Point[]}[]):EChartsOption{return {color:['#1677ff','#d46b08'],tooltip:{trigger:'axis'},legend:{bottom:0},grid:{left:54,right:18,top:18,bottom:40},xAxis:{type:'time'},yAxis:{type:'value',scale:true},series:lines.map(l=>({name:l.name,type:'line',showSymbol:l.points.length<3,symbolSize:7,connectNulls:false,data:l.points.map(p=>[p.time,p.value])}))};}
 label(level:string):string{return ({NORMAL:'平稳',WATCH:'关注',ELEVATED:'压力升高',HIGH:'高压力',UNKNOWN:'等待数据'} as Record<string,string>)[level]||level;}
 color(level:string):string{return ({NORMAL:'green',WATCH:'gold',ELEVATED:'orange',HIGH:'red',UNKNOWN:'default'} as Record<string,string>)[level]||'default';}
 factorName(code:string):string{return ({BRENT:'Brent 原油',US10Y:'美国10年国债',CPI:'美国 CPI'} as Record<string,string>)[code]||code;}
 eventReason(a:Alert):string{return a.evidence.factors.find(f=>f.code===a.factor_code)?.reason || a.event_type;}
}
