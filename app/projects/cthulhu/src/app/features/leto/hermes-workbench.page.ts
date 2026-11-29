import {CommonModule} from '@angular/common';
import {HttpClient, HttpErrorResponse} from '@angular/common/http';
import {Component, OnDestroy, OnInit, inject} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {Subscription, filter, firstValueFrom} from 'rxjs';
import {ActivatedRoute, NavigationEnd, Router, RouterOutlet} from '@angular/router';
import type {HermesView} from './hermes-workbench.routes';
import {HermesConversationsComponent} from './hermes-conversations.component';
import {HermesResearchDebugComponent} from './hermes-research-debug.component';
import {HermesExtensionsComponent} from './hermes-extensions.component';

interface Connection {
  id: string;
  name: string;
  base_url: string;
  model: string;
  context_length: number | null;
  provider: 'openrouter' | 'custom';
  mode: 'hermes' | 'direct';
  thinking: 'default' | 'on' | 'off';
  temperature: number | null;
  has_key?: boolean;
  persisted?: boolean;
  api_key?: string | null;
}

interface Settings {
  revision: number;
  connections: Connection[];
  default_connection: string | null;
  research_connection: string | null;
  timeout_seconds: number;
  max_turns: number;
  reasoning: string;
  planning_tool: boolean;
  retention_days: number;
  system_prompt: string;
  max_output_tokens: number | null;
}

interface StrataSettings {
  revision: number;
  model: string;
  gpu: boolean;
  port: number;
  ctx: number;
  parallel: number;
  kv: 'default' | 'q8';
}

interface StrataStatus {
  host: string;
  directory: string;
  state: string;
  pid: number | null;
  online: boolean;
  files: string[];
  settings: StrataSettings;
  active_settings: StrataSettings | null;
  pending: string | null;
  result: {code: string} | null;
}

interface Run {
  id: string;
  status: string;
  connection: string;
  model: string;
  created_at: number;
  finished_at?: number;
  error?: string;
  mode?: 'hermes' | 'direct';
  tools: {type: string; name: string}[];
  output?: string;
  artifacts?: {name: string; bytes: number; preview?: boolean}[];
  artifact_error?: string;
  cleaned_at?: number;
  scratch_bytes?: number;
  prompt_present?: boolean;
}

const API = '/leto-agent-api';
const MESSAGES: Record<string, string> = {
  RESEARCH_CONNECTION_REQUIRES_HERMES: '周报需要选择以 Hermes Agent 方式运行的连接。',
  RESEARCH_OPENROUTER_KEY_REQUIRED: '周报使用 OpenRouter 时需要保存 API 密钥。',
  RESEARCH_SETTINGS_UNAVAILABLE: '周报连接暂时无法保存，请重试。',
  HERMES_CONTEXT_TOO_SHORT: 'Hermes 需要至少 64,000 上下文。较小的窗口请选择模型直连。',
  MODEL_ENDPOINT_FORBIDDEN: '模型服务拒绝了请求。请在启动时允许 LAN 地址，或配置模型服务的 API 密钥。',
  MODEL_ENDPOINT_ERROR: '模型接口返回错误，请检查服务和上下文限制。',
  MODEL_REPETITION: '模型输出出现循环重复，Hermes 已停止本次任务。',
  MODEL_INCOMPLETE: '模型连接提前结束，已收到的输出仍可查看。',
  STRATA_BUSY: '正在执行上一条模型控制操作。',
  STRATA_OFFLINE: '170 的管理进程尚未连接。',
  STRATA_UNAVAILABLE: '170 的模型接口当前不可用。',
  STRATA_MODEL_MISMATCH: '正在提供的模型与已保存的启动配置不一致。',
  EXTERNAL_PROCESS: '检测到手工启动的进程。可选择接管并重启。',
  MULTIPLE_PROCESSES: '170 有多个同名进程，请先在主机上核对。',
  CONTROL_TIMEOUT: '控制操作超时，请核对 170 的当前状态。',
  WORKER_RESTARTED: '170 管理进程已重启，请核对模型状态。',
  STARTED: '模型已启动。',
  STOPPED: '模型已停止。',
  FAILED_TO_START: '模型启动失败，请检查 170 的日志和显存。',
  MODEL_MISSING: '170 上找不到所选 GGUF 文件。',
  PORT_IN_USE: '所选端口已被占用。',
  ALREADY_RUNNING: '模型已启动。要应用新参数，请重启。',
  STOP_FAILED: '停止模型失败，请检查 170 当前进程。',
  MODEL_BUSY: '模型正在处理请求，待空闲后重试。',
  ROLLED_BACK: '新参数启动失败，已恢复原先可运行的配置。',
  AGENT_BUSY: 'Agent 正在执行任务。请等待完成，或先取消当前任务。',
  SETTINGS_CHANGED: '配置已在另一个窗口更新，请重新加载后再保存。',
  DEFAULT_CONNECTION_REQUIRED: '请选择默认连接。',
  REENTER_KEY_FOR_NEW_ENDPOINT: '更换 API 地址后，请重新填写密钥，或明确移除密钥。',
  INVALID_SETTINGS_OR_REQUEST: '请检查配置格式、字段范围和必填项。',
  CONNECTION_REQUIRED: '请先保存至少一个模型连接。',
  HERMES_FAILED: 'Hermes 执行失败，请先测试模型连接并检查模型名称。',
  HERMES_EXECUTION_ERROR: 'Hermes 启动或读取输出失败。',
  RUN_TIMEOUT: '任务超过执行超时，已停止。',
  RUN_ACTIVE: '任务仍在运行，完成后可清理文件。',
  RUN_FINISHED: '该任务已经结束。',
  SERVICE_RESTARTED: '服务重启中断了执行。可以重新提交任务。',
};

@Component({
  selector: 'app-hermes-workbench',
  standalone: true,
  imports: [CommonModule, FormsModule, RouterOutlet, HermesConversationsComponent, HermesExtensionsComponent, HermesResearchDebugComponent],
  templateUrl: './hermes-workbench.page.html',
  styleUrl: './hermes-workbench.page.scss',
})
export class HermesWorkbenchPage implements OnInit, OnDestroy {
  private readonly http = inject(HttpClient);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private navigation?: Subscription;
  private timer?: ReturnType<typeof setInterval>;
  private updatingRun = false;
  private connectionEpoch = 0;

  loaded = false;
  strata?: StrataStatus;
  strataDraft?: StrataSettings;
  readonly strataState: Record<string, string> = {
    offline: '管理进程离线', stopped: '已停止', starting: '启动中',
    running: '运行中', external: '手工启动', multiple: '多个进程',
  };
  busy = false;
  tab: HermesView = 'chat';
  settings?: Settings;
  runs: Run[] = [];
  storage: Run[] = [];
  current?: Run;
  selectedConnection: string | null = null;
  prompt = '';
  error = '';
  notice = '';
  readonly runLabels: Record<string, string> = {
    running: '运行中', succeeded: '已完成', failed: '失败', cancelled: '已取消', interrupted: '已中断',
  };

  get agentRunning(): boolean { return this.runs.some(run => run.status === "running"); }

  ngOnInit(): void {
    this.selectView();
    this.navigation = this.router.events.pipe(filter(event => event instanceof NavigationEnd)).subscribe(() => {
      this.selectView();
      if (this.loaded) void this.refreshView().catch(error => this.handleError(error));
    });
    void this.connect();
  }

  ngOnDestroy(): void {
    clearInterval(this.timer);
    this.navigation?.unsubscribe();
    this.connectionEpoch++;
  }

  private savedSettings(settings: Settings): Settings {
    return {...settings, connections: settings.connections.map(connection => ({...connection, persisted: true}))};
  }

  private get<T>(path: string): Promise<T> {
    return firstValueFrom(this.http.get<T>(API + path));
  }

  private post<T>(path: string, body = {}): Promise<T> {
    return firstValueFrom(this.http.post<T>(API + path, body));
  }

  private handleError(error: unknown): void {
    const response = error as HttpErrorResponse;
    const detail = typeof response.error?.detail === 'string' ? response.error.detail : '';
    this.error = MESSAGES[detail] || '请求失败。请检查 Agent 服务后重试。';
  }

  private async action(work: () => Promise<void>): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    this.error = '';
    this.notice = '';
    try {
      await work();
    } catch (error) {
      this.handleError(error);
    } finally {
      this.busy = false;
    }
  }

  async connect(): Promise<void> {
    await this.action(async () => {
      this.settings = this.savedSettings(await this.get<Settings>('/settings'));
      this.runs = await this.get<Run[]>('/runs');
      this.loaded = true;
      this.selectedConnection = this.settings.default_connection;
      const active = this.runs.find(run => run.status === 'running');
      if (active) this.current = await this.get<Run>('/runs/' + active.id);
      await this.refreshView();
      clearInterval(this.timer);
      this.timer = setInterval(() => void this.poll(), 1200);
    });
  }

  private selectView(): void {
    let active = this.route.snapshot;
    while (active.firstChild) active = active.firstChild;
    const next = (active.data['hermesView'] || 'chat') as HermesView;
    if (next !== this.tab) {
      this.tab = next;
      this.error = '';
      this.notice = '';
    }
  }

  private async refreshView(): Promise<void> {
    if (this.tab === 'storage') await this.refreshStorage();
    if (this.tab === 'strata') await this.refreshStrata();
  }

  async openModelSettings(): Promise<void> {
    await this.router.navigate(['/leto', 'agent', 'config', 'models']);
  }

  private async refreshStrata(): Promise<void> {
    this.strata = await this.get<StrataStatus>('/strata');
    this.strataDraft ??= {...this.strata.settings};
  }

  async saveStrata(): Promise<void> {
    await this.action(async () => {
      this.strata = await firstValueFrom(this.http.put<StrataStatus>(API + '/strata', this.strataDraft));
      this.strataDraft = {...this.strata.settings};
      this.notice = '启动参数已保存，下一次启动或重启时生效。';
    });
  }

  async controlStrata(action: 'start' | 'stop' | 'restart'): Promise<void> {
    const external = this.strata?.state === 'external';
    if (external && !window.confirm('停止当前手工启动的 RustingStrata 进程并应用此操作？')) return;
    await this.action(async () => {
      this.strata = await this.post<StrataStatus>('/strata/control', {action, take_over: external});
    });
  }

  async useStrata(): Promise<void> {
    await this.action(async () => {
      const model = await this.get<Pick<Connection, 'base_url' | 'model' | 'context_length'>>('/strata/model');
      const settings = this.settings!;
      const row = settings.connections.find(connection => connection.base_url === model.base_url && connection.model === model.model);
      if (row) {
        settings.default_connection = row.id;
        if (model.context_length) {
          row.context_length = model.context_length;
          row.mode = model.context_length >= 64000 ? 'hermes' : 'direct';
        }
      } else {
        if (settings.connections.length >= 20) throw new Error('连接已达到上限');
        this.addConnection();
        const profile = settings.connections.at(-1)!;
        Object.assign(profile, model, {name: '170 · RustingStrata', thinking: 'off', temperature: 0.6, mode: model.context_length && model.context_length >= 64000 ? 'hermes' : 'direct'});
        settings.default_connection = profile.id;
      }
      await this.openModelSettings();
      this.notice = '已填入 170 的模型连接，请保存配置。';
    });
  }

  strataResult(code: string): string { return MESSAGES[code] || '操作未完成。'; }

  addConnection(): void {
    if (!this.settings || this.settings.connections.length >= 20) return;
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    const id = Array.from(bytes, item => item.toString(16).padStart(2, '0')).join('');
    const connection = {id: [id.slice(0, 8), id.slice(8, 12), id.slice(12, 16), id.slice(16, 20), id.slice(20)].join('-'),
      name: '', base_url: '', model: '', context_length: null, provider: 'custom' as const, mode: 'hermes' as const, thinking: 'default' as const, temperature: null};
    this.settings.connections.push(connection);
    this.settings.default_connection ??= connection.id;
  }

  get researchConnections(): Connection[] {
    return this.settings?.connections.filter(item => item.mode === 'hermes') || [];
  }

  changeProvider(connection: Connection): void {
    if (connection.provider === 'openrouter') connection.base_url = 'https://openrouter.ai/api/v1';
  }

  removeConnection(id: string): void {
    if (!this.settings) return;
    this.settings.connections = this.settings.connections.filter(connection => connection.id !== id);
    if (this.settings.research_connection === id) this.settings.research_connection = null;
    if (this.settings.default_connection === id) {
      this.settings.default_connection = this.settings.connections[0]?.id ?? null;
    }
  }

  async save(): Promise<void> {
    await this.action(async () => {
      if (!this.settings) return;
      if (!this.researchConnections.some(item => item.id === this.settings?.research_connection)) {
        this.settings.research_connection = null;
      }
      const connections = this.settings.connections.map(({has_key, persisted, ...connection}) => connection);
      this.settings = this.savedSettings(await firstValueFrom(this.http.put<Settings>(
        API + '/settings', {...this.settings, connections})));
      if (!this.settings.connections.some(connection => connection.id === this.selectedConnection)) {
        this.selectedConnection = this.settings.default_connection;
      }
      this.notice = '配置已保存，新任务会使用最新配置。';
    });
  }

  async reload(): Promise<void> {
    await this.action(async () => { this.settings = this.savedSettings(await this.get<Settings>('/settings')); });
  }

  async check(id: string): Promise<void> {
    await this.action(async () => {
      const result = await this.post<{ok: boolean; status: number | null}>('/connections/' + id + '/check');
      this.notice = result.ok ? '模型列表接口连接成功。' :
        '模型列表接口未通过检查' + (result.status ? '（HTTP ' + result.status + '）。' : '。');
    });
  }

  async run(): Promise<void> {
    if (!this.prompt.trim() || !this.selectedConnection) return;
    await this.action(async () => {
      this.current = await this.post<Run>('/runs', {prompt: this.prompt, connection_id: this.selectedConnection});
      this.prompt = '';
      this.runs = await this.get<Run[]>('/runs');
    });
  }

  async inspect(id: string): Promise<void> {
    await this.action(async () => { this.current = await this.get<Run>('/runs/' + id); });
  }

  async cancel(id: string): Promise<void> {
    await this.action(async () => { await this.post('/runs/' + id + '/cancel'); });
  }

  async retryArtifact(id: string): Promise<void> {
    await this.action(async () => {
      this.current = await this.post<Run>('/runs/' + id + '/artifacts/retry');
    });
  }

  async download(id: string, name: string): Promise<void> {
    await this.action(async () => {
      const blob = await firstValueFrom(this.http.get(
        API + '/runs/' + id + '/files/' + encodeURIComponent(name),
        {responseType: 'blob'},
      ));
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
    });
  }

  async cleanup(id?: string): Promise<void> {
    await this.action(async () => {
      const result = await this.post<{cleaned: boolean | number}>(id ? '/runs/' + id + '/cleanup' : '/storage/cleanup');
      await this.refreshStorage();
      if (this.current && (this.current.id === id || !id)) {
        this.current = await this.get<Run>('/runs/' + this.current.id);
      }
      this.notice = result.cleaned ? '临时文件已清理。' : '没有待清理的临时文件。';
    });
  }

  private async refreshStorage(): Promise<void> {
    this.storage = await this.get<Run[]>('/storage');
  }

  private async poll(): Promise<void> {
    if (!this.loaded || this.busy || this.updatingRun) return;
    const id = this.runs.find(run => run.status === 'running')?.id;
    if (!id && this.tab !== 'strata') return;
    const epoch = this.connectionEpoch;
    this.updatingRun = true;
    try {
      if (this.tab === 'strata') await this.refreshStrata();
      if (!id) return;
      const run = await this.get<Run>('/runs/' + id);
      if (epoch === this.connectionEpoch && this.current?.id === id) this.current = run;
      if (run.status !== 'running' && epoch === this.connectionEpoch) {
        this.runs = await this.get<Run[]>('/runs');
        if (this.tab === 'storage') await this.refreshStorage();
      }
    } catch (error) {
      if (epoch === this.connectionEpoch) this.handleError(error);
    } finally {
      this.updatingRun = false;
    }
  }

  runError(code: string): string {
    return MESSAGES[code] || '任务执行失败。';
  }
}
