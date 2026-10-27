import {CommonModule, DOCUMENT} from '@angular/common';
import {Component, DestroyRef, OnInit, inject} from '@angular/core';
import {ActivatedRoute, Router} from '@angular/router';
import {takeUntilDestroyed} from '@angular/core/rxjs-interop';
import {Subscription, finalize, timer} from 'rxjs';
import {ResearchApiService} from './research-api.service';
import {ResearchPeriod, ResearchPeriodDetail, ResearchReport, ResearchReportItem} from './research.models';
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
  private periodRequest?: Subscription;
  private reportRequest?: Subscription;
  periods: ResearchPeriod[] = [];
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
      if (this.selectedPeriod && ['queued', 'running', 'waiting_quota', 'control_pending'].includes(this.selectedPeriod.status) && !this.periodLoading) this.openPeriod(this.selectedPeriod.period, false);
    });
  }
  refresh(): void {
    this.periodsRequest?.unsubscribe(); this.error = ''; this.loading = true;
    this.periodsRequest = this.api.periods().pipe(takeUntilDestroyed(this.destroyRef), finalize(() => this.loading = false))
      .subscribe({next: periods => {
        this.periods = periods;
        const wanted = this.selectedPeriod?.period ?? this.route.snapshot.queryParamMap.get('period');
        const period = periods.find(item => item.period === wanted) ?? periods[0];
        if (period) this.openPeriod(period.period, false);
        else { this.clearReport(); this.selectedPeriod = undefined; }
      }, error: () => this.error = '周期研究服务暂时无法连接。已有内容已保留，可稍后重试。'});
  }
  openPeriod(period: string, resetSelection = true): void {
    this.periodRequest?.unsubscribe();
    const changed = this.selectedPeriod?.period !== period;
    if (changed || resetSelection) this.clearReport();
    if (changed) this.selectedPeriod = undefined;
    this.periodError = ''; this.periodLoading = true;
    this.periodRequest = this.api.period(period).pipe(takeUntilDestroyed(this.destroyRef), finalize(() => this.periodLoading = false))
      .subscribe({next: detail => {
        this.selectedPeriod = detail;
        this.periods = this.periods.map(item => item.period === period ? {...item, ...detail} : item);
        void this.router.navigate([], {relativeTo: this.route, queryParams: {period}, queryParamsHandling: 'merge', replaceUrl: true});
        const current = this.selectedItem && detail.reports.find(item => item.run_id === this.selectedItem!.run_id && item.topic_id === this.selectedItem!.topic_id);
        if (current) this.selectedItem = current;
        if (!this.selectedItem) {
          const requested = this.route.snapshot.queryParamMap.get('topic');
          const first = detail.reports.find(item => item.topic_id === requested && this.readable(item)) ?? detail.reports.find(item => this.readable(item));
          if (first) this.openReport(first);
        }
      }, error: () => this.periodError = '本期目录加载失败，请重试。'});
  }
  openReport(item: ResearchReportItem): void {
    if (!this.readable(item)) return;
    this.reportRequest?.unsubscribe(); this.selectedItem = item; this.selectedReport = undefined; this.reportError = ''; this.reportLoading = true;
    this.reportRequest = this.api.report(item.run_id, item.topic_id).pipe(takeUntilDestroyed(this.destroyRef), finalize(() => this.reportLoading = false))
      .subscribe({next: report => {
        this.selectedReport = report;
        void this.router.navigate([], {relativeTo: this.route, queryParams: {topic: item.topic_id}, queryParamsHandling: 'merge', replaceUrl: true});
      }, error: () => this.reportError = '报告暂时无法读取，可能仍在归档。请重试；失败或未通过校验的内容不会作为正式报告展示。'});
  }
  private clearReport(): void {
    this.reportRequest?.unsubscribe(); this.selectedItem = undefined; this.selectedReport = undefined; this.reportError = ''; this.reportLoading = false;
  }
  researchGeneratedAt(report: ResearchReport): string | null {
    const value = report.report['生成时间'];
    return typeof value === 'string' && !Number.isNaN(Date.parse(value)) ? value : null;
  }
  scrollTo(index: number): void { this.document.getElementById('research-section-' + index)?.scrollIntoView({behavior: 'smooth', block: 'start'}); }
  readable(item: ResearchReportItem): boolean { return item.status === 'succeeded'; }
  group(category: string): ResearchReportItem[] { return this.selectedPeriod?.reports.filter(item => item.category === category) ?? []; }
  otherReports(): ResearchReportItem[] { return this.selectedPeriod?.reports.filter(item => !this.categories.some(category => category.key === item.category)) ?? []; }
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
