import { CommonModule } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, OnInit, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { NzAlertModule } from 'ng-zorro-antd/alert';
import { NzButtonModule } from 'ng-zorro-antd/button';
import { NzCardModule } from 'ng-zorro-antd/card';
import { NzDescriptionsModule } from 'ng-zorro-antd/descriptions';
import { NzEmptyModule } from 'ng-zorro-antd/empty';
import { NzProgressModule } from 'ng-zorro-antd/progress';
import { NzSpinModule } from 'ng-zorro-antd/spin';
import { NzTableModule } from 'ng-zorro-antd/table';
import { NzTagModule } from 'ng-zorro-antd/tag';
import type { EChartsOption } from 'echarts';
import { NgxEchartsModule } from 'ngx-echarts';
import { catchError, forkJoin, of } from 'rxjs';

import {
  DomesticMarketRiskAssessment,
  DomesticMarketRiskTimeline,
  RiskAssessmentStatus,
  RiskDataQuality,
  RiskDriver,
  RiskHorizonAssessment,
  RiskLevel,
} from '../models/risk-intelligence.model';
import { RiskIntelligenceApiService } from '../services/risk-intelligence-api.service';

@Component({
  selector: 'app-domestic-market-risk-page',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    NzAlertModule,
    NzButtonModule,
    NzCardModule,
    NzDescriptionsModule,
    NzEmptyModule,
    NzProgressModule,
    NzSpinModule,
    NzTableModule,
    NzTagModule,
    NgxEchartsModule,
  ],
  styles: [`
    .risk-page { padding: 18px; background: #f5f7fa; min-height: 100%; }
    .page-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; flex-wrap: wrap; margin-bottom: 14px; }
    .page-head h2 { margin: 0 0 4px; font-size: 22px; }
    .subtitle, .muted { color: #6b7280; font-size: 12px; }
    .toolbar { display: flex; align-items: flex-end; gap: 8px; flex-wrap: wrap; }
    .field label { display: block; margin-bottom: 4px; color: #6b7280; font-size: 12px; }
    .headline { display: grid; grid-template-columns: minmax(220px, 1.1fr) minmax(280px, 2fr); gap: 12px; margin: 12px 0; }
    .headline-score { display: flex; align-items: center; gap: 14px; }
    .score { font-size: 40px; font-weight: 700; line-height: 1; font-variant-numeric: tabular-nums; }
    .horizons { display: grid; grid-template-columns: repeat(4, minmax(120px, 1fr)); gap: 10px; margin-bottom: 12px; }
    .horizon-card { cursor: pointer; border: 1px solid transparent; transition: border-color .15s, box-shadow .15s; }
    .horizon-card.selected { border-color: #1677ff; box-shadow: 0 2px 8px rgba(22,119,255,.16); }
    .horizon-title { display: flex; justify-content: space-between; align-items: center; }
    .horizon-score { font-size: 26px; font-weight: 650; margin: 8px 0 2px; }
    .content-grid { display: grid; grid-template-columns: minmax(320px, 1fr) minmax(420px, 1.4fr); gap: 12px; }
    .component { margin-bottom: 13px; }
    .component:last-child { margin-bottom: 0; }
    .component-row { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
    .component-name { font-weight: 600; }
    .component-score { font-variant-numeric: tabular-nums; }
    .quality-grid { display: grid; grid-template-columns: repeat(4, minmax(110px, 1fr)); gap: 10px; margin-bottom: 12px; }
    .quality-item { border: 1px solid #edf0f4; background: #fafbfc; border-radius: 6px; padding: 10px; }
    .quality-item strong { display: block; font-size: 20px; }
    .section { margin-top: 12px; }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; word-break: break-all; font-size: 11px; }
    .reason-tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
    .chart-note { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 8px; }
    .risk-chart { width: 100%; height: 420px; }
    .factor-chart { width: 100%; height: 340px; }
    @media (max-width: 900px) {
      .headline, .content-grid { grid-template-columns: 1fr; }
      .horizons, .quality-grid { grid-template-columns: repeat(2, minmax(120px, 1fr)); }
      .risk-page { padding: 10px; }
    }
  `],
  template: `
    <div class="risk-page">
      <div class="page-head">
        <div>
          <h2>A 股国内市场风险</h2>
          <div class="subtitle">Phase 1 规则基线 · 盘后快照 · 不包含交易建议</div>
        </div>
        <div class="toolbar">
          <div class="field">
            <label>查询上界（可选）</label>
            <input type="date" [(ngModel)]="asOfDate" style="height: 32px; border: 1px solid #d9d9d9; border-radius: 6px; padding: 0 8px;" />
          </div>
          <div class="field">
            <label>历史窗口</label>
            <select [(ngModel)]="timelineLookback" style="height: 32px; border: 1px solid #d9d9d9; border-radius: 6px; padding: 0 8px;">
              <option [ngValue]="60">60 个交易日</option>
              <option [ngValue]="120">120 个交易日</option>
              <option [ngValue]="250">250 个交易日</option>
              <option [ngValue]="380">380 个交易日</option>
            </select>
          </div>
          <button nz-button nzType="primary" [nzLoading]="loading" (click)="load()">刷新风险快照</button>
        </div>
      </div>

      @if (errorMessage) {
        <nz-alert nzType="error" nzShowIcon nzMessage="风险输入不可用" [nzDescription]="errorMessage"></nz-alert>
      }

      <nz-spin [nzSpinning]="loading">
        @if (assessment; as result) {
          @if (result.status === 'DEGRADED') {
            <nz-alert
              nzType="warning"
              nzShowIcon
              nzMessage="当前为可解释的降级基线"
              [nzDescription]="degradedDescription(result)"
            ></nz-alert>
          } @else if (result.status === 'UNKNOWN') {
            <nz-alert nzType="error" nzShowIcon nzMessage="当前无法形成风险判断" nzDescription="主基准缺失或有效历史不足，请查看数据质量原因。"></nz-alert>
          }

          <div class="headline">
            <nz-card nzSize="small">
              <div class="headline-score">
                <div class="score">{{ scoreText(result.severity_score) }}</div>
                <div>
                  <nz-tag [nzColor]="levelColor(result.risk_level)">{{ levelLabel(result.risk_level) }}</nz-tag>
                  <div style="font-weight: 600; margin-top: 6px;">20 日规则严重度</div>
                  <div class="muted">0–100 规则刻度，不是风险概率</div>
                </div>
              </div>
            </nz-card>
            <nz-card nzSize="small" nzTitle="快照语义">
              <nz-descriptions [nzColumn]="2" nzSize="small">
                <nz-descriptions-item nzTitle="主体">{{ result.subject_name }} · {{ result.subject_id }}</nz-descriptions-item>
                <nz-descriptions-item nzTitle="状态"><nz-tag [nzColor]="statusColor(result.status)">{{ statusLabel(result.status) }}</nz-tag></nz-descriptions-item>
                <nz-descriptions-item nzTitle="交易日">{{ result.as_of_date || '未知' }}</nz-descriptions-item>
                <nz-descriptions-item nzTitle="数据截止">{{ dateTimeText(result.data_cutoff_time) }}</nz-descriptions-item>
                <nz-descriptions-item nzTitle="快照">盘后 POST_CLOSE</nz-descriptions-item>
                <nz-descriptions-item nzTitle="计算时间">{{ dateTimeText(result.computed_at) }}</nz-descriptions-item>
              </nz-descriptions>
            </nz-card>
          </div>

          @if (result.horizons.length) {
            <div class="horizons">
              @for (item of result.horizons; track item.horizon) {
                <nz-card nzSize="small" class="horizon-card" [class.selected]="selectedHorizon === item.horizon" (click)="selectHorizon(item.horizon)">
                  <div class="horizon-title">
                    <strong>{{ horizonLabel(item.horizon) }}</strong>
                    <nz-tag [nzColor]="levelColor(item.risk_level)">{{ levelLabel(item.risk_level) }}</nz-tag>
                  </div>
                  <div class="horizon-score">{{ scoreText(item.severity_score) }}</div>
                  <div class="muted">规则严重度 · 点击查看驱动</div>
                </nz-card>
              }
            </div>

            <nz-card class="section" nzSize="small" nzTitle="风险严重度与大盘走势">
              <div class="chart-note">
                <span class="muted">左轴：{{ timeline?.benchmark_name || '沪深300' }}归一化走势（首日 = 100）；右轴：{{ horizonLabel(selectedHorizon) }}规则严重度与回撤幅度。</span>
                <span class="muted">同向或反向变化用于解释规则响应，不等同于预测能力。</span>
                @if (timeline) { <span class="muted">{{ timelineScopeSummary() }}</span> }
              </div>
              @if (timelineErrorMessage) {
                <nz-alert nzType="warning" nzShowIcon nzMessage="历史时间线暂不可用" [nzDescription]="timelineErrorMessage"></nz-alert>
              } @else if (timelineOptions) {
                <div echarts [options]="timelineOptions" class="risk-chart"></div>
              } @else {
                <nz-empty nzNotFoundContent="没有足够历史数据绘制风险走势"></nz-empty>
              }
            </nz-card>

            <nz-card class="section" nzSize="small" [nzTitle]="horizonLabel(selectedHorizon) + ' · 风险分量贡献走势'">
              <div class="chart-note">
                <span class="muted">六个分量按规则权重后的贡献堆叠；总高度对应当日该期限严重度。</span>
                <span class="muted">可用于定位严重度变化来自趋势、广度、波动、流动性、相关性还是集中度。</span>
              </div>
              @if (componentTimelineOptions) {
                <div echarts [options]="componentTimelineOptions" class="factor-chart"></div>
              } @else {
                <nz-empty nzNotFoundContent="没有风险分量历史"></nz-empty>
              }
            </nz-card>

            @if (currentHorizon(); as current) {
              <div class="content-grid">
                <nz-card nzSize="small" [nzTitle]="horizonLabel(current.horizon) + ' · 风险分量'">
                  @for (component of current.components; track component.code) {
                    <div class="component">
                      <div class="component-row">
                        <span class="component-name">{{ component.label }} <nz-tag *ngIf="component.status === 'DEGRADED'" nzColor="orange">代理</nz-tag></span>
                        <span class="component-score">{{ component.score | number:'1.0-1' }} / 100 · 权重 {{ component.weight | percent:'1.0-0' }}</span>
                      </div>
                      <nz-progress [nzPercent]="component.score" [nzShowInfo]="false" [nzStrokeColor]="scoreColor(component.score)"></nz-progress>
                      <div class="muted">{{ component.summary }}</div>
                    </div>
                  }
                </nz-card>

                <nz-card nzSize="small" [nzTitle]="horizonLabel(current.horizon) + ' · Top Drivers'">
                  <nz-table #driverTable [nzData]="current.top_drivers" [nzShowPagination]="false" nzSize="small">
                    <thead><tr><th>驱动</th><th>方向</th><th>观测 / 门槛</th><th>贡献</th></tr></thead>
                    <tbody>
                      @for (driver of driverTable.data; track driver.feature_code) {
                        <tr>
                          <td><strong>{{ driver.label }}</strong><br><span class="muted">{{ driver.description }}</span></td>
                          <td><nz-tag [nzColor]="driver.direction === 'UP_RISK' ? 'red' : 'green'">{{ driver.direction === 'UP_RISK' ? '推高风险' : '压低风险' }}</nz-tag></td>
                          <td>{{ observedText(driver) }}</td>
                          <td>{{ driver.contribution | number:'1.0-2' }}</td>
                        </tr>
                      }
                    </tbody>
                  </nz-table>
                </nz-card>
              </div>
            }
          } @else {
            <nz-card nzSize="small"><nz-empty nzNotFoundContent="没有足够数据形成期限判断"></nz-empty></nz-card>
          }

          <nz-card class="section" nzSize="small" nzTitle="数据质量与指数覆盖">
            <div class="quality-grid">
              <div class="quality-item"><strong>{{ result.data_quality.confidence_score | number:'1.0-1' }}</strong><span class="muted">数据置信度 / 100</span></div>
              <div class="quality-item"><strong>{{ result.data_quality.resolved_index_count }} / {{ result.data_quality.expected_index_count }}</strong><span class="muted">已解析核心指数</span></div>
              <div class="quality-item"><strong>{{ result.data_quality.usable_index_count }} / {{ result.data_quality.expected_index_count }}</strong><span class="muted">历史可用核心指数</span></div>
              <div class="quality-item"><strong>{{ breadthLabel(result.data_quality) }}</strong><span class="muted">{{ breadthCoverageText(result.data_quality) }}</span></div>
            </div>
            <nz-table #coverageTable [nzData]="result.data_quality.index_coverage" [nzShowPagination]="false" nzSize="small">
              <thead><tr><th>指数</th><th>身份</th><th>覆盖</th><th>最后日期</th><th>当前可用</th></tr></thead>
              <tbody>
                @for (item of coverageTable.data; track item.exchange + item.symbol) {
                  <tr>
                    <td>{{ item.name }}</td>
                    <td>{{ item.exchange }}.{{ item.symbol }} <span class="muted">#{{ item.security_id ?? '-' }}</span></td>
                    <td>{{ item.observations }} 条 · {{ item.first_date || '-' }}</td>
                    <td>{{ item.last_date || '-' }}</td>
                    <td><nz-tag [nzColor]="item.usable && item.current_on_assessment_date ? 'green' : 'orange'">{{ item.usable && item.current_on_assessment_date ? '通过' : '降级' }}</nz-tag></td>
                  </tr>
                }
              </tbody>
            </nz-table>
            <div class="reason-tags">
              @for (reason of result.data_quality.reason_codes; track reason) { <nz-tag nzColor="orange">{{ reason }}</nz-tag> }
              @for (warning of result.data_quality.breadth_warnings ?? []; track warning) { <nz-tag nzColor="gold">{{ warning }}</nz-tag> }
            </div>
          </nz-card>

          <nz-card class="section" nzSize="small" nzTitle="版本与血缘">
            <nz-descriptions [nzColumn]="2" nzSize="small">
              <nz-descriptions-item nzTitle="Aegis">{{ result.lineage.engine_version }}</nz-descriptions-item>
              <nz-descriptions-item nzTitle="规则集">{{ result.lineage.ruleset_version }}</nz-descriptions-item>
              <nz-descriptions-item nzTitle="输入访问">{{ result.lineage.input_access_mode }}</nz-descriptions-item>
              <nz-descriptions-item nzTitle="主基准 ID">{{ result.lineage.primary_security_id ?? '-' }}</nz-descriptions-item>
              <nz-descriptions-item nzTitle="市场广度方法">{{ result.lineage.breadth_methodology_version || '指数代理' }}</nz-descriptions-item>
              <nz-descriptions-item nzTitle="市场广度来源">{{ result.lineage.breadth_source_table || '-' }}</nz-descriptions-item>
              <nz-descriptions-item nzTitle="输入摘要" [nzSpan]="2"><span class="mono">{{ result.lineage.input_digest }}</span></nz-descriptions-item>
            </nz-descriptions>
          </nz-card>

          <nz-alert class="section" nzType="info" nzShowIcon nzMessage="使用边界" [nzDescription]="result.disclaimer"></nz-alert>
        }
      </nz-spin>
    </div>
  `,
})
export class DomesticMarketRiskPageComponent implements OnInit {
  private readonly api = inject(RiskIntelligenceApiService);

  assessment: DomesticMarketRiskAssessment | null = null;
  timeline: DomesticMarketRiskTimeline | null = null;
  timelineOptions: EChartsOption | null = null;
  componentTimelineOptions: EChartsOption | null = null;
  loading = false;
  errorMessage = '';
  timelineErrorMessage = '';
  asOfDate = '';
  timelineLookback = 60;
  selectedHorizon: RiskHorizonAssessment['horizon'] = '20d';

  ngOnInit(): void {
    this.load();
  }

  load(): void {
    this.loading = true;
    this.errorMessage = '';
    this.timelineErrorMessage = '';
    forkJoin({
      assessment: this.api.getLatestDomesticMarketAssessment('POST_CLOSE', this.asOfDate || undefined),
      timeline: this.api.getDomesticMarketRiskTimeline(
        'POST_CLOSE',
        this.asOfDate || undefined,
        this.timelineLookback,
      ).pipe(
        catchError((error: HttpErrorResponse) => {
          this.timelineErrorMessage = error.error?.detail || error.message || 'Aegis 暂时无法计算历史风险时间线。';
          return of(null);
        }),
      ),
    }).subscribe({
      next: ({ assessment, timeline }) => {
        this.assessment = assessment;
        this.timeline = timeline;
        if (!assessment.horizons.some((item) => item.horizon === this.selectedHorizon)) {
          this.selectedHorizon = assessment.horizons[0]?.horizon ?? '20d';
        }
        this.buildTimelineCharts();
        this.loading = false;
      },
      error: (error: HttpErrorResponse) => {
        this.loading = false;
        this.assessment = null;
        this.timeline = null;
        this.timelineOptions = null;
        this.componentTimelineOptions = null;
        this.errorMessage = error.error?.detail || error.message || 'Aegis 暂时无法读取风险输入。';
      },
    });
  }

  currentHorizon(): RiskHorizonAssessment | null {
    return this.assessment?.horizons.find((item) => item.horizon === this.selectedHorizon) ?? null;
  }

  selectHorizon(horizon: RiskHorizonAssessment['horizon']): void {
    this.selectedHorizon = horizon;
    this.buildTimelineCharts();
  }

  horizonLabel(horizon: string): string {
    return ({ '1d': '1 日', '5d': '5 日', '20d': '20 日', '60d': '60 日' } as Record<string, string>)[horizon] ?? horizon;
  }

  levelLabel(level: RiskLevel): string {
    return ({ LOW: '低风险', MODERATE: '中等风险', HIGH: '高风险', CRITICAL: '极高风险', UNKNOWN: '未知' } as Record<RiskLevel, string>)[level];
  }

  statusLabel(status: RiskAssessmentStatus): string {
    return ({ VALID: '有效', DEGRADED: '降级可用', UNKNOWN: '未知', INVALID: '无效' } as Record<RiskAssessmentStatus, string>)[status];
  }

  levelColor(level: RiskLevel): string {
    return ({ LOW: 'green', MODERATE: 'gold', HIGH: 'orange', CRITICAL: 'red', UNKNOWN: 'default' } as Record<RiskLevel, string>)[level];
  }

  statusColor(status: RiskAssessmentStatus): string {
    return ({ VALID: 'green', DEGRADED: 'orange', UNKNOWN: 'red', INVALID: 'red' } as Record<RiskAssessmentStatus, string>)[status];
  }

  scoreColor(score: number): string {
    if (score >= 65) return '#cf1322';
    if (score >= 45) return '#fa8c16';
    if (score >= 25) return '#d4b106';
    return '#389e0d';
  }

  scoreText(score: number | null): string {
    return score == null ? '—' : score.toFixed(1);
  }

  dateTimeText(value: string | null): string {
    return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '未知';
  }

  degradedDescription(result: DomesticMarketRiskAssessment): string {
    const quality = result.data_quality;
    if ((quality.breadth_expected_security_count ?? 0) > 0) {
      if (quality.reason_codes.includes('SECURITY_BREADTH_STALE_OR_MISSING')) {
        return `全市场宽度覆盖 ${quality.breadth_observed_security_count ?? 0} / ${quality.breadth_expected_security_count ?? 0} 只沪深股票，但截止 ${quality.breadth_as_of_date || '未知'}，未与评估日 ${result.as_of_date || '未知'} 对齐；规则继续使用核心指数代理。`;
      }
      return `全市场聚合已返回，覆盖 ${quality.breadth_observed_security_count ?? 0} / ${quality.breadth_expected_security_count ?? 0} 只沪深股票，但质量门槛未通过；规则继续使用核心指数代理。`;
    }
    return '股票级全市场广度端点尚未可用；页面明确使用七个核心指数代理，不会把缺失数据解释为低风险。';
  }

  breadthLabel(quality: RiskDataQuality): string {
    return quality.breadth_scope === 'FULL_SH_SZ_STOCK_UNIVERSE' ? '沪深全股票' : '指数代理';
  }

  breadthCoverageText(quality: RiskDataQuality): string {
    if ((quality.breadth_expected_security_count ?? 0) <= 0) return '广度范围 CORE_INDEX_PROXY';
    const ratio = quality.breadth_coverage_ratio == null
      ? '—'
      : `${(quality.breadth_coverage_ratio * 100).toFixed(1)}%`;
    return `${quality.breadth_observed_security_count ?? 0} / ${quality.breadth_expected_security_count ?? 0} · ${ratio}`;
  }

  timelineScopeSummary(): string {
    const points = this.timeline?.points ?? [];
    const fullMarket = points.filter((point) => point.breadth_scope === 'FULL_SH_SZ_STOCK_UNIVERSE').length;
    const proxy = points.length - fullMarket;
    return `历史口径：全市场 ${fullMarket} 天 · 核心指数代理 ${proxy} 天`;
  }

  private buildTimelineCharts(): void {
    const timeline = this.timeline;
    if (!timeline || timeline.points.length === 0) {
      this.timelineOptions = null;
      this.componentTimelineOptions = null;
      return;
    }
    const dates = timeline.points.map((point) => point.trade_date);
    const selected = timeline.points.map((point) =>
      point.horizons.find((item) => item.horizon === this.selectedHorizon) ?? null,
    );
    const horizonName = horizonLabelForChart(this.selectedHorizon);
    this.timelineOptions = {
      animation: false,
      color: ['#1677ff', '#fa8c16', '#8c8c8c'],
      tooltip: { trigger: 'axis', axisPointer: { type: 'cross' } },
      legend: { data: [timeline.benchmark_name, `${horizonName}严重度`, '回撤幅度'] },
      grid: { left: 58, right: 62, top: 54, bottom: 72 },
      xAxis: {
        type: 'category',
        boundaryGap: false,
        data: dates,
        axisLabel: { hideOverlap: true },
      },
      yAxis: [
        {
          type: 'value',
          name: `${timeline.benchmark_name}（首日=100）`,
          scale: true,
          splitLine: { lineStyle: { color: '#edf0f4' } },
        },
        {
          type: 'value',
          name: '严重度 / 回撤幅度',
          min: 0,
          max: 100,
          splitLine: { show: false },
        },
      ],
      dataZoom: [
        { type: 'inside', start: 0, end: 100 },
        { type: 'slider', start: 0, end: 100, bottom: 18 },
      ],
      series: [
        {
          name: timeline.benchmark_name,
          type: 'line',
          yAxisIndex: 0,
          showSymbol: false,
          lineStyle: { width: 2 },
          data: timeline.points.map((point) => point.benchmark_normalized),
        },
        {
          name: `${horizonName}严重度`,
          type: 'line',
          yAxisIndex: 1,
          showSymbol: false,
          lineStyle: { width: 2.5 },
          data: selected.map((item) => item?.severity_score ?? null),
        },
        {
          name: '回撤幅度',
          type: 'line',
          yAxisIndex: 1,
          showSymbol: false,
          lineStyle: { width: 1.5, type: 'dashed' },
          areaStyle: { opacity: 0.08 },
          data: timeline.points.map((point) => Math.abs(point.benchmark_drawdown * 100)),
        },
      ],
    };

    const componentMeta = [
      { code: 'TREND_DRAWDOWN', label: '趋势与回撤', color: '#cf1322' },
      { code: 'BREADTH', label: '市场广度', color: '#fa8c16' },
      { code: 'VOLATILITY', label: '波动扩张', color: '#722ed1' },
      { code: 'LIQUIDITY', label: '流动性', color: '#1677ff' },
      { code: 'CORRELATION', label: '相关性传染', color: '#13c2c2' },
      { code: 'CONCENTRATION', label: '集中与分化', color: '#a0d911' },
    ];
    this.componentTimelineOptions = {
      animation: false,
      color: componentMeta.map((item) => item.color),
      tooltip: { trigger: 'axis' },
      legend: { data: componentMeta.map((item) => item.label) },
      grid: { left: 58, right: 24, top: 54, bottom: 72 },
      xAxis: {
        type: 'category',
        boundaryGap: false,
        data: dates,
        axisLabel: { hideOverlap: true },
      },
      yAxis: {
        type: 'value',
        name: '加权贡献',
        min: 0,
        max: 100,
        splitLine: { lineStyle: { color: '#edf0f4' } },
      },
      dataZoom: [
        { type: 'inside', start: 0, end: 100 },
        { type: 'slider', start: 0, end: 100, bottom: 18 },
      ],
      series: componentMeta.map((component) => ({
        name: component.label,
        type: 'line' as const,
        stack: 'severity-contribution',
        showSymbol: false,
        lineStyle: { width: 1 },
        areaStyle: { opacity: 0.5 },
        data: selected.map((item) => item?.component_contributions[component.code] ?? null),
      })),
    };
  }

  observedText(driver: RiskDriver): string {
    const observed = this.metricText(driver.observed_value);
    const threshold = this.metricText(driver.threshold);
    return `${observed} / ${threshold}`;
  }

  private metricText(value: number | string | null): string {
    if (value == null) return '—';
    if (typeof value === 'number') return Math.abs(value) < 1 ? value.toFixed(4) : value.toFixed(2);
    return value;
  }
}

function horizonLabelForChart(horizon: RiskHorizonAssessment['horizon']): string {
  return ({ '1d': '1日', '5d': '5日', '20d': '20日', '60d': '60日' })[horizon];
}
