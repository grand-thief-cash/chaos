import {CommonModule} from '@angular/common';
import {Component, OnInit, signal} from '@angular/core';
import {RouterLink} from '@angular/router';
import {NzBadgeModule} from 'ng-zorro-antd/badge';
import {NzButtonModule} from 'ng-zorro-antd/button';
import {NzMessageService} from 'ng-zorro-antd/message';
import {NzModalModule, NzModalService} from 'ng-zorro-antd/modal';
import {NzPopconfirmModule} from 'ng-zorro-antd/popconfirm';
import {NzTableModule} from 'ng-zorro-antd/table';

import {TaskGroup} from '../models/cronjob.model';
import {CronjobsApiService} from '../services/cronjobs-api.service';

@Component({
  selector: 'cron-task-groups-page',
  standalone: true,
  imports: [
    CommonModule,
    RouterLink,
    NzBadgeModule,
    NzButtonModule,
    NzModalModule,
    NzPopconfirmModule,
    NzTableModule,
  ],
  template: `
    <div class="header">
      <div>
        <h2>任务分组计划</h2>
        <p>Review 部署前保存的任务集合，并一次性启用或禁用整个分组。</p>
      </div>
      <div class="actions">
        <button nz-button (click)="load()" [nzLoading]="loading()">刷新</button>
        <button nz-button nzType="primary" [routerLink]="['/cronjobs/tasks']">从任务列表创建</button>
      </div>
    </div>

    <nz-table [nzData]="groups()" nzBordered [nzLoading]="loading()" [nzShowPagination]="false">
      <thead>
        <tr>
          <th>ID</th>
          <th>分组名称</th>
          <th>任务 Review</th>
          <th>当前状态</th>
          <th>创建时间</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr *ngFor="let group of groups()">
          <td>{{group.id}}</td>
          <td><strong>{{group.name}}</strong></td>
          <td>
            <details>
              <summary>{{group.tasks.length}} 个任务</summary>
              <div class="task-list">
                <div *ngFor="let task of group.tasks" class="task-row">
                  <a [routerLink]="['/cronjobs/tasks', task.id]">#{{task.id}} {{task.name}}</a>
                  <nz-badge
                    [nzStatus]="task.deleted ? 'error' : (task.status === 'ENABLED' ? 'success' : 'default')"
                    [nzText]="task.deleted ? '已删除' : (task.status === 'ENABLED' ? '启用' : '禁用')">
                  </nz-badge>
                </div>
              </div>
            </details>
          </td>
          <td>{{enabledCount(group)}} 启用 / {{disabledCount(group)}} 禁用</td>
          <td>{{group.created_at | date:'yyyy-MM-dd HH:mm:ss'}}</td>
          <td class="ops">
            <button nz-button nzSize="small" nzType="primary" (click)="confirmStatus(group, 'enable')">整个分组启用</button>
            <button nz-button nzSize="small" nzDanger (click)="confirmStatus(group, 'disable')">整个分组禁用</button>
            <button
              nz-button nzSize="small" nzDanger nz-popconfirm
              nzPopconfirmTitle="只移除分组计划，不会删除其中任务。确认移除？"
              (nzOnConfirm)="remove(group)">
              移除分组
            </button>
          </td>
        </tr>
      </tbody>
    </nz-table>
    <div class="empty" *ngIf="!loading() && !groups().length">暂无分组，请先在任务列表中勾选任务创建。</div>
  `,
  styles: [`
    .header { display:flex; justify-content:space-between; align-items:flex-start; gap:16px; margin-bottom:16px; }
    .header h2 { margin-bottom:4px; }
    .header p { margin:0; color:#777; }
    .actions, .ops { display:flex; gap:8px; flex-wrap:wrap; }
    .task-list { margin-top:8px; min-width:300px; max-height:320px; overflow:auto; }
    .task-row { display:flex; justify-content:space-between; gap:16px; padding:4px 0; }
    .empty { padding:32px; text-align:center; color:#888; }
  `],
})
export class TaskGroupsPageComponent implements OnInit {
  groups = signal<TaskGroup[]>([]);
  loading = signal(false);

  constructor(
    private api: CronjobsApiService,
    private msg: NzMessageService,
    private modal: NzModalService,
  ) {}

  ngOnInit(){ this.load(); }

  load(){
    this.loading.set(true);
    this.api.listTaskGroups().subscribe({
      next: response => this.groups.set(response.items || []),
      error: err => {
        this.loading.set(false);
        this.msg.error('加载任务分组失败: ' + (err?.error?.error || err?.message || ''));
      },
      complete: () => this.loading.set(false),
    });
  }

  enabledCount(group: TaskGroup){
    return group.tasks.filter(task => !task.deleted && task.status === 'ENABLED').length;
  }

  disabledCount(group: TaskGroup){
    return group.tasks.filter(task => !task.deleted && task.status === 'DISABLED').length;
  }

  confirmStatus(group: TaskGroup, action: 'enable'|'disable'){
    const enable = action === 'enable';
    this.modal.confirm({
      nzTitle: enable ? '整个分组启用' : '整个分组禁用',
      nzContent: `确认${enable ? '启用' : '禁用'}分组“${group.name}”中的 ${group.tasks.length} 个任务？`,
      nzOkText: enable ? '全部启用' : '全部禁用',
      nzOkDanger: !enable,
      nzCancelText: '取消',
      nzOnOk: () => this.updateStatus(group, action),
    });
  }

  private updateStatus(group: TaskGroup, action: 'enable'|'disable'){
    this.api.updateTaskGroupStatus(group.id, action).subscribe({
      next: response => {
        this.msg.success(`分组 ${group.name} 已${action === 'enable' ? '启用' : '禁用'} ${response.updated} 个任务`);
        this.load();
      },
      error: err => this.msg.error('分组操作失败: ' + (err?.error?.error || err?.message || '')),
    });
  }

  remove(group: TaskGroup){
    this.api.deleteTaskGroup(group.id).subscribe({
      next: () => {
        this.msg.success(`分组 ${group.name} 已移除，任务未删除`);
        this.load();
      },
      error: err => this.msg.error('移除分组失败: ' + (err?.error?.error || err?.message || '')),
    });
  }
}
