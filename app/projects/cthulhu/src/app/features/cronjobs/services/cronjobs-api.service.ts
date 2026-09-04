import {Injectable} from '@angular/core';
import {HttpClient, HttpParams} from '@angular/common/http';
import {map, Observable} from 'rxjs';
import {BatchTaskActionResponse, Task, TaskGroup, TaskRun} from '../models/cronjob.model';
import {environment} from '../../../../environments/environment';

export interface TaskListResponse { items: Task[]; total: number; limit: number; offset: number; }
export interface TaskListQuery {
  status?: 'ENABLED' | 'DISABLED';
  name?: string;
  description?: string;
  created_from?: string; // RFC3339
  created_to?: string;
  updated_from?: string;
  updated_to?: string;
  sort_by?: string;       // id | name | created_at | updated_at (allowlisted server-side)
  sort_order?: 'asc' | 'desc';
  limit?: number;
  offset?: number;
}

@Injectable({ providedIn: 'root' })
export class CronjobsApiService {
  private API_BASE = environment.cronjobApiBase;
  constructor(private _http: HttpClient) {}

  listTasks(q: TaskListQuery = {}): Observable<TaskListResponse> {
    let params = new HttpParams();
    Object.entries(q).forEach(([k,v])=> {
      if (v === undefined || v === null || v === '') return;
      params = params.set(k, String(v));
    });
    return this._http.get<any>(`${this.API_BASE}/tasks`, { params }).pipe(
      map(resp => {
        console.debug('[CronjobsApiService] listTasks raw resp', resp);
        if (Array.isArray(resp)) {
          return { items: resp as Task[], total: resp.length, limit: q.limit || resp.length, offset: q.offset || 0 };
        }
        // fallback keys: data, list
        const items = resp?.items || resp?.data || resp?.list || [];
        const total = resp?.total ?? (Array.isArray(items)? items.length: 0);
        return { items, total, limit: resp?.limit ?? q.limit ?? items.length, offset: resp?.offset ?? q.offset ?? 0 } as TaskListResponse;
      })
    );
  }
  getTask(id: number): Observable<Task> {
    return this._http.get<Task>(`${this.API_BASE}/tasks/${id}`);
  }
  createTask(payload: Partial<Task>): Observable<{ id: number; name: string }> {
    return this._http.post<{ id: number; name: string }>(`${this.API_BASE}/tasks`, payload);
  }
  updateTask(id: number, payload: Partial<Task>): Observable<{ updated: boolean }> {
    return this._http.put<{ updated: boolean }>(`${this.API_BASE}/tasks/${id}`, payload);
  }
  deleteTask(id: number): Observable<{ deleted: boolean }> {
    return this._http.delete<{ deleted: boolean }>(`${this.API_BASE}/tasks/${id}`);
  }
  enableTask(id: number): Observable<{ updated: boolean }> {
    return this._http.patch<{ updated: boolean }>(`${this.API_BASE}/tasks/${id}/enable`, {});
  }
  disableTask(id: number): Observable<{ updated: boolean }> {
    return this._http.patch<{ updated: boolean }>(`${this.API_BASE}/tasks/${id}/disable`, {});
  }
  triggerTask(id: number): Observable<{ run_id: number }> {
    return this._http.post<{ run_id: number }>(`${this.API_BASE}/tasks/${id}/trigger`, {});
  }
  listRuns(taskId: number): Observable<TaskRun[]> {
    return this._http.get<any>(`${this.API_BASE}/tasks/${taskId}/runs`).pipe(
      map(resp => {
        console.debug('[CronjobsApiService] listRuns raw resp', resp);
        if (Array.isArray(resp)) return resp as TaskRun[];
        return (resp?.items || resp?.data || resp?.list || []) as TaskRun[];
      })
    );
  }
  getRun(runId: number): Observable<TaskRun> {
    return this._http.get<TaskRun>(`${this.API_BASE}/runs/${runId}`);
  }
  cancelRun(runId: number): Observable<{ canceled: boolean }> {
    return this._http.post<{ canceled: boolean }>(`${this.API_BASE}/runs/${runId}/cancel`, {});
  }
  refreshCache(): Observable<{ refreshed: boolean }> {
    return this._http.post<{ refreshed: boolean }>(`${this.API_BASE}/tasks/cache/refresh`, {});
  }
  listRunsFiltered(taskId: number, q: { status?: string; from?: string; to?: string; limit?: number; offset?: number; time_field?: string } = {}) {
    let params = new HttpParams();
    Object.entries(q).forEach(([k,v])=> { if(v!==undefined && v!==null && v!==''){ params = params.set(k, String(v)); } });
    return this._http.get<any>(`${this.API_BASE}/tasks/${taskId}/runs`, { params });
  }
  taskRunStats(taskId: number){
    return this._http.get<any>(`${this.API_BASE}/tasks/${taskId}/runs/stats`);
  }
  listActiveRuns(q: { status?: string; from?: string; to?: string; limit?: number; offset?: number; time_field?: string } = {}){
    let params = new HttpParams();
    Object.entries(q).forEach(([k,v])=> { if(v!==undefined && v!==null && v!==''){ params = params.set(k, String(v)); } });
    return this._http.get<any>(`${this.API_BASE}/runs/active`, { params }).pipe(
      map(resp => {
        console.debug('[CronjobsApiService] listActiveRuns raw resp', resp);
        return Array.isArray(resp) ? resp : (resp?.items || []);
      })
    );
  }
  runsSummary(){
    return this._http.get<any>(`${this.API_BASE}/runs/summary`);
  }
  runProgress(runId: number){ return this._http.get<any>(`${this.API_BASE}/runs/${runId}/progress`); }
  setRunProgress(runId: number, payload: { current?: number; total?: number; message?: string }){ return this._http.post<any>(`${this.API_BASE}/runs/${runId}/progress`, payload); }
  finalizeCallback(runId: number, payload: { result: string; code?: number; body?: string; error_message?: string }){ return this._http.post<any>(`${this.API_BASE}/runs/${runId}/callback`, payload); }
  cleanupRuns(payload: any){ return this._http.post<any>(`${this.API_BASE}/runs/cleanup`, payload); }
  listAllRunProgress(){
    return this._http.get<any>(`${this.API_BASE}/runs/progress`).pipe(
      map(resp => resp?.items || [])
    );
  }
  // 新增接口：获取可用 target_service 列表
  listClients(): Observable<string[]> {
    return this._http.get<{ clients: string[] }>(`${this.API_BASE}/meta/clients`).pipe(
      map(resp => Array.isArray(resp.clients) ? resp.clients : ['artemis'])
    );
  }

  // 预览 cron 表达式未来 n 次触发时间（用于编辑页判断调度是否合理）
  previewCron(expr: string, n: number = 3): Observable<{ expr: string; next: string[] }> {
    const params = new HttpParams().set('expr', expr).set('n', String(n));
    return this._http.get<{ expr: string; next: string[] }>(`${this.API_BASE}/tasks/cron-preview`, { params });
  }

  // 导出任务配置。taskId 导出单个；ids 导出勾选的多个；都不传则导出全部。
  exportTasks(taskId?: number, ids?: number[]): Observable<Blob> {
    let url = `${this.API_BASE}/tasks/export`;
    const params: string[] = [];
    if (taskId !== undefined) params.push(`id=${taskId}`);
    if (ids && ids.length) params.push(`ids=${ids.join(',')}`);
    if (params.length) url += '?' + params.join('&');
    return this._http.get(url, { responseType: 'blob' });
  }

  // 批量启用。ids 为空表示全部启用（忽略勾选）。返回成功/失败计数。
  batchEnable(ids: number[]): Observable<{ action: string; total: number; success: number; failed: number; failed_items: any[] }> {
    return this._http.post<any>(`${this.API_BASE}/tasks/batch/enable`, { ids: ids || [] });
  }

  // Production-safe: empty selection is rejected by both UI and backend.
  batchDisable(ids: number[]): Observable<BatchTaskActionResponse> {
    return this._http.post<BatchTaskActionResponse>(
      `${this.API_BASE}/tasks/batch/disable`,
      {ids: ids || []},
    );
  }

  listTaskGroups(): Observable<{items: TaskGroup[]; total: number}> {
    return this._http.get<{items: TaskGroup[]; total: number}>(
      `${this.API_BASE}/task-groups`,
    );
  }

  createTaskGroup(name: string, taskIds: number[]): Observable<TaskGroup> {
    return this._http.post<TaskGroup>(`${this.API_BASE}/task-groups`, {
      name,
      task_ids: taskIds,
    });
  }

  deleteTaskGroup(id: number): Observable<{deleted: boolean}> {
    return this._http.delete<{deleted: boolean}>(
      `${this.API_BASE}/task-groups/${id}`,
    );
  }

  updateTaskGroupStatus(id: number, action: 'enable'|'disable'):
    Observable<{group_id: number; action: string; updated: number}> {
    return this._http.post<{group_id: number; action: string; updated: number}>(
      `${this.API_BASE}/task-groups/${id}/${action}`,
      {},
    );
  }

  // 导入任务配置
  importTasks(file: File): Observable<any> {
    const formData = new FormData();
    formData.append('file', file);
    return this._http.post(`${this.API_BASE}/tasks/import`, formData);
  }

  // ─── Artemis task.yaml integration ───

  getTaskYaml(): Observable<{path: string, content: string}> {
    return this._http.get<{path: string, content: string}>(`${environment.artemisApiBase}/runtime/task-yaml`);
  }

  updateTaskYaml(content: string): Observable<{updated: boolean}> {
    return this._http.put<{updated: boolean}>(`${environment.artemisApiBase}/runtime/task-yaml`, {content});
  }
}
