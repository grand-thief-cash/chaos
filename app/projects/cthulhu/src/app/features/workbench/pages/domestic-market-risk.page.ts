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
import { NzToolTipModule } from 'ng-zorro-antd/tooltip';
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
    NzToolTipModule,
    NgxEchartsModule,
  ],
  styles: [`
    .risk-page { padding: 18px; background: #f5f7fa; min-height: 100%; }
    .page-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; flex-wrap: wrap; margin-bottom: 14px; }
    .page-head h2 { display: flex; align-items: center; gap: 7px; margin: 0 0 4px; font-size: 22px; }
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
    .help-icon { display: inline-flex; align-items: center; justify-content: center; width: 16px; height: 16px; border: 1px solid #91a0b5; border-radius: 50%; color: #526176; font-size: 11px; font-weight: 700; line-height: 1; cursor: help; vertical-align: middle; }
    .severity-scale { display: grid; grid-template-columns: repeat(4, minmax(76px, 1fr)); gap: 4px; margin-top: 12px; font-size: 11px; text-align: center; }
    .severity-scale span { border-radius: 4px; padding: 4px 3px; }
    .scale-low { color: #237804; background: #f6ffed; }
    .scale-moderate { color: #876800; background: #fffbe6; }
    .scale-high { color: #ad4e00; background: #fff7e6; }
    .scale-critical { color: #a8071a; background: #fff1f0; }
    .severity-reason { margin-top: 10px; color: #374151; font-size: 12px; line-height: 1.55; }
    .business-value { margin-top: 9px; padding-top: 9px; border-top: 1px dashed #d9e0e8; color: #374151; font-size: 12px; line-height: 1.55; }
    .business-value strong { margin-right: 5px; }
    .quality-grid { display: grid; grid-template-columns: repeat(4, minmax(110px, 1fr)); gap: 10px; margin-bottom: 12px; }
    .quality-item { border: 1px solid #edf0f4; background: #fafbfc; border-radius: 6px; padding: 10px; }
    .quality-item strong { display: block; font-size: 20px; }
    .section { margin-top: 12px; }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; word-break: break-all; font-size: 11px; }
    .reason-tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
    .alignment-note { margin-top: 12px; padding-top: 10px; border-top: 1px dashed #d9e0e8; color: #526176; font-size: 12px; line-height: 1.6; }
    .alignment-note strong { color: #374151; margin-right: 6px; }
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
          <h2>A 股国内市场风险 <span class="help-icon" nz-tooltip [nzTooltipTitle]="marketRiskHelp" tabindex="0">?</span></h2>
          <div class="subtitle">盘后市场脆弱性监测 · 规则证据可追溯 · 不包含交易建议</div>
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
          @if (result.status === 'UNKNOWN') {
            <nz-alert nzType="error" nzShowIcon nzMessage="当前无法形成风险判断" nzDescription="主基准缺失或有效历史不足，请查看数据质量原因。"></nz-alert>
          }

          <div class="headline">
            <nz-card nzSize="small">
              <div class="headline-score">
                <div class="score">{{ scoreText(result.severity_score) }}</div>
                <div>
                  <nz-tag [nzColor]="levelColor(result.risk_level)">{{ levelLabel(result.risk_level) }}</nz-tag>
                  <div style="font-weight: 600; margin-top: 6px;">20 日规则严重度 <span class="help-icon" nz-tooltip [nzTooltipTitle]="severityHelp" tabindex="0">?</span></div>
                  <div class="muted">市场压力与脆弱性刻度，不是未来下跌概率</div>
                </div>
              </div>
              <div class="severity-scale" aria-label="严重度分级">
                <span class="scale-low">低 0–&lt;25</span>
                <span class="scale-moderate">中 25–&lt;45</span>
                <span class="scale-high">高 45–&lt;65</span>
                <span class="scale-critical">极高 65–100</span>
              </div>
              <div class="severity-reason"><strong>当前分级理由：</strong>{{ severityReason(result) }}</div>
              <div class="business-value"><strong>业务价值</strong><span class="help-icon" nz-tooltip [nzTooltipTitle]="businessValueHelp" tabindex="0">?</span> {{ businessValueSummary }}</div>
            </nz-card>
            <nz-card nzSize="small" nzTitle="快照语义">
              <nz-descriptions [nzColumn]="2" nzSize="small">
                <nz-descriptions-item nzTitle="主体">{{ result.subject_name }} · {{ result.subject_id }}</nz-descriptions-item>
                <nz-descriptions-item nzTitle="状态"><nz-tag nz-tooltip [nzTooltipTitle]="qualityStatusHelp(result.status)" [nzColor]="statusColor(result.status)">{{ statusLabel(result.status) }}</nz-tag></nz-descriptions-item>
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
                    <strong>{{ horizonLabel(item.horizon) }} <span class="help-icon" nz-tooltip [nzTooltipTitle]="horizonHelp(item.horizon)" tabindex="0" (click)="$event.stopPropagation()">?</span></strong>
                    <nz-tag [nzColor]="levelColor(item.risk_level)">{{ levelLabel(item.risk_level) }}</nz-tag>
                  </div>
                  <div class="horizon-score">{{ scoreText(item.severity_score) }}</div>
                  <div class="muted">规则严重度 · 点击查看驱动</div>
                </nz-card>
              }
            </div>

            <nz-card class="section" nzSize="small" nzTitle="风险严重度与大盘走势">
              <div class="chart-note">
                <span class="muted">左轴：{{ timeline?.benchmark_name || '沪深300' }}归一化走势（首日 = 100）；右轴：{{ horizonLabel(selectedHorizon) }}规则严重度与回撤幅度。 <span class="help-icon" nz-tooltip [nzTooltipTitle]="comparisonChartHelp" tabindex="0">?</span></span>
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
                        <span class="component-name">{{ component.label }} <span class="help-icon" nz-tooltip [nzTooltipTitle]="componentHelp(component.code)" tabindex="0">?</span> <nz-tag *ngIf="component.status === 'DEGRADED'" nzColor="orange">代理</nz-tag></span>
                        <span class="component-score">{{ component.score | number:'1.0-1' }} / 100 · 权重 {{ component.weight | percent:'1.0-0' }}</span>
                      </div>
                      <nz-progress [nzPercent]="component.score" [nzShowInfo]="false" [nzStrokeColor]="scoreColor(component.score)"></nz-progress>
                      <div class="muted">{{ component.summary }}</div>
                    </div>
                  }
                </nz-card>

                <nz-card nzSize="small" [nzTitle]="horizonLabel(current.horizon) + ' · Top Drivers'">
                  <nz-table #driverTable [nzData]="current.top_drivers" [nzShowPagination]="false" nzSize="small">
                    <thead><tr><th>驱动 <span class="help-icon" nz-tooltip [nzTooltipTitle]="driverHelp" tabindex="0">?</span></th><th>方向 <span class="help-icon" nz-tooltip [nzTooltipTitle]="directionHelp" tabindex="0">?</span></th><th>观测 / 门槛 <span class="help-icon" nz-tooltip [nzTooltipTitle]="thresholdHelp" tabindex="0">?</span></th><th>贡献 <span class="help-icon" nz-tooltip [nzTooltipTitle]="contributionHelp" tabindex="0">?</span></th></tr></thead>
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
              <div class="quality-item"><strong>{{ result.data_quality.confidence_score | number:'1.0-1' }}</strong><span class="muted">数据置信度 / 100 <span class="help-icon" nz-tooltip [nzTooltipTitle]="confidenceHelp" tabindex="0">?</span></span></div>
              <div class="quality-item"><strong>{{ result.data_quality.resolved_index_count }} / {{ result.data_quality.expected_index_count }}</strong><span class="muted">已解析核心指数 <span class="help-icon" nz-tooltip [nzTooltipTitle]="resolvedHelp" tabindex="0">?</span></span></div>
              <div class="quality-item"><strong>{{ result.data_quality.usable_index_count }} / {{ result.data_quality.expected_index_count }}</strong><span class="muted">历史可用核心指数 <span class="help-icon" nz-tooltip [nzTooltipTitle]="usableHelp" tabindex="0">?</span></span></div>
              <div class="quality-item"><strong>{{ breadthLabel(result.data_quality) }}</strong><span class="muted">{{ breadthCoverageText(result.data_quality) }} <span class="help-icon" nz-tooltip [nzTooltipTitle]="breadthHelp" tabindex="0">?</span></span></div>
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
              @for (reason of result.data_quality.reason_codes; track reason) { <nz-tag nzColor="orange" nz-tooltip [nzTooltipTitle]="reasonHelp(reason)">{{ reasonLabel(reason) }}</nz-tag> }
              @for (warning of result.data_quality.breadth_warnings ?? []; track warning) { <nz-tag nzColor="gold">{{ warning }}</nz-tag> }
            </div>
            @if (result.data_quality.alignment_note) {
              <div class="alignment-note"><strong>数据对齐说明</strong><span class="help-icon" nz-tooltip [nzTooltipTitle]="alignmentHelp" tabindex="0">?</span> {{ result.data_quality.alignment_note }}</div>
            }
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
  readonly marketRiskHelp = '这里监测的是A股整体市场结构在盘后时点暴露出的压力与脆弱性，回答“风险是否正在积聚、主要来自哪里”，不预测下一交易日涨跌。';
  readonly severityHelp = '严重度把趋势与回撤、全市场广度、波动扩张、流动性、相关性传染、集中与分化六项规则按30%、20%、20%、10%、10%、10%加权为0–100分。分级为：低[0,25)、中等[25,45)、高[45,65)、极高[65,100]。高或低来自当前可观测规则及其贡献，不是主观标签，也不是未来下跌概率。';
  readonly businessValueHelp = '严重度的用途是建立统一、可重复、可解释的盘后风险语言，并触发不同强度的风险复核；具体交易动作仍需结合组合约束、持仓暴露和投资判断。';
  readonly businessValueSummary = '把跨日期、跨期限的市场压力转成同一尺度，帮助盘后确定复核优先级，检查新增风险暴露、集中度和流动性，并判断是否需要进一步评估对冲。';
  readonly comparisonChartHelp = '将严重度和大盘走势叠加，是为了检验规则能否随压力积聚、回撤和修复而合理响应。它展示同步性和解释力，不证明预测能力。';
  readonly driverHelp = 'Top Drivers 是当前期限内贡献绝对值最大的可观测证据，按对总严重度的影响排序。';
  readonly directionHelp = '“推高风险”表示该观测增加严重度；“压低风险”表示该观测抵消部分风险。';
  readonly thresholdHelp = '观测是本次实际计算值；门槛是规则开始产生显著风险响应的参考值。二者使用相同量纲。';
  readonly contributionHelp = '贡献等于该规则映射后的分量得分乘以权重；六个分量贡献相加得到严重度。';
  readonly confidenceHelp = '这是输入数据完整性与可用性的质量分，不是风险判断正确率。核心指数完整占30分，全市场广度有效占20分，其余为基础分，并对缺失或过期数据扣分。';
  readonly resolvedHelp = '已解析表示配置中的核心指数能够在证券主数据中找到唯一身份。';
  readonly usableHelp = '历史可用表示该指数在计算日有行情，且历史条数达到规则要求；可解析不等于历史足够。';
  readonly breadthHelp = '沪深全股票使用SH/SZ全部合格A股的上涨比例、均线参与度和新高/新低；只有该截面不可用时才显示核心指数代理。';
  readonly alignmentHelp = '不同数据源可能晚一个交易日。系统选择核心指数与有效全市场宽度都存在的最后共同交易日计算，并在这里保留各源原始最新日期。';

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

  severityReason(result: DomesticMarketRiskAssessment): string {
    const horizon = result.horizons.find((item) => item.horizon === '20d');
    if (!horizon || horizon.severity_score == null) return '有效输入不足，当前不能形成分级。';
    const score = horizon.severity_score;
    const band = score < 25 ? '0–<25 的低风险档'
      : score < 45 ? '25–<45 的中等风险档'
        : score < 65 ? '45–<65 的高风险档'
          : '65–100 的极高风险档';
    const leaders = [...horizon.components]
      .sort((left, right) => right.contribution - left.contribution)
      .slice(0, 3)
      .map((item) => `${item.label} ${item.score.toFixed(1)}分（加权贡献 ${item.contribution.toFixed(1)}）`)
      .join('、');
    return `20日得分 ${score.toFixed(1)}，落在${band}，所以判为${this.levelLabel(horizon.risk_level)}。主要来源：${leaders || '暂无可用分量'}。`;
  }

  horizonHelp(horizon: RiskHorizonAssessment['horizon']): string {
    return ({
      '1d': '1日观察当日冲击和即时压力，最敏感但噪声也最大。',
      '5d': '5日观察约一周内风险是否持续，适合识别短期压力扩散。',
      '20d': '20日约对应一个交易月，是页面默认主判断，用于平衡灵敏度和稳定性。',
      '60d': '60日观察中期趋势、回撤和结构性压力，响应较慢但更稳定。',
    })[horizon];
  }

  componentHelp(code: string): string {
    return ({
      TREND_DRAWDOWN: '综合期限收益、相对20/60日均线距离和窗口回撤。跌幅越深、位于均线下方越远、回撤越大，分数越高。',
      BREADTH: '全市场模式综合上涨家数比例、站上MA20/MA60比例和20日新高/新低比例，判断上涨或下跌是否扩散到多数股票。',
      VOLATILITY: '比较5日或20日年化实现波动率与60日基准；短期波动相对长期显著扩张时，分数升高。',
      LIQUIDITY: '比较当日成交额与近20日中位数，并结合期限跌幅；下跌伴随异常成交或成交承接压力时，分数升高。',
      CORRELATION: '衡量七个核心指数20日普通相关性和60日下跌日相关性；同步下跌越强，分散化失效风险越高。',
      CONCENTRATION: '衡量核心指数收益离散度，以及中证1000、创业板、科创50相对沪深300的风格价差；风险集中在少数风格时分数升高。',
    } as Record<string, string>)[code] ?? '该分量由版本化规则把可观测指标映射为0–100分，再按固定权重计入总严重度。';
  }

  qualityStatusHelp(status: RiskAssessmentStatus): string {
    return ({
      VALID: '核心指数和全市场宽度均满足身份、日期、历史长度与质量门槛。',
      DEGRADED: '仍可形成判断，但至少一项输入改用代理或未满足完整质量门槛；具体原因在页面底部。',
      UNKNOWN: '主基准缺失或历史不足，不能形成可信的风险分级。',
      INVALID: '输入违反校验约束，本次结果不可使用。',
    })[status];
  }

  reasonLabel(reason: string): string {
    return ({
      CORE_INDEX_NOT_RESOLVED: '核心指数身份缺失',
      CORE_INDEX_HISTORY_INCOMPLETE: '核心指数历史不足',
      CORE_INDEX_STALE_OR_MISSING: '核心指数日期缺失',
      SECURITY_BREADTH_NOT_AVAILABLE: '全市场宽度不可用',
      SECURITY_BREADTH_STALE_OR_MISSING: '全市场宽度日期缺失',
      SECURITY_BREADTH_DEGRADED: '全市场宽度质量降级',
      SECURITY_BREADTH_HISTORY_INCOMPLETE: '全市场宽度历史不足',
      PRIMARY_INDEX_MISSING: '主基准缺失',
      PRIMARY_HISTORY_INSUFFICIENT: '主基准历史不足',
      NO_COMMON_ASSESSMENT_DATE: '没有共同计算日期',
    } as Record<string, string>)[reason] ?? reason;
  }

  reasonHelp(reason: string): string {
    return `质量原因代码：${reason}。该原因会影响数据置信度、结果状态或广度计算口径。`;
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
