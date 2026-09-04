import {Component, inject, OnDestroy, OnInit} from '@angular/core';
import {CommonModule} from '@angular/common';
import {PhoenixAService} from '../services/phoenixa.service';
import {BufferStats, WriteBufferStatus} from '../models/phoenixa.models';
import {NzCardModule} from 'ng-zorro-antd/card';
import {NzTableModule} from 'ng-zorro-antd/table';
import {NzBadgeModule} from 'ng-zorro-antd/badge';
import {NzButtonModule} from 'ng-zorro-antd/button';
import {NzStatisticModule} from 'ng-zorro-antd/statistic';
import {NzGridModule} from 'ng-zorro-antd/grid';
import {NzAlertModule} from 'ng-zorro-antd/alert';

@Component({
  selector: 'app-phoenixa-buffer-stats',
  standalone: true,
  imports: [
    CommonModule,
    NzCardModule,
    NzTableModule,
    NzBadgeModule,
    NzButtonModule,
    NzStatisticModule,
    NzGridModule,
    NzAlertModule
  ],
  template: `
    <nz-card nzTitle="Write Buffer Status" [nzExtra]="extraTpl">
      <ng-template #extraTpl>
        <nz-badge [nzStatus]="status?.enabled ? 'success' : 'default'"
                  [nzText]="status?.enabled ? 'Enabled' : 'Disabled'"></nz-badge>
        <button nz-button nzType="link" (click)="refresh()">Refresh</button>
      </ng-template>

      <nz-alert
        nzType="info"
        [nzShowIcon]="true"
        nzMessage="Counters cover the current PhoenixA process only"
        nzDescription="They reset after a PhoenixA restart. Direct-path requests are not included. Pending 0 and Flush Count 1 is normal when every submitted row has already flushed."
        style="margin-bottom: 16px;"
      ></nz-alert>

      <div nz-row [nzGutter]="16" style="margin-bottom: 16px;">
        <div nz-col [nzSpan]="4">
          <nz-statistic [nzValue]="totalSubmitted" nzTitle="Total Submitted"></nz-statistic>
        </div>
        <div nz-col [nzSpan]="4">
          <nz-statistic [nzValue]="totalFlushed" nzTitle="Total Flushed"></nz-statistic>
        </div>
        <div nz-col [nzSpan]="4">
          <nz-statistic [nzValue]="totalPendingItems" nzTitle="Pending Items"></nz-statistic>
        </div>
        <div nz-col [nzSpan]="4">
          <nz-statistic [nzValue]="totalPendingRows" nzTitle="Pending Rows"></nz-statistic>
        </div>
        <div nz-col [nzSpan]="4">
          <nz-statistic [nzValue]="totalFailedFlushes" nzTitle="Failed Flushes"></nz-statistic>
        </div>
        <div nz-col [nzSpan]="4">
          <nz-statistic [nzValue]="activeBuffers" nzTitle="Active Buffers"></nz-statistic>
        </div>
      </div>

      <nz-table #bufferTable [nzData]="buffers" [nzLoading]="loading"
                nzSize="small" [nzShowPagination]="false" [nzScroll]="{ x: '1800px' }">
        <thead>
          <tr>
            <th>Buffer Key</th>
            <th>Data Type</th>
            <th nzAlign="right">Submitted</th>
            <th nzAlign="right">Flushed</th>
            <th nzAlign="right">Pending Items</th>
            <th nzAlign="right">Pending Rows</th>
            <th nzAlign="right">Flush Count</th>
            <th nzAlign="right">Failed Flushes</th>
            <th nzAlign="right">Failed Rows</th>
            <th>Last Failure</th>
          </tr>
        </thead>
        <tbody>
          <tr *ngFor="let buf of bufferTable.data" [style.background]="(buf.failed_flushes || 0) > 0 ? '#fff2f0' : ''">
            <td><code>{{ buf.key }}</code></td>
            <td>{{ buf.category }}</td>
            <td nzAlign="right">{{ buf.submitted_rows | number }}</td>
            <td nzAlign="right">{{ buf.flushed_rows | number }}</td>
            <td nzAlign="right">
              <span [style.color]="buf.pending_items > 1000 ? '#ff4d4f' : 'inherit'">
                {{ buf.pending_items | number }}
              </span>
            </td>
            <td nzAlign="right">{{ (buf.pending_rows || 0) | number }}</td>
            <td nzAlign="right">{{ buf.flush_count | number }}</td>
            <td nzAlign="right">
              <strong [style.color]="(buf.failed_flushes || 0) > 0 ? '#cf1322' : 'inherit'">
                {{ (buf.failed_flushes || 0) | number }}
              </strong>
            </td>
            <td nzAlign="right">{{ (buf.failed_rows || 0) | number }}</td>
            <td>
              <ng-container *ngIf="buf.last_failure_at; else noFailure">
                <div>{{ buf.last_failure_at | date:'yyyy-MM-dd HH:mm:ss':'+0800' }}</div>
                <div>rows={{ buf.last_failure_rows || 0 }}, items={{ buf.last_failure_items || 0 }}, reason={{ buf.last_failure_reason || '-' }}</div>
                <div style="max-width: 460px; white-space: normal; color: #cf1322;">{{ buf.last_failure_error || '-' }}</div>
              </ng-container>
              <ng-template #noFailure>-</ng-template>
            </td>
          </tr>
        </tbody>
      </nz-table>
    </nz-card>
  `
})
export class BufferStatsComponent implements OnInit, OnDestroy {
  private service = inject(PhoenixAService);
  private intervalId: any;

  status: WriteBufferStatus | null = null;
  buffers: BufferStats[] = [];
  loading = true;

  get totalSubmitted(): number {
    return this.buffers.reduce((s, b) => s + b.submitted_rows, 0);
  }
  get totalFlushed(): number {
    return this.buffers.reduce((s, b) => s + b.flushed_rows, 0);
  }
  get totalPendingItems(): number {
    return this.buffers.reduce((s, b) => s + (b.pending_items || 0), 0);
  }
  get totalPendingRows(): number {
    return this.buffers.reduce((s, b) => s + (b.pending_rows || 0), 0);
  }
  get totalFailedFlushes(): number {
    return this.buffers.reduce((s, b) => s + (b.failed_flushes || 0), 0);
  }
  get activeBuffers(): number {
    return this.buffers.length;
  }

  ngOnInit() {
    this.refresh();
    // Auto-refresh every 10s
    this.intervalId = setInterval(() => this.refresh(), 10000);
  }

  ngOnDestroy() {
    if (this.intervalId) {
      clearInterval(this.intervalId);
    }
  }

  refresh() {
    this.loading = true;
    this.service.getBufferStats().subscribe({
      next: (res) => {
        this.status = res;
        this.buffers = res.buffers || [];
        this.loading = false;
      },
      error: () => {
        this.loading = false;
      }
    });
  }
}
