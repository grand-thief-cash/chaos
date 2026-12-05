import {CommonModule} from '@angular/common';
import {HttpClient, HttpErrorResponse} from '@angular/common/http';
import {Component, ElementRef, Input, NgZone, OnChanges, OnDestroy, OnInit, ViewChild, inject} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {firstValueFrom, timeout} from 'rxjs';
import {HermesObservationComponent, Observation} from './hermes-observation.component';
import {HermesResponseComponent} from './hermes-response.component';

export interface ChatConnection {
  id: string;
  name: string;
  model: string;
  mode: string;
  thinking: 'default' | 'on' | 'off';
}

interface TokenUsage {
  input?: number;
  output?: number;
  reasoning?: number;
  cache_read?: number;
  cache_write?: number;
}

interface Activity extends Observation {
  phase: string;
  at: number;
  duration_ms?: number;
  name?: string;
  failed?: boolean;
  streaming?: boolean;
  tokens?: TokenUsage;
}

interface TurnArtifact {
  name: string;
  bytes: number;
  preview?: boolean;
}

interface Turn {
  id: string;
  user_message: string;
  output: string;
  status: string;
  error?: string;
  thinking?: string;
  reasoning_observed?: boolean;
  created_at: number;
  finished_at?: number;
  first_output_at?: number;
  activity?: Activity[];
  usage?: TokenUsage;
  model_stats?: {requests: number; first_input?: number; peak_context?: number};
  context?: {limit: number; used?: number; remaining?: number};
  tools: {name: string; type: string}[];
  artifacts?: TurnArtifact[];
  artifact_error?: string;
}

interface Conversation {
  id: string;
  title: string;
  model: string;
  connection: string;
  updated_at: number;
  turn_count: number;
  active_run: string | null;
  turns?: Turn[];
}

const PHASE_LABELS: Record<string, string> = {
  setup: '加载会话与扩展',
  agent_init: '初始化 Hermes',
  preflight: '准备模型上下文',
  model_request: '等待模型返回',
  first_output: '收到首段文本',
  final_output: '收到回复',
  model_returned: '模型请求结束',
  model_error: '模型请求失败',
  thinking: '模型正在推理',
  saving: '保存会话',
  mcp_discovery: '加载已配置的 MCP 工具',
  compression_started: '开始压缩上下文',
  compression_finished: '上下文压缩检查结束',
  compression_error: '上下文压缩出错',
};

const API = '/leto-agent-api';
const WINDOWS_PROJECT_ORIGIN = 'http://127.0.0.1:18183';
const SIDEBAR_WIDTH_KEY = 'leto.hermes.conversationListWidth';
const DEFAULT_LIST_WIDTH = 264;
const MIN_LIST_WIDTH = 174;
const MAX_LIST_WIDTH = 600;
const ERRORS: Record<string, string> = {
  AGENT_BUSY: 'Hermes 正在执行另一项任务，请稍后再发送。',
  RUN_ACTIVE: '请等本轮完成或停止后再删除会话。',
  CONVERSATION_CONNECTION_CHANGED: '这个会话的模型连接已变更。请恢复连接配置，或使用当前连接新建会话。',
  MODEL_REPETITION: '模型产生重复输出，Hermes 已停止本轮。',
  RUN_TIMEOUT: '本轮已超时。',
};

@Component({
  selector: 'app-hermes-conversations',
  standalone: true,
  imports: [CommonModule, FormsModule, HermesObservationComponent, HermesResponseComponent],
  templateUrl: './hermes-conversations.component.html',
  styleUrl: './hermes-conversations.component.scss',
})
export class HermesConversationsComponent implements OnInit, OnChanges, OnDestroy {
  @Input() connections: ChatConnection[] = [];
  @Input() defaultConnection: string | null = null;
  @ViewChild('messageList') private messageList?: ElementRef<HTMLElement>;
  @ViewChild('paneGrid') private paneGrid?: ElementRef<HTMLElement>;
  listWidth = this.storedListWidth();
  private resizePointer: number | null = null;
  private readonly http = inject(HttpClient);
  private readonly zone = inject(NgZone);
  private clock?: ReturnType<typeof setInterval>;
  private now = Date.now() / 1000;
  private stream?: EventSource;
  private selection = 0;

  readonly windowsProject = window.location.origin === WINDOWS_PROJECT_ORIGIN;
  conversations: Conversation[] = [];
  current?: Conversation;
  connectionId: string | null = null;
  thinking: 'default' | 'on' | 'off' | null = null;
  input = '';
  error = '';
  artifactPreview?: {runId: string; name: string; text?: string; error?: boolean};
  retryingArtifact?: string;
  busy = false;
  renaming = false;
  title = '';
  readonly thinkingLabels: Record<string, string> = {default: '服务默认', on: '开启', off: '关闭'};

  artifactUrl(runId: string, name: string): string {
    return API + '/runs/' + runId + '/files/' + encodeURIComponent(name);
  }

  async previewArtifact(runId: string, name: string): Promise<void> {
    if (this.artifactPreview?.runId === runId && this.artifactPreview.name === name) {
      this.artifactPreview = undefined;
      return;
    }
    const preview = {runId, name};
    this.artifactPreview = preview;
    try {
      const text = await firstValueFrom(this.http.get(this.artifactUrl(runId, name), {responseType: 'text'}));
      if (this.artifactPreview === preview) this.artifactPreview = {...preview, text};
    } catch {
      if (this.artifactPreview === preview) this.artifactPreview = {...preview, error: true};
    }
  }

  async retryArtifact(turn: Turn): Promise<void> {
    this.retryingArtifact = turn.id;
    try {
      const updated = await firstValueFrom(this.http.post<Turn>(
        API + '/runs/' + turn.id + '/artifacts/retry', {}
      ));
      Object.assign(turn, updated);
    } catch {
      this.error = '暂时无法重试归档，请刷新会话后再试。';
    } finally {
      this.retryingArtifact = undefined;
    }
  }

  get hermesConnections(): ChatConnection[] {
    return this.connections.filter(connection => connection.mode === 'hermes');
  }

  get active(): Turn | undefined {
    return this.current?.turns?.find(turn => turn.status === 'running');
  }

  ngOnChanges(): void {
    if (!this.hermesConnections.some(row => row.id === this.connectionId)) {
      this.connectionId = this.hermesConnections.find(row => row.id === this.defaultConnection)?.id ||
        this.hermesConnections[0]?.id || null;
    }
  }

  private storedListWidth(): number {
    try {
      const value = Number(localStorage.getItem(SIDEBAR_WIDTH_KEY));
      return value >= MIN_LIST_WIDTH && value <= MAX_LIST_WIDTH ? value : DEFAULT_LIST_WIDTH;
    } catch {
      return DEFAULT_LIST_WIDTH;
    }
  }

  private updateListWidth(candidate: number): void {
    const workspace = this.paneGrid?.nativeElement.clientWidth || this.listWidth + 400;
    const maximum = Math.max(MIN_LIST_WIDTH, Math.min(MAX_LIST_WIDTH, workspace - 386));
    this.listWidth = Math.round(Math.max(MIN_LIST_WIDTH, Math.min(candidate, maximum)));
  }

  private storeListWidth(): void {
    try { localStorage.setItem(SIDEBAR_WIDTH_KEY, String(this.listWidth)); } catch {}
  }

  beginResize(event: PointerEvent): void {
    if (event.button !== 0 || this.resizePointer !== null) return;
    event.preventDefault();
    this.resizePointer = event.pointerId;
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
  }

  moveResize(event: PointerEvent): void {
    if (this.resizePointer !== event.pointerId) return;
    const workspace = this.paneGrid?.nativeElement.getBoundingClientRect();
    if (workspace) this.updateListWidth(event.clientX - workspace.left - 7);
  }

  endResize(event: PointerEvent): void {
    if (event.pointerId !== this.resizePointer) return;
    this.resizePointer = null;
    this.storeListWidth();
  }

  resizeWithKeyboard(event: KeyboardEvent): void {
    const step = event.shiftKey ? 40 : 16;
    const widths: Record<string, number> = {
      ArrowLeft: this.listWidth - step, ArrowRight: this.listWidth + step,
      Home: MIN_LIST_WIDTH, End: MAX_LIST_WIDTH,
    };
    const width = widths[event.key];
    if (width === undefined) return;
    event.preventDefault();
    this.updateListWidth(width);
    this.storeListWidth();
  }

  resetListWidth(): void {
    this.updateListWidth(DEFAULT_LIST_WIDTH);
    this.storeListWidth();
  }

  turnId(_index: number, turn: Turn): string { return turn.id; }

  private tail(): void {
    requestAnimationFrame(() => {
      const list = this.messageList?.nativeElement;
      if (list) list.scrollTop = list.scrollHeight;
    });
  }

  ngOnInit(): void {
    void this.enterChat();
  }

  private async enterChat(): Promise<void> {
    if (!this.windowsProject) {
      this.busy = true;
      try {
        const entry = await firstValueFrom(
          this.http.get<{windowsProject: boolean}>(API + '/project-entry').pipe(timeout(2000)),
        );
        if (entry.windowsProject) {
          window.location.replace(WINDOWS_PROJECT_ORIGIN + '/leto/agent/chat');
          return;
        }
      } catch {
        // The ordinary chat remains available when this deployment has no Windows relay.
      }
      this.busy = false;
    }
    await this.refresh();
  }

  ngOnDestroy(): void {
    this.selection++;
    this.closeStream();
  }

  firstModelInput(turn: Turn): number | undefined {
    if (turn.model_stats) return turn.model_stats.first_input;
    if (turn.activity?.[0]?.phase !== 'setup') return;
    return turn.activity?.find(item => item.phase === 'model_returned' && item.tokens?.input != null)?.tokens?.input;
  }

  modelRequests(turn: Turn): number {
    return turn.model_stats?.requests ?? (turn.activity?.filter(item => item.phase === 'model_request').length || 0);
  }

  elapsed(turn: Turn): string {
    return this.duration(((turn.finished_at ?? this.now) - turn.created_at) * 1000);
  }

  duration(ms: number): string {
    const seconds = Math.max(0, ms / 1000);
    if (seconds < 60) return seconds.toFixed(1) + ' 秒';
    return Math.floor(seconds / 60) + ' 分 ' + Math.floor(seconds % 60) + ' 秒';
  }

  phaseLabel(item: Activity): string {
    if (item.phase === 'tool_use') return '调用 ' + item.name;
    if (item.phase === 'tool_result') return (item.failed ? '执行失败 ' : '执行结束 ') + item.name;
    if (item.phase === 'model_request' && item.streaming === false) return '等待模型返回完整回复';
    return PHASE_LABELS[item.phase] || '';
  }

  statusLabel(turn: Turn): string {
    if (turn.status === 'succeeded') return '已完成';
    if (turn.status === 'failed') return '执行失败';
    if (turn.status !== 'running') return '已停止';
    const phase = turn.activity?.at(-1);
    if (!phase) return '启动 Hermes';
    if (phase.phase === 'first_output') return '正在生成';
    return this.phaseLabel(phase);
  }

  activityId(_index: number, activity: Activity): string {
    return [activity.at, activity.phase, activity.call_id, _index].join(':');
  }

  private closeStream(): void {
    this.stream?.close();
    this.stream = undefined;
    clearInterval(this.clock);
    this.clock = undefined;
  }

  private async action(action: () => Promise<void>): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    this.error = '';
    try {
      await action();
    } catch (value) {
      const code = (value as HttpErrorResponse).error?.detail;
      this.error = ERRORS[code] || '操作失败，请检查连接或刷新会话。';
    } finally {
      this.busy = false;
    }
  }

  private async loadList(): Promise<void> {
    this.conversations = await firstValueFrom(this.http.get<Conversation[]>(API + '/conversations'));
  }

  async refresh(): Promise<void> {
    await this.action(async () => {
      this.connectionId = this.hermesConnections.find(row => row.id === this.defaultConnection)?.id ||
        this.hermesConnections[0]?.id || null;
      await this.loadList();
      const id = this.current?.id || this.conversations[0]?.id;
      if (id) await this.load(id);
    });
  }

  private async load(id: string): Promise<void> {
    const generation = ++this.selection;
    this.closeStream();
    const detail = await firstValueFrom(this.http.get<Conversation>(API + '/conversations/' + id));
    if (generation !== this.selection) return;
    this.current = detail;
    this.tail();
    this.renaming = false;
    if (detail.active_run) this.listen(detail.active_run);
  }

  async open(id: string): Promise<void> {
    await this.action(() => this.load(id));
  }

  private async create(): Promise<Conversation> {
    const created = await firstValueFrom(this.http.post<Conversation>(API + '/conversations',
      {connection_id: this.connectionId}));
    this.closeStream();
    this.current = {...created, turns: []};
    this.renaming = false;
    this.conversations = [created, ...this.conversations];
    return created;
  }

  async newConversation(): Promise<void> {
    await this.action(async () => {
      this.input = '';
      this.thinking = null;
      await this.create();
    });
  }

  async send(): Promise<void> {
    const prompt = this.input.trim();
    if (!prompt || this.active) return;
    await this.action(async () => {
      const current = this.current || await this.create();
      const turn = await firstValueFrom(this.http.post<Turn>(API + '/conversations/' + current.id + '/turns',
        {prompt, thinking: this.thinking}));
      this.input = '';
      current.turns = [...(current.turns || []), turn];
      current.active_run = turn.id;
      this.tail();
      this.listen(turn.id);
      await this.loadList();
      current.title = this.conversations.find(value => value.id === current.id)?.title || current.title;
    });
  }

  private listen(runId: string): void {
    this.closeStream();
    const current = this.current;
    if (!current) return;
    const channel = new EventSource(API + '/runs/' + runId + '/stream');
    this.stream = channel;
    this.now = Date.now() / 1000;
    this.clock = setInterval(() => this.now = Date.now() / 1000, 250);
    channel.onmessage = (event: MessageEvent<string>) => this.zone.run(() => {
      if (this.current !== current || this.stream !== channel) return;
      const list = this.messageList?.nativeElement;
      const nearBottom = !list || list.scrollHeight - list.scrollTop - list.clientHeight < 120;
      const updated = JSON.parse(event.data) as Turn;
      current.turns = (current.turns || []).map(turn => turn.id === updated.id ? updated : turn);
      if (nearBottom) this.tail();
      if (updated.status !== 'running') {
        this.closeStream();
        current.active_run = null;
        void this.loadList().catch(() => {});
      }
    });
    channel.onerror = () => this.zone.run(() => {
      if (this.current === current && this.stream === channel && channel.readyState === EventSource.CLOSED) {
        this.closeStream();
        this.error = '实时连接已断开，刷新会话可恢复当前输出。';
      }
    });
  }

  async stop(): Promise<void> {
    const id = this.active?.id;
    if (id) await this.action(async () => {
      await firstValueFrom(this.http.post(API + '/runs/' + id + '/cancel', {}));
    });
  }

  startRename(): void {
    if (!this.current) return;
    this.title = this.current.title;
    this.renaming = true;
  }

  async rename(): Promise<void> {
    const current = this.current;
    if (!current || !this.title.trim()) return;
    await this.action(async () => {
      const response = await firstValueFrom(this.http.patch<Conversation>(API + '/conversations/' + current.id,
        {title: this.title.trim()}));
      current.title = response.title;
      this.renaming = false;
      await this.loadList();
    });
  }

  async remove(): Promise<void> {
    const current = this.current;
    if (!current || this.active || !window.confirm('删除此会话及其所有消息？')) return;
    await this.action(async () => {
      await firstValueFrom(this.http.delete(API + '/conversations/' + current.id));
      this.closeStream();
      this.current = undefined;
      await this.loadList();
      if (this.conversations[0]) await this.load(this.conversations[0].id);
    });
  }

  message(code?: string): string {
    return ERRORS[code || ''] || '本轮执行失败。';
  }
}
