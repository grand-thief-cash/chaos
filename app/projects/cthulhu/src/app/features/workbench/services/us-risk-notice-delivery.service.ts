import { UnifiedRiskSignal } from '../models/unified-risk.model';
import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, exhaustMap, filter, fromEvent, merge, of, timeout, timer } from 'rxjs';
import { USNotice, USRiskNoticeFeed } from '../models/us-risk.model';
import { USRiskApiService } from './us-risk-api.service';
import { USRiskNoticeStore } from './us-risk-notice-store.service';

@Injectable({providedIn:'root'})
export class USRiskNoticeDeliveryService {
  private readonly api = inject(USRiskApiService);
  private readonly document = inject(DOCUMENT);
  private readonly destroy = inject(DestroyRef);
  private readonly store = inject(USRiskNoticeStore);
  private readonly queue = signal<USNotice[]>([]);
  private started = false;
  readonly riskSignal=signal<UnifiedRiskSignal|null>(null);
  readonly updateFailed=signal(false);
  private readonly closedKey='chaos.us-risk.closed-summary.v1';
  private readonly closedSummary=signal(this.readClosed());
  private readonly errorClosed=signal(false);
  readonly summaryVisible=computed(()=>!!this.riskSignal() && ['WATCH','HIGH','RECOVERING'].includes(this.riskSignal()!.level) && this.summaryKey(this.riskSignal()!)!==this.closedSummary());
  readonly errorVisible=computed(()=>this.updateFailed() && !this.riskSignal() && !this.errorClosed());
  closeSummary():void {
    const s=this.riskSignal();if(!s){this.errorClosed.set(true);return;}
    const key=this.summaryKey(s);this.closedSummary.set(key);
    try{this.document.defaultView?.localStorage.setItem(this.closedKey,key);}catch{}
  }
  private readClosed():string {try{return this.document.defaultView?.localStorage.getItem(this.closedKey)||'';}catch{return '';}}
  private summaryKey(s:UnifiedRiskSignal):string {
    const episodes=s.evidence.filter(e=>e.kind==='DAILY_STATE').map(e=>e.asset+':'+(e.episode_id || e.reference_id || e.session)).sort();
    return JSON.stringify([s.level,s.affected_assets,episodes]);
  }
  readonly notices = computed(()=>this.queue().filter(event=>!this.store.isDismissed(event.notice_id)));

  constructor(){const w=this.document.defaultView;if(w)fromEvent<StorageEvent>(w,'storage').pipe(takeUntilDestroyed(this.destroy)).subscribe(e=>{if(e.key===this.closedKey || e.key===null)this.closedSummary.set(this.readClosed());});}
  start(): void {
    if (this.started) return;
    this.started=true;
    // This singleton lives at the app root, independently of routed pages.
    merge(timer(0,60000),fromEvent(this.document,'visibilitychange')).pipe(
      filter(()=>!this.document.hidden),
      exhaustMap(()=>this.api.getNotices().pipe(timeout(25000),catchError(()=>of(null)))),
      takeUntilDestroyed(this.destroy),
    ).subscribe(feed=>{this.updateFailed.set(!feed);if (feed) {this.riskSignal.set(feed.risk_signal || null);this.receive(feed);}});
  }
  dismiss(events: USNotice[]): void {this.store.dismiss(events);}
  dismissAll(): void {this.store.dismiss(this.notices());}
  private receive(feed: USRiskNoticeFeed): void {
    const at=Date.parse(feed.as_of);
    if (!Number.isFinite(at)) return;
    // Freshness uses the server clock. Old imports stay in the history page.
    const fresh=feed.notices.filter(event=>{
      const received=Date.parse(event.received_at);
      return received<=at && received>=at-15*60000;
    });
    const byId=new Map(this.queue().map(event=>[event.notice_id,event]));
    for (const event of fresh) if (!this.store.isDismissed(event.notice_id)) byId.set(event.notice_id,event);
    const next=[...byId.values()].sort((a,b)=>Date.parse(b.received_at)-Date.parse(a.received_at)||a.notice_id.localeCompare(b.notice_id)).slice(0,100);
    if (JSON.stringify(next)!==JSON.stringify(this.queue())) this.queue.set(next);
  }
}
