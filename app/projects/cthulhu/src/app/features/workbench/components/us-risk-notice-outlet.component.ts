import { riskLabel, assetLabel } from '../models/unified-risk.model';
import { CommonModule } from '@angular/common';
import { Component, OnInit, computed, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { USNotice } from '../models/us-risk.model';
import { USRiskNoticeDeliveryService } from '../services/us-risk-notice-delivery.service';
import { NOTICE_GROUP_LABELS, noticeName, noticeReleaseUnit, noticeTransition, policyAction } from '../models/us-risk-notice-text';

interface NoticeGroup { key: string; label: string; received: string; events: USNotice[]; }
@Component({
  selector:'app-us-risk-notice-outlet',standalone:true,imports:[CommonModule,RouterLink],
  templateUrl:'./us-risk-notice-outlet.component.html',styleUrl:'./us-risk-notice-outlet.component.scss',
})
export class USRiskNoticeOutletComponent implements OnInit {
  readonly delivery=inject(USRiskNoticeDeliveryService);
  riskLabel=riskLabel; assetLabel=assetLabel;
  readonly groups=computed(()=>{
    const groups=new Map<string,NoticeGroup>();
    for (const event of this.delivery.notices()) {
      const kind=event.kind||'DAILY_CLOSE';const key=kind+'|'+(event.scheduled_at||event.source_session);
      let group=groups.get(key);
      if (!group) {group={key,label:NOTICE_GROUP_LABELS[kind]||kind,received:event.received_at,events:[]};groups.set(key,group);}
      group.events.push(event);
    }
    return [...groups.values()];
  });
  ngOnInit(): void {this.delivery.start();}
  label(event: USNotice): string {
    if (event.asset==='FOMC') {
      const fact=event.evidence,change=fact.announced_change_bp;
      return '美联储政策 '+this.number(fact.target_lower_percent)+'% — '+this.number(fact.target_upper_percent)+'% · '
        +policyAction(fact.action)+' '+(change!==undefined&&change>0?'+':'')+this.number(change)+' bp';
    }
    if (event.transition==='PREPARE') return '公布时间 '+this.time(event.scheduled_at!);
    if (event.kind==='MACRO_CHANGE') {
      const change=event.evidence.change_value;
      const unit=event.evidence.change_unit==='percent'?'%':event.evidence.change_unit || '';
      return noticeName(event)+' · '+noticeTransition(event)+' · '+(change!==undefined&&change>0?'+':'')+this.number(change)+' '+unit
        +(event.evidence.source_at?' · 来源 '+this.time(event.evidence.source_at):'');
    }
    if (event.asset==='CPI' || event.asset==='JOBS') {
      const actual=event.evidence.actual;
      const prior=event.evidence.pre_release_consensus;
      const unit=noticeReleaseUnit(event),oldPrevious=event.evidence.previous_source_previous;
      return noticeName(event)+' '+this.number(actual)+unit
        +(prior===undefined||prior===null?'':' · 事前预期 '+this.number(prior)+unit)
        +(oldPrevious===undefined || oldPrevious===event.evidence.previous?'':' · 前值 '+this.number(oldPrevious)+' → '+this.number(event.evidence.previous)+unit);
    }
    const value=event.evidence.daily_return_pct;
    return noticeName(event)+' · '+noticeTransition(event)
      +(value===undefined?'':' · '+this.number(value)+'%');
  }
  high(events: USNotice[]): boolean {return events.some(event=>event.asset!=='CPI' && event.evidence.level===2 && event.transition!=='RESOLVE');}
  time(value: string): string {return new Date(value).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});}
  private number(value: number|null|undefined): string {return value===null||value===undefined?'—':value.toLocaleString('en-US',{maximumFractionDigits:2});}
}
