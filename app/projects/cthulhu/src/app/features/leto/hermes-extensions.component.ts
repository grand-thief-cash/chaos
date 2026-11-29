import {CommonModule} from '@angular/common';
import {HttpClient, HttpErrorResponse} from '@angular/common/http';
import {Component, Input, OnChanges, OnDestroy, inject} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {firstValueFrom} from 'rxjs';

type Family = 'plugins' | 'skills';
type Action = 'install' | 'update' | 'enable' | 'disable' | 'create' | 'edit' | 'remove';

interface Extension {
  name: string;
  key?: string;
  title?: string;
  description?: string;
  category?: string;
  enabled?: boolean;
  status?: string;
  source?: string;
  version?: string;
  installed?: boolean;
  update_available?: boolean;
}

interface Operation {
  id: string;
  status: 'running' | 'succeeded' | 'failed';
  error?: string;
}

const API = '/leto-agent-api';

@Component({
  selector: 'app-hermes-extensions',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './hermes-extensions.component.html',
  styleUrl: './hermes-extensions.component.scss',
})
export class HermesExtensionsComponent implements OnChanges, OnDestroy {
  @Input({required: true}) family: Family = 'skills';
  private readonly http = inject(HttpClient);
  private generation = 0;
  entries: Extension[] = [];
  catalog = false;
  loading = false;
  filter = '';
  editor?: {name: string; content: string; editing: boolean; writable: boolean};
  error = '';
  progress = '';

  get filtered(): Extension[] {
    const needle = this.filter.trim().toLowerCase();
    return this.entries.filter(entry =>
      [entry.name, entry.title, entry.description, entry.category].some(value => value?.toLowerCase().includes(needle)));
  }

  ngOnChanges(): void {
    this.catalog = false;
    this.filter = '';
    this.editor = undefined;
    void this.refresh();
  }

  ngOnDestroy(): void { this.generation++; }

  private problem(value: unknown): void {
    const detail: unknown = (value as HttpErrorResponse).error?.detail || (value as Error).message;
    if (detail === 'AGENT_BUSY') this.error = '等当前会话或扩展操作结束后，再管理扩展。';
    else if (detail === 'NATIVE_EXTENSION_ERROR') this.error = 'Hermes 原生扩展管理暂时不可用。';
    else this.error = typeof detail === 'string' ? detail : '扩展操作失败。';
  }

  async setCatalog(selected: boolean): Promise<void> {
    if (this.loading || this.catalog === selected) return;
    this.catalog = selected;
    this.editor = undefined;
    await this.refresh();
  }

  async refresh(): Promise<void> {
    const generation = ++this.generation;
    this.loading = true;
    this.error = '';
    this.entries = [];
    try {
      const response = await firstValueFrom(this.http.get<{entries: Extension[]}>(
        API + '/extensions/' + this.family + (this.catalog ? '?catalog=true' : '')));
      if (this.generation === generation) this.entries = response.entries;
    } catch (error) {
      if (this.generation === generation) this.problem(error);
    } finally {
      if (this.generation === generation) this.loading = false;
    }
  }

  enabled(row: Extension): boolean { return row.enabled ?? row.status === 'enabled'; }

  async inspect(row: Extension): Promise<void> {
    this.error = '';
    try {
      const value = await firstValueFrom(this.http.get<{content: string}>(API + '/extensions/skills/content',
        {params: {name: row.name}}));
      this.editor = {name: row.name, content: value.content, editing: true, writable: row.source !== 'bundled'};
    } catch (error) {
      this.problem(error);
    }
  }

  create(): void {
    this.editor = {name: '', editing: false, writable: true, content: '---\nname: \ndescription: \n---\n\n'};
  }

  async save(): Promise<void> {
    const editor = this.editor;
    if (!editor) return;
    await this.change(editor.editing ? 'edit' : 'create', editor.name.trim(), editor.content);
  }

  async change(action: Action, name: string, content = ''): Promise<void> {
    if (!name || this.loading) return;
    if (action === 'remove' && !window.confirm('卸载 ' + name + '？')) return;
    this.loading = true;
    this.progress = 'Hermes 正在应用变更…';
    this.error = '';
    const family = this.family;
    const generation = this.generation;
    try {
      let result = await firstValueFrom(this.http.post<Operation>(API + '/extensions/' + family, {action, name, content}));
      const until = Date.now() + 110000;
      while (result.status === 'running' && this.generation === generation && Date.now() < until) {
        await new Promise<void>(resolve => setTimeout(resolve, 650));
        result = await firstValueFrom(this.http.get<Operation>(API + '/extension-operations/' + result.id));
      }
      if (this.generation !== generation) return;
      if (result.status === 'failed') throw new Error(result.error || '扩展操作失败。');
      if (result.status !== 'succeeded') throw new Error('操作还在进行，请稍后刷新查看。');
      this.editor = undefined;
      this.progress = '已应用。新一轮 Hermes 会读取扩展设置。';
      await this.refresh();
    } catch (error) {
      this.problem(error);
      this.progress = '';
    } finally {
      if (this.generation === generation) this.loading = false;
    }
  }
}
