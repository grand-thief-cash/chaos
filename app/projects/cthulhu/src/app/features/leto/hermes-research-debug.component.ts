import {CommonModule} from '@angular/common';
import {HttpClient, HttpErrorResponse} from '@angular/common/http';
import {Component, Input, OnDestroy, OnInit, inject} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {firstValueFrom} from 'rxjs';
import {HermesObservationComponent, Observation} from './hermes-observation.component';
import {HermesResponseComponent} from './hermes-response.component';
import type {ChatConnection} from './hermes-conversations.component';

interface ResearchTopic {
  id: string;
  title: string;
}
interface Trace extends Observation {
  type: string;
  timestamp?: number;
  name?: string;
  call_id?: string;
  failed?: boolean;
  phase?: string;
  duration_ms?: number;
  error?: string;
  tokens?: {input?: number; output?: number};
}
interface ResearchItem {
  run_id: string;
  topic_id: string;
  title: string;
  status: string;
  error?: string;
  trace?: Trace[];
}
interface ResearchRun {
  run_id: string;
  period: string;
  status: string;
  model: string;
  created_at: string;
  resume_after?: string | null;
  items: ResearchItem[];
}

const API = '/leto-agent-api/research-debug';
const ACTIVE = new Set(['queued', 'running', 'waiting_quota']);
const STATUS: Record<string, string> = {
  queued: '排队中', running: '执行中', waiting_quota: '等待配额', control_pending: '等待处理',
  succeeded: '已完成', partial: '部分完成', failed: '失败', skipped: '已跳过', canceled: '已停止',
};
const PHASE: Record<string, string> = {
  setup: '加载环境', agent_init: '初始化 Hermes', preflight: '准备上下文', model_request: '请求模型',
  model_returned: '模型请求结束', model_error: '模型请求失败', saving: '保存结果',
  mcp_discovery: '加载已配置的 MCP 工具', compression_started: '开始压缩上下文',
  compression_finished: '上下文压缩检查结束', compression_error: '上下文压缩出错',
};

@Component({
  selector: 'app-hermes-research-debug',
  standalone: true,
  imports: [CommonModule, FormsModule, HermesObservationComponent, HermesResponseComponent],
  templateUrl: './hermes-research-debug.component.html',
  styleUrl: './hermes-research-debug.component.scss',
})
export class HermesResearchDebugComponent implements OnInit, OnDestroy {
  @Input() connections: ChatConnection[] = [];
  @Input() researchConnection: string | null = null;
  private readonly http = inject(HttpClient);
  private tick?: ReturnType<typeof setTimeout>;
  private generation = 0;
  topics: ResearchTopic[] = [];
  runs: ResearchRun[] = [];
  run?: ResearchRun;
  topic = '';
  period = '';
  connection: string | null = null;
  busy = false;
  error = '';
  report?: {report: unknown};

  get models(): ChatConnection[] {
    return this.connections.filter(item => item.mode === 'hermes');
  }

  ngOnInit(): void { void this.refresh(); }
  ngOnDestroy(): void {
    ++this.generation;
    clearTimeout(this.tick);
  }

  label(status: string): string { return STATUS[status] || status; }
  isActive(run = this.run): boolean { return !!run && ACTIVE.has(run.status); }
  itemId(_index: number, item: ResearchItem): string { return item.run_id + ':' + item.topic_id; }
  traceId(_index: number, event: Trace): string {
    return [event.timestamp, event.type, event.phase, event.name, event.call_id, _index].join(':');
  }

  eventName(event: Trace): string {
    switch (event.type) {
      case 'phase': return PHASE[event.phase || ''] || '进度';
      case 'tool_use': return '调用 ' + event.name;
      case 'tool_result': return (event.failed ? '调用失败 ' : '调用完成 ') + event.name;
      case 'usage': return 'Token 用量';
      default: return event.error ? 'Hermes 返回错误' : 'Hermes 执行结束';
    }
  }

  private async refresh(): Promise<void> {
    try {
      const result = await firstValueFrom(this.http.get<{topics: ResearchTopic[]; runs: ResearchRun[]}>(API));
      this.topics = result.topics;
      this.runs = result.runs;
      this.topic ||= this.topics[0]?.id || '';
      if (!this.run && this.runs[0]) await this.open(this.runs[0].run_id);
    } catch {
      this.error = '无法读取周报调试记录。';
    }
  }

  async open(id: string): Promise<void> {
    const selection = ++this.generation;
    this.error = '';
    this.report = undefined;
    clearTimeout(this.tick);
    await this.load(id, selection);
  }

  private async load(id: string, selection: number): Promise<void> {
    try {
      const run = await firstValueFrom(this.http.get<ResearchRun>(API + '/' + id));
      if (selection !== this.generation) return;
      this.run = run;
      this.runs = this.runs.map(item => item.run_id === id ? run : item);
      if (this.isActive(run)) this.tick = setTimeout(() => void this.load(id, selection), 1800);
    } catch {
      if (selection === this.generation) {
        this.error = '读取执行进度失败。可在下面重新打开这次调试。';
      }
    }
  }

  async start(): Promise<void> {
    this.busy = true;
    this.error = '';
    try {
      const run = await firstValueFrom(this.http.post<ResearchRun>(API,
        {period: this.period.trim() || null, topic_id: this.topic, connection_id: this.connection}));
      this.runs = [run, ...this.runs].slice(0, 20);
      await this.open(run.run_id);
    } catch (value) {
      this.failure(value);
    } finally {
      this.busy = false;
    }
  }

  async cancel(): Promise<void> {
    if (!this.run || !this.isActive()) return;
    this.busy = true;
    try {
      await firstValueFrom(this.http.post(API + '/' + this.run.run_id + '/cancel', {}));
      await this.open(this.run.run_id);
    } catch (value) {
      this.failure(value);
    } finally {
      this.busy = false;
    }
  }

  async showReport(topic: string): Promise<void> {
    if (!this.run) return;
    try {
      this.report = await firstValueFrom(this.http.get<{report: unknown}>(API + '/' + this.run.run_id + '/report/' + topic));
    } catch (value) {
      this.failure(value);
    }
  }

  private failure(value: unknown): void {
    const detail = (value as HttpErrorResponse).error?.detail;
    this.error = typeof detail === 'string' && !/^[A-Z_]+$/.test(detail) ? detail : '操作未完成，请检查执行状态和模型连接。';
  }
}
