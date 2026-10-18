import { CommonModule } from '@angular/common';
import { Component, OnInit, computed, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { USNotice } from '../models/us-risk.model';
import { USRiskNoticeDeliveryService } from '../services/us-risk-notice-delivery.service';

interface NoticeGroup { key: string; label: string; received: string; events: USNotice[]; }
@Component({
  selector:'app-us-risk-notice-outlet',standalone:true,imports:[CommonModule,RouterLink],
  templateUrl:'./us-risk-notice-outlet.component.html',styleUrl:'./us-risk-notice-outlet.component.scss',
})
export class USRiskNoticeOutletComponent implements OnInit {
  readonly delivery=inject(USRiskNoticeDeliveryService);
  readonly groups=computed(()=>{
    const groups=new Map<string,NoticeGroup>();
    const labels:Record<string,string>={DAILY_CLOSE:'美股日线压力',INTRADAY:'美股盘中价格',CPI_PREPARE:'CPI 即将公布',CPI_RELEASE:'CPI 已公布',CPI_UPDATE:'CPI 源数据更新'};
    for (const event of this.delivery.notices()) {
      const kind=event.kind||'DAILY_CLOSE';const key=kind+'|'+(event.scheduled_at||event.source_session);
      let group=groups.get(key);
      if (!group) {group={key,label:labels[kind]||kind,received:event.received_at,events:[]};groups.set(key,group);}
      group.events.push(event);
    }
    return [...groups.values()];
  });
  ngOnInit(): void {this.delivery.start();}
  label(event: USNotice): string {
    const names:Record<string,string>={SPX:'标普 500',NDX:'纳斯达克 100',SOX:'半导体',CPI:'美国 CPI',
      CPI_HEADLINE_YOY_NSA:'总体同比',CPI_HEADLINE_MOM_SA:'总体环比',CPI_CORE_YOY_NSA:'核心同比',CPI_CORE_MOM_SA:'核心环比'};
    if (event.kind==='CPI_PREPARE') return '公布时间 '+this.time(event.scheduled_at!);
    if (event.asset==='CPI') {
      const actual=event.evidence.actual;
      const prior=event.evidence.pre_release_consensus;
      return (names[event.metric||'']||'美国 CPI')+' '+this.number(actual)+'%'
        +(prior===undefined||prior===null?'':' · 事前预期 '+this.number(prior)+'%');
    }
    const transitions:Record<string,string>={OPEN:'进入压力',UPGRADE:'急跌升级',RESOLVE:'压力解除'};
    const value=event.evidence.daily_return_pct;
    return (names[event.asset]||event.asset)+' · '+(transitions[event.transition]||event.transition)
      +(value===undefined?'':' · '+this.number(value)+'%');
  }
  high(events: USNotice[]): boolean {return events.some(event=>event.asset!=='CPI' && event.evidence.level===2 && event.transition!=='RESOLVE');}
  time(value: string): string {return new Date(value).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});}
  private number(value: number|null|undefined): string {return value===null||value===undefined?'—':value.toLocaleString('en-US',{maximumFractionDigits:2});}
}
