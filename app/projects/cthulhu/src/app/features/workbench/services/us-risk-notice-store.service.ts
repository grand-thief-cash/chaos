import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { fromEvent } from 'rxjs';
import { USNotice } from '../models/us-risk.model';

// One dismissal store is shared by the global outlet and the risk page.
@Injectable({providedIn:'root'})
export class USRiskNoticeStore {
  private readonly window = inject(DOCUMENT).defaultView;
  private readonly destroy = inject(DestroyRef);
  private readonly key = 'chaos.us-risk.dismissed.v1';
  private readonly dismissed = signal<ReadonlySet<string>>(this.read());
  constructor() {
    if (this.window) fromEvent<StorageEvent>(this.window,'storage').pipe(takeUntilDestroyed(this.destroy)).subscribe(event=>{
      if (event.key===this.key || event.key===null) this.dismissed.set(this.read());
    });
  }
  isDismissed(id: string): boolean {return this.dismissed().has(id);}
  dismiss(events: USNotice[]): void {
    // Merge other tabs before writing so a stale tab cannot undo a close.
    const ids = new Set([...this.read(),...this.dismissed(),...events.map(event=>event.notice_id)]);
    this.dismissed.set(new Set([...ids].slice(-1000)));this.save();
  }
  restore(): void {this.dismissed.set(new Set());this.save();}
  private read(): Set<string> {
    try {
      const value: unknown = JSON.parse(this.window?.localStorage.getItem(this.key) || '[]');
      return new Set(Array.isArray(value)?value.filter((id): id is string=>typeof id==='string').slice(-1000):[]);
    } catch {return new Set();}
  }
  private save(): void {
    try {this.window?.localStorage.setItem(this.key,JSON.stringify([...this.dismissed()]));} catch { /* In-memory close remains available. */ }
  }
}
