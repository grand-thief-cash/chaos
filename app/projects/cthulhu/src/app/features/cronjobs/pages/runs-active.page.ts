import {Component, computed, OnDestroy, OnInit, signal} from '@angular/core';
import {CommonModule} from '@angular/common';
import {FormsModule} from '@angular/forms';
import {CronjobsApiService} from '../services/cronjobs-api.service';
import {NzTableModule} from 'ng-zorro-antd/table';
import {NzBadgeModule} from 'ng-zorro-antd/badge';
import {NzPaginationModule} from 'ng-zorro-antd/pagination';
import {NzButtonModule} from 'ng-zorro-antd/button';
import {NzSelectModule} from 'ng-zorro-antd/select';
import {RouterLink} from '@angular/router';
import {RUN_STATUS_BADGE} from '../cronjobs.constants';
import {runDurationText} from '../utils/run-duration';

@Component({
  selector: 'cron-runs-active-page',
  standalone: true,
  imports: [CommonModule, FormsModule, NzTableModule, NzBadgeModule, NzPaginationModule, NzButtonModule, NzSelectModule, RouterLink],
  template: `
    <div class="active-runs-page">
      <h2>近期运行</h2>
      <div class="filters">
        <nz-select class="task-filter" nzPlaceHolder="全部任务(近3天)" nzAllowClear
                   [ngModel]="selectedTaskId()" (ngModelChange)="onTaskChange($event)">
          <nz-option *ngFor="let t of tasks()" [nzValue]="t.id" [nzLabel]="t.id + ' · ' + t.name"></nz-option>
        </nz-select>
        <button nz-button nzType="default" (click)="reload()">刷新</button>
      </div>
      <nz-table nzBordered [nzData]="paged()" *ngIf="runs().length; else emptyTpl">
        <thead><tr><th>ID</th><th>Task</th><th>Status</th><th>Scheduled</th><th>Start</th><th>Duration</th><th>Attempt</th></tr></thead>
        <tbody>
          <tr *ngFor="let r of paged()">
            <td><a [routerLink]="['/cronjobs/tasks', r.task_id, 'runs', r.id]">{{r.id}}</a></td>
            <td><a [routerLink]="['/cronjobs/tasks', r.task_id]">{{r.task_id}}</a></td>
            <td><nz-badge [nzStatus]="RUN_STATUS_BADGE[r.status].status || 'default'" [nzText]="RUN_STATUS_BADGE[r.status].text || r.status"></nz-badge></td>
            <td>{{r.scheduled_time}}</td>
            <td>{{r.start_time || '-'}}</td>
            <td>{{duration(r)}}</td>
            <td>{{r.attempt}}</td>
          </tr>
        </tbody>
      </nz-table>
      <ng-template #emptyTpl><div>暂无近期运行</div></ng-template>
      <nz-pagination [nzTotal]="runs().length" [nzPageIndex]="page()" [nzPageSize]="size()" (nzPageIndexChange)="onPage($event)" (nzPageSizeChange)="onSize($event)" [nzShowSizeChanger]="true"></nz-pagination>
    </div>
  `,
  styles: [`
    .active-runs-page { padding: 24px; background:#fff; border-radius:8px; }
    .filters { margin-bottom:12px; display:flex; gap:8px; align-items:center; }
    .task-filter { min-width: 320px; }
  `]
})
export class RunsActivePageComponent implements OnInit, OnDestroy {
  private _runs = signal<any[]>([]);
  private _page = signal(1);
  private _size = signal(10);
  private _tasks = signal<any[]>([]);
  private _selectedTaskId = signal<number | null>(null);
  private _now = signal(new Date());
  private _timer: ReturnType<typeof setInterval> | null = null;
  runs = computed(()=> this._runs());
  page = computed(()=> this._page());
  size = computed(()=> this._size());
  tasks = computed(()=> this._tasks());
  selectedTaskId = computed(()=> this._selectedTaskId());
  paged = computed(()=> { const start = (this.page()-1)* this.size(); return this.runs().slice(start, start+ this.size()); });
  RUN_STATUS_BADGE = RUN_STATUS_BADGE;

  constructor(private api: CronjobsApiService) {}

  ngOnInit(){
    // 进行中的任务时长需要随时间跳动
    this._timer = setInterval(()=> this._now.set(new Date()), 1000);
    this.api.listTasks({status: 'ENABLED', limit: 500}).subscribe(resp => {
      const items = Array.isArray(resp) ? resp : (resp?.items || []);
      this._tasks.set(items);
    });
    this.reload();
  }

  ngOnDestroy(){ if (this._timer) { clearInterval(this._timer); this._timer = null; } }

  reload(){
    const taskId = this._selectedTaskId();
    if (taskId) {
      // 选中任务: 展示该任务最近的全部 runs（3 天窗口由后端默认值控制）
      this.api.listRunsFiltered(taskId, {limit: 500}).subscribe(resp => {
        const items = Array.isArray(resp) ? resp : (resp?.items || resp?.data || resp?.list || []);
        this._runs.set(items);
      });
    } else {
      // 未选中: 展示近 3 天所有任务的 runs（后端 72h 窗口）
      this.api.listActiveRuns().subscribe(resp=> { const items = Array.isArray(resp.items)? resp.items: resp.items || resp; this._runs.set(items); });
    }
    this._page.set(1);
  }

  onTaskChange(taskId: number | null){
    this._selectedTaskId.set(taskId ?? null);
    this.reload();
  }

  duration(r: any): string { return runDurationText(r, this._now()); }

  onPage(i: number){ this._page.set(i); }
  onSize(s: number){ this._size.set(s); this._page.set(1); }
}
