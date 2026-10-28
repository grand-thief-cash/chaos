import {CommonModule, DOCUMENT} from '@angular/common';
import {Component, DestroyRef, OnInit, inject} from '@angular/core';
import {ActivatedRoute, Router} from '@angular/router';
import {takeUntilDestroyed} from '@angular/core/rxjs-interop';
import {Subscription, finalize, timer} from 'rxjs';
import {ResearchApiService} from './research-api.service';
import {ResearchPeriod, ResearchPeriodDetail, ResearchReport, ResearchReportItem, ResearchPrompt, ResearchPromptDocument} from './research.models';
import {ResearchValueComponent} from './research-value.component';

@Component({
  selector: 'app-agent-research', standalone: true, imports: [CommonModule, ResearchValueComponent],
  templateUrl: './agent-research.page.html', styleUrls: ['./agent-research.page.scss']
})
export class AgentResearchPage implements OnInit {
  private readonly api = inject(ResearchApiService);
  private readonly document = inject(DOCUMENT);
  private readonly destroyRef = inject(DestroyRef);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private periodsRequest?: Subscription;
  private readonly periodRequests = new Map<string, Subscription>();
  private readonly loadingPeriodKeys = new Set<string>();
  private initializedCatalog = false;
  private promptRequest?: Subscription;
  private reportRequest?: Subscription;
  periods: ResearchPeriod[] = [];
  readonly expandedPeriods = new Set<string>();
  periodDetails: Record<string, ResearchPeriodDetail> = {};
  periodErrors: Record<string, string> = {};
  activeTab: 'report' | 'prompt' = 'report';
  promptFormat: 'readable' | 'json' = 'readable';
  selectedPrompt?: ResearchPrompt;
  promptLoading = false; promptError = ''; promptAction = '';
  selectedPeriod?: ResearchPeriodDetail;
  selectedItem?: ResearchReportItem;
  selectedReport?: ResearchReport;
  loading = false; periodLoading = false; reportLoading = false;
  error = ''; periodError = ''; reportError = '';
  readonly categories = [{key: 'market', label: '大盘与宏观'}, {key: 'industry', label: '产业与细分赛道'}, {key: 'company', label: '个股研究'}];
  readonly prioritySections = ['总体判断', '机会评估', '入场观察', '六项条件明细', '指标跟踪', '情景分析', '待验证清单', '数据质量审计', '来源清单', '数据截止', '口径与免责'];
  readonly statusLabels: Record<string, string> = {control_pending: '等待执行控制恢复', waiting_quota: '等待免费配额恢复', queued: '等待研究', running: '研究中', succeeded: '已完成', partial: '部分完成', failed: '研究失败', skipped: '依赖未就绪'};
  ngOnInit(): void {
    this.refresh();
    timer(30000, 30000).pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
      if (!this.loading) this.refresh();
    });
  }
  refresh(): void {
    this.periodsRequest?.unsubscribe(); this.error = ''; this.loading = true;
    this.periodsRequest = this.api.periods().pipe(takeUntilDestroyed(this.destroyRef), finalize(() => this.loading = false))
      .subscribe({next: periods => {
        this.periods = periods;
        if (!periods.length) { this.clearReport(); this.selectedPeriod = undefined; return; }
        if (!this.initializedCatalog) {
          this.initializedCatalog = true;
          const wanted = this.route.snapshot.queryParamMap.get('period');
          this.openPeriod((periods.find(item => item.period === wanted) ?? periods[0]).period, false);
        } else {
          // Catalog polling must never reopen a collapsed week or replace the reader selection.
          for (const period of periods) if (this.expandedPeriods.has(period.period)) this.loadPeriod(period.period, false);
        }
      }, error: () => this.error = '周期研究服务暂时无法连接。已有内容已保留，可稍后重试。'});
  }
  trackPeriod(index: number, period: ResearchPeriod): string { return period.period; }
  isExpanded(period: string): boolean { return this.expandedPeriods.has(period); }
  isPeriodLoading(period: string): boolean { return this.loadingPeriodKeys.has(period); }
  togglePeriod(period: string): void {
    if (this.expandedPeriods.has(period)) this.expandedPeriods.delete(period);
    else { this.expandedPeriods.add(period); this.loadPeriod(period, !this.selectedItem); }
  }
  openPeriod(period: string, resetSelection = true): void {
    this.expandedPeriods.add(period);
    if (resetSelection && this.selectedPeriod?.period !== period) { this.clearReport(); this.selectedPeriod = undefined; }
    this.loadPeriod(period, true);
  }
  loadPeriod(period: string, select = false): void {
    if (this.isPeriodLoading(period)) return;
    this.periodErrors[period] = ''; this.loadingPeriodKeys.add(period); this.periodLoading = true;
    const request = this.api.period(period).pipe(takeUntilDestroyed(this.destroyRef), finalize(() => {
      this.loadingPeriodKeys.delete(period); this.periodLoading = this.loadingPeriodKeys.size > 0;
    })).subscribe({next: detail => {
      this.periodDetails[period] = detail;
      this.periods = this.periods.map(item => item.period === period ? {...item, ...detail} : item);
      if (this.selectedPeriod?.period === period) {
        this.selectedPeriod = detail;
        const current = detail.reports.find(item => item.run_id === this.selectedItem?.run_id && item.topic_id === this.selectedItem?.topic_id);
        if (current) this.selectedItem = current;
      }
      if (select && !this.selectedItem) {
        this.selectedPeriod = detail;
        const requested = this.route.snapshot.queryParamMap.get('topic');
        const first = detail.reports.find(item => item.topic_id === requested && this.readable(item)) ?? detail.reports.find(item => this.readable(item));
        if (first) this.openReport(first, detail.period);
        else void this.router.navigate([], {relativeTo: this.route, queryParams: {period}, queryParamsHandling: 'merge', replaceUrl: true});
      } else if (!this.selectedItem && this.selectedPeriod?.period === period) {
        const requested = this.route.snapshot.queryParamMap.get('topic');
        const first = detail.reports.find(item => item.topic_id === requested && this.readable(item)) ?? detail.reports.find(item => this.readable(item));
        if (first) this.openReport(first, detail.period);
      }
    }, error: () => { this.periodErrors[period] = '本期目录加载失败，请重试。'; }});
    this.periodRequests.set(period, request);
  }
  openReport(item: ResearchReportItem, period?: string): void {
    if (!this.readable(item)) return;
    const selectedPeriod = period ?? Object.values(this.periodDetails).find(detail => detail.reports.some(row => row.run_id === item.run_id && row.topic_id === item.topic_id))?.period;
    if (selectedPeriod) this.selectedPeriod = this.periodDetails[selectedPeriod];
    this.reportRequest?.unsubscribe(); this.clearPrompt(); this.selectedItem = item; this.selectedReport = undefined; this.reportError = ''; this.reportLoading = true;
    this.reportRequest = this.api.report(item.run_id, item.topic_id).pipe(takeUntilDestroyed(this.destroyRef), finalize(() => this.reportLoading = false))
      .subscribe({next: report => {
        this.selectedReport = report;
        void this.router.navigate([], {relativeTo: this.route, queryParams: {period: report.period, topic: item.topic_id}, queryParamsHandling: 'merge', replaceUrl: true});
      }, error: () => this.reportError = '报告暂时无法读取，可能仍在归档。请重试；失败或未通过校验的内容不会作为正式报告展示。'});
    if (this.activeTab === 'prompt') this.loadPrompt();
  }
  private clearReport(): void {
    this.reportRequest?.unsubscribe(); this.clearPrompt(); this.selectedItem = undefined; this.selectedReport = undefined; this.reportError = ''; this.reportLoading = false;
  }
  private clearPrompt(): void {
    this.promptRequest?.unsubscribe(); this.selectedPrompt = undefined; this.promptError = ''; this.promptLoading = false; this.promptAction = '';
  }
  setTab(tab: 'report' | 'prompt'): void {
    this.activeTab = tab;
    if (tab === 'prompt' && !this.selectedPrompt && !this.promptLoading) this.loadPrompt();
  }
  loadPrompt(): void {
    const item = this.selectedItem;
    if (!item) return;
    this.promptRequest?.unsubscribe(); this.promptError = ''; this.promptAction = ''; this.promptLoading = true;
    this.promptRequest = this.api.prompt(item.run_id, item.topic_id).pipe(takeUntilDestroyed(this.destroyRef), finalize(() => this.promptLoading = false))
      .subscribe({next: prompt => {
        if (prompt.run_id !== item.run_id || prompt.topic_id !== item.topic_id) { this.promptError = '冻结 Prompt 与所选报告不匹配，请重试。'; return; }
        this.selectedPrompt = prompt;
      }, error: () => this.promptError = '本报告的冻结 Prompt 暂时无法读取。旧报告未归档时不会使用当前模板替代。'});
  }
  json(value: unknown): string { return typeof value === 'string' ? value : JSON.stringify(value, null, 2) ?? ''; }
  promptDocumentValue(document: ResearchPromptDocument): unknown { return document.document ?? document.content ?? document; }
  promptDocumentKey(document: ResearchPromptDocument): string { return document.object_key ?? document.key ?? '未记录对象路径'; }
  async copyPrompt(): Promise<void> {
    if (!this.selectedPrompt) return;
    try {
      const clipboard = this.document.defaultView?.navigator.clipboard;
      if (!clipboard) throw new Error('clipboard unavailable');
      await clipboard.writeText(JSON.stringify(this.selectedPrompt, null, 2)); this.promptAction = '冻结 Prompt JSON 已复制。';
    } catch { this.promptAction = '浏览器无法复制，请使用下载 JSON。'; }
  }
  downloadPrompt(): void {
    if (!this.selectedPrompt) return;
    const blob = new Blob([JSON.stringify(this.selectedPrompt, null, 2)], {type: 'application/json;charset=utf-8'});
    const url = URL.createObjectURL(blob), link = this.document.createElement('a');
    link.href = url; link.download = ('hermes-' + this.selectedPrompt.period + '-' + this.selectedPrompt.topic_id + '-prompt.json').replace(/[^a-zA-Z0-9_.-]/g, '_');
    link.click(); URL.revokeObjectURL(url); this.promptAction = '冻结 Prompt JSON 已下载。';
  }
  researchGeneratedAt(report: ResearchReport): string | null {
    const value = report.report['生成时间'];
    return typeof value === 'string' && !Number.isNaN(Date.parse(value)) ? value : null;
  }
  scrollTo(index: number): void { this.document.getElementById('research-section-' + index)?.scrollIntoView({behavior: 'smooth', block: 'start'}); }
  readable(item: ResearchReportItem): boolean { return item.status === 'succeeded'; }
  group(category: string, period = this.selectedPeriod): ResearchReportItem[] { return period?.reports.filter(item => item.category === category) ?? []; }
  otherReports(period = this.selectedPeriod): ResearchReportItem[] { return period?.reports.filter(item => !this.categories.some(category => category.key === item.category)) ?? []; }
  status(status: string): string { return this.statusLabels[status] ?? status; }
  quality(quality?: string): string {
    const labels: Record<string, string> = {data_incomplete: '数据不完整', review_required: '证据待复核', complete: '数据较完整', incomplete: '数据不完整', partial: '数据不完整', insufficient: '证据不足', passed: '结构校验通过', validated: '结构校验通过'};
    return quality ? (labels[quality] ?? quality) : '以报告审计为准';
  }
  sections(): {key: string; value: unknown}[] {
    const report = this.selectedReport?.report;
    return report ? this.prioritySections.filter(key => key in report).map(key => ({key, value: report[key]})) : [];
  }
  extraSections(): {key: string; value: unknown}[] {
    const report = this.selectedReport?.report;
    const excluded = new Set([...this.prioritySections, '报告类型', '报告周期', '生成时间']);
    return report ? Object.entries(report).filter(([key]) => !excluded.has(key)).map(([key, value]) => ({key, value})) : [];
  }
  validationNotes(validation: Record<string, unknown>): string[] {
    const notes: string[] = [];
    if (validation['passed'] === true) notes.push('报告结构、日期、提供的计算输入和条件计数已通过程序检查。');
    if (validation['passed'] === false) notes.push('部分程序检查未通过，需继续复核。');
    const messages: [string, string][] = [
      ['calculation was not independently recomputed', '部分计算尚未独立复算，不能视为已核验数值。'],
      ['first 15 unique URLs', '来源链接可访问性检查仅覆盖前 15 个不同链接。'],
      ['not reachable', '部分来源链接无法访问，相关引用仍待核验。'],
      ['no source URLs', '尚无原始来源链接，报告的证据不足。'],
      ['checks were not performed', '本次未执行来源链接的可访问性检查。'],
      ['not been read in full', '部分引用尚未完整读取原文，相关结论需要补充核验。']
    ];
    for (const warning of Array.isArray(validation['warnings']) ? validation['warnings'] : []) {
      const text = String(warning);
      notes.push(messages.find(([match]) => text.includes(match))?.[1]
        ?? (/[\u3400-\u9fff]/.test(text) ? text : '还有未完成的证据检查，详见原始校验记录。'));
    }
    notes.push('链接可以访问，仅说明网页可达；原文与数值是否支持结论，仍需逐条复核。');
    return [...new Set(notes)];
  }
  indicatorRows(value: unknown): Record<string, unknown>[] { return Array.isArray(value) ? value.filter(item => item && typeof item === 'object' && !Array.isArray(item)) : []; }
  pick(row: Record<string, unknown>, keys: string[]): unknown { return keys.map(key => row[key]).find(value => value !== undefined && value !== null && value !== '') ?? null; }
}
