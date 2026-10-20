import {CommonModule} from '@angular/common';
import {Component, DestroyRef, OnInit, inject} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {ActivatedRoute} from '@angular/router';
import {takeUntilDestroyed} from '@angular/core/rxjs-interop';
import {Subscription, finalize, forkJoin, timer} from 'rxjs';
import {LetoApiService, LetoCaller, LetoModel, LetoRun, LetoSummary, RunStatus} from './leto-api.service';

@Component({
  selector: 'app-leto', standalone: true, imports: [CommonModule, FormsModule],
  templateUrl: './leto.page.html', styleUrls: ['./leto.page.scss']
})
export class LetoPage implements OnInit {
  private readonly api = inject(LetoApiService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly route = inject(ActivatedRoute, {optional:true});
  private request?: Subscription;
  private detailRequest?: Subscription;
  readonly statuses: RunStatus[] = ['QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED','EXPIRED'];
  readonly labels: Record<RunStatus, string> = {QUEUED:'排队中', RUNNING:'运行中', SUCCEEDED:'已完成', FAILED:'失败', CANCELLED:'已取消', EXPIRED:'已超时'};
  tab: 'runs'|'models'|'usage' = 'runs';
  summary?: LetoSummary;
  models: LetoModel[] = [];
  callers: LetoCaller[] = [];
  runs: LetoRun[] = [];
  filters = {caller: '', status: '', client_reference: ''};
  selected?: LetoRun;
  pendingCancel?: LetoRun;
  cancellingId = '';
  loading = false;
  detailLoading = false;
  error = '';
  detailError = '';
  updatedAt?: Date;

  ngOnInit(): void {
    this.tab = this.route?.snapshot.data['view'] ?? 'runs';
    timer(0, 15000).pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => this.refresh());
  }
  count(status: RunStatus): number { return this.summary?.statuses.find(row => row.status === status)?.count ?? 0; }
  active(run: LetoRun): boolean { return run.status === 'QUEUED' || run.status === 'RUNNING'; }
  tokens(input: number|null, output: number|null): string {
    return input == null || output == null ? '未知' : `${input.toLocaleString()} / ${output.toLocaleString()}`;
  }
  refresh(): void {
    this.request?.unsubscribe();
    this.loading = true;
    this.error = '';
    this.request = forkJoin({summary: this.api.summary(), models: this.api.models(), callers: this.api.callers(), runs: this.api.runs(this.filters)})
      .pipe(takeUntilDestroyed(this.destroyRef), finalize(() => this.loading = false))
      .subscribe({next: result => {
        Object.assign(this, result);
        this.updatedAt = new Date();
        if (this.selected) this.selected = result.runs.find(run => run.run_id === this.selected!.run_id) ?? this.selected;
        if (this.pendingCancel && !result.runs.some(run => run.run_id === this.pendingCancel!.run_id && this.active(run))) this.pendingCancel = undefined;
      }, error: () => this.error = 'Leto 暂时无法连接，已保留上次数据。请稍后刷新。'});
  }
  view(run: LetoRun): void {
    this.detailRequest?.unsubscribe();
    this.selected = run;
    this.detailLoading = true;
    this.detailError = '';
    this.detailRequest = this.api.run(run.run_id).pipe(takeUntilDestroyed(this.destroyRef), finalize(() => this.detailLoading = false))
      .subscribe({next: result => this.selected = result, error: () => this.detailError = '运行详情加载失败，请重试。'});
  }
  closeDetail(): void { this.detailRequest?.unsubscribe(); this.selected = undefined; this.detailError = ''; }
  cancel(): void {
    const run = this.pendingCancel;
    if (!run || !this.active(run) || this.cancellingId) return;
    this.cancellingId = run.run_id;
    this.api.cancel(run.run_id).pipe(takeUntilDestroyed(this.destroyRef), finalize(() => this.cancellingId = ''))
      .subscribe({next: () => { this.pendingCancel = undefined; this.refresh(); }, error: () => this.error = '取消请求失败，请刷新状态后重试。'});
  }
}
