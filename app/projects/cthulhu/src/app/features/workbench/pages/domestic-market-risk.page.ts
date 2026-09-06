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
  EarlyWarningLevel,
  EarlyWarningState,
  RiskAssessmentStatus,
  RiskComponent,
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
    .headline { display: grid; grid-template-columns: minmax(520px, 2.25fr) minmax(250px, .75fr); gap: 12px; margin: 12px 0; }
    .warning-head { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
    .warning-title { font-size: 17px; font-weight: 650; margin-right: 3px; }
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
    .warning-score-grid { display: grid; grid-template-columns: repeat(2, minmax(130px, 1fr)); gap: 8px; margin-top: 12px; }
    .warning-score-item { border: 1px solid #e5eaf0; border-radius: 6px; padding: 9px; background: #fafcff; }
    .warning-score-item strong { display: block; font-size: 24px; font-variant-numeric: tabular-nums; }
    .business-alert { margin-top: 10px; padding: 10px 12px; border-left: 4px solid #fa8c16; border-radius: 4px; background: #fffaf0; color: #374151; font-size: 12px; line-height: 1.55; }
    .business-alert strong { display: block; color: #1f2937; margin-bottom: 2px; }
    .state-basis { margin-top: 7px; color: #596579; font-size: 11px; }
    .alert-scale { display: grid; grid-template-columns: repeat(5, minmax(72px, 1fr)); gap: 4px; margin-top: 9px; font-size: 11px; text-align: center; }
    .alert-scale span { padding: 4px; border-radius: 4px; background: #f3f5f8; color: #526176; }
    .snapshot-compact { display: grid; gap: 8px; }
    .snapshot-item { display: flex; justify-content: space-between; gap: 10px; padding-bottom: 7px; border-bottom: 1px solid #f0f2f5; font-size: 12px; }
    .snapshot-item:last-child { padding-bottom: 0; border-bottom: 0; }
    .snapshot-item strong { text-align: right; font-weight: 600; }
    .metric-evidence { margin-top: 3px; color: #526176; font-size: 11px; line-height: 1.5; }
    .experimental-note { margin-top: 9px; color: #8c6d1f; font-size: 12px; }
    .warning-matrix { display: grid; grid-template-columns: 110px repeat(2, minmax(150px, 1fr)); gap: 6px; align-items: stretch; }
    .matrix-axis { display: flex; align-items: center; justify-content: center; color: #6b7280; font-size: 12px; text-align: center; }
    .matrix-cell { border: 1px solid #e5eaf0; border-radius: 6px; padding: 10px; background: #fafbfc; }
    .matrix-cell.active { border-color: #fa8c16; background: #fff7e6; box-shadow: 0 0 0 1px rgba(250,140,22,.12); }
    .matrix-cell strong { display: block; margin-bottom: 3px; }
    .warning-dimensions { display: grid; grid-template-columns: repeat(2, minmax(320px, 1fr)); gap: 12px; }
    .industry-intro { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
    .industry-name { font-weight: 600; white-space: nowrap; }
    .industry-score { font-variant-numeric: tabular-nums; font-weight: 650; }
    .validation-summary { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
    .baseline-heading { margin: 14px 0 8px; color: #4b5563; font-size: 13px; font-weight: 600; }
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
      .headline, .content-grid, .warning-dimensions { grid-template-columns: 1fr; }
      .horizons, .quality-grid { grid-template-columns: repeat(2, minmax(120px, 1fr)); }
      .warning-matrix { grid-template-columns: 80px repeat(2, minmax(110px, 1fr)); }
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
              @if (result.early_warning; as warning) {
                <div class="headline-score">
                  <div style="width: 100%;">
                    <div class="warning-head">
                      <span class="warning-title">结构性风险预警 <span class="help-icon" nz-tooltip [nzTooltipTitle]="earlyWarningHelp" tabindex="0">?</span></span>
                      <nz-tag [nzColor]="warningStateColor(warning.state)">{{ warningStateLabel(warning.state) }}</nz-tag>
                      <nz-tag [nzColor]="businessAlertColor(warning.alert_level)">{{ businessAlertLevelLabel(warning.alert_level) }}</nz-tag>
                    </div>
                    <div class="muted">{{ warning.summary }}</div>
                  </div>
                </div>
                <div class="warning-score-grid">
                  <div class="warning-score-item">
                    <strong>{{ warning.structural_fragility_score | number:'1.0-1' }}</strong>
                    <span class="muted">结构脆弱度 <span class="help-icon" nz-tooltip [nzTooltipTitle]="structuralHelp" tabindex="0">?</span></span>
                  </div>
                  <div class="warning-score-item">
                    <strong>{{ warning.fracture_signal_score | number:'1.0-1' }}</strong>
                    <span class="muted">破裂信号 <span class="help-icon" nz-tooltip [nzTooltipTitle]="fractureHelp" tabindex="0">?</span></span>
                  </div>
                </div>
                <div class="business-alert">
                  <strong>{{ businessAlertLevelLabel(warning.alert_level) }} · Business Alert</strong>
                  {{ warning.business_alert }}
                  <div class="state-basis">本级触发：{{ warning.state_basis }}</div>
                </div>
                <div class="alert-scale">
                  <span>L0 正常</span><span>L1 关注</span><span>L2 预警</span><span>L3 警报</span><span>R1 修复</span>
                </div>
                <div class="experimental-note">实验规则 · 按需计算 · 不落库 · 未通过历史门禁前不得宣称预测有效</div>
              } @else {
                <nz-empty nzNotFoundContent="结构性预警输入不足"></nz-empty>
              }
            </nz-card>
            <nz-card nzSize="small" nzTitle="数据快照">
              <div class="snapshot-compact">
                <div class="snapshot-item"><span class="muted">计算截面</span><strong>{{ result.as_of_date || '未知' }}</strong></div>
                <div class="snapshot-item"><span class="muted">快照</span><strong>盘后 POST_CLOSE</strong></div>
                <div class="snapshot-item"><span class="muted">输入质量</span><nz-tag nz-tooltip [nzTooltipTitle]="qualityStatusHelp(result.status)" [nzColor]="statusColor(result.status)">{{ statusLabel(result.status) }}</nz-tag></div>
                <div class="snapshot-item"><span class="muted">数据截止</span><strong>{{ dateTimeText(result.data_cutoff_time) }}</strong></div>
              </div>
            </nz-card>
          </div>

          @if (result.early_warning; as warning) {
            <nz-card class="section" nzSize="small" nzTitle="结构脆弱度 × 破裂信号">
              <div class="warning-matrix">
                <div class="matrix-axis"></div>
                <div class="matrix-axis">破裂信号低</div>
                <div class="matrix-axis">破裂信号高</div>
                <div class="matrix-axis">结构脆弱度低</div>
                <div class="matrix-cell" [class.active]="warning.state === 'NORMAL' || warning.state === 'REPAIR'">
                  <strong>正常 / 修复</strong><span class="muted">没有形成结构性预警，或此前压力正在修复。</span>
                </div>
                <div class="matrix-cell" [class.active]="warning.state === 'BREAKING'">
                  <strong>外生冲击 / 局部破裂</strong><span class="muted">快速压力已出现，但此前结构脆弱度不高。</span>
                </div>
                <div class="matrix-axis">结构脆弱度高</div>
                <div class="matrix-cell" [class.active]="warning.state === 'BUILDUP' || warning.state === 'FRAGILE'">
                  <strong>积累 / 脆弱</strong><span class="muted">泡沫可能继续，但对任何催化剂更加敏感。</span>
                </div>
                <div class="matrix-cell" [class.active]="warning.state === 'CONTAGION'">
                  <strong>破裂并扩散</strong><span class="muted">脆弱结构与快速破裂同时出现，需要升级风险复核。</span>
                </div>
              </div>
            </nz-card>

            <div class="warning-dimensions section">
              <nz-card nzSize="small" nzTitle="慢变量 · 结构脆弱度">
                @for (component of warning.structural_dimensions; track component.code) {
                  <div class="component">
                    <div class="component-row">
                      <span class="component-name">{{ component.label }} <span class="help-icon" nz-tooltip [nzTooltipTitle]="warningDimensionHelp(component.code)" tabindex="0">?</span></span>
                      <span class="component-score"><nz-tag [nzColor]="warningDimensionLevelColor(component.score)">{{ warningDimensionLevelLabel(component.score) }}</nz-tag> {{ component.score | number:'1.0-1' }} · 权重 {{ component.weight | percent:'1.0-0' }}</span>
                    </div>
                    <nz-progress [nzPercent]="component.score" [nzShowInfo]="false" [nzStrokeColor]="scoreColor(component.score)"></nz-progress>
                    <div class="muted">{{ component.summary }}</div>
                    <div class="metric-evidence">{{ warningMetricSummary(component) }}</div>
                  </div>
                }
              </nz-card>
              <nz-card nzSize="small" nzTitle="快变量 · 破裂信号">
                @for (component of warning.fracture_dimensions; track component.code) {
                  <div class="component">
                    <div class="component-row">
                      <span class="component-name">{{ component.label }} <span class="help-icon" nz-tooltip [nzTooltipTitle]="warningDimensionHelp(component.code)" tabindex="0">?</span></span>
                      <span class="component-score"><nz-tag [nzColor]="warningDimensionLevelColor(component.score)">{{ warningDimensionLevelLabel(component.score) }}</nz-tag> {{ component.score | number:'1.0-1' }} · 权重 {{ component.weight | percent:'1.0-0' }}</span>
                    </div>
                    <nz-progress [nzPercent]="component.score" [nzShowInfo]="false" [nzStrokeColor]="scoreColor(component.score)"></nz-progress>
                    <div class="muted">{{ component.summary }}</div>
                    <div class="metric-evidence">{{ warningMetricSummary(component) }}</div>
                  </div>
                }
              </nz-card>
            </div>

            @if (warning.industry_signals.length) {
              <nz-card class="section" nzSize="small" nzTitle="行业结构风险">
                <div class="industry-intro">
                  <span class="muted">申万一级行业 {{ warning.industry_universe_size }} 个 · 行业截面 {{ warning.industry_as_of_date || '未知' }} · 融资截面 {{ warning.leverage_as_of_date || '未知' }} <span class="help-icon" nz-tooltip [nzTooltipTitle]="industryRiskHelp" tabindex="0">?</span></span>
                  <span class="muted">列出综合风险最高的 10 个行业；高分是专项复核入口，不是交易排名。</span>
                </div>
                <nz-table #industryTable [nzData]="warning.industry_signals.slice(0, 10)" [nzShowPagination]="false" nzSize="small" [nzScroll]="{ x: '1120px' }">
                  <thead>
                    <tr>
                      <th nzLeft>行业</th><th>综合</th><th>拥挤</th><th>估值</th><th>20日相对收益</th><th>5日成交占比</th><th>占比历史分位</th><th>成交/252日中位</th><th>PE / 分位</th><th>PB / 分位</th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (item of industryTable.data; track item.category_id) {
                      <tr>
                        <td nzLeft><span class="industry-name">{{ item.name }}</span><div class="muted">{{ item.index_code || item.code }}</div></td>
                        <td><nz-tag [nzColor]="warningDimensionLevelColor(item.risk_score)">{{ warningDimensionLevelLabel(item.risk_score) }}</nz-tag><span class="industry-score">{{ item.risk_score | number:'1.0-1' }}</span></td>
                        <td>{{ item.crowding_score | number:'1.0-1' }}</td>
                        <td>{{ item.valuation_score | number:'1.0-1' }}</td>
                        <td>{{ nullablePercent(item.relative_return_20d) }}</td>
                        <td>{{ nullablePercent(item.amount_share_5d) }}</td>
                        <td>{{ nullablePercentile(item.amount_share_percentile) }}</td>
                        <td>{{ nullableMultiple(item.amount_to_252d_median) }}</td>
                        <td>{{ nullableNumber(item.pe) }} / {{ nullablePercentile(item.pe_percentile) }}</td>
                        <td>{{ nullableNumber(item.pb) }} / {{ nullablePercentile(item.pb_percentile) }}</td>
                      </tr>
                    }
                  </tbody>
                </nz-table>
              </nz-card>
            }

            @if (warning.unavailable_dimensions.length) {
              <div class="alignment-note"><strong>尚未接入的结构维度</strong>{{ unavailableDimensionsLabel(warning.unavailable_dimensions) }}。这些缺口不按零分处理。</div>
            }
          }

          <nz-card class="section" nzSize="small" nzTitle="实验性预警与大盘走势">
            <div class="chart-note">
              <span class="muted">结构脆弱度回答“是否已经积累可燃结构”；破裂信号回答“内部是否开始断裂”。</span>
              <span class="muted">只有历史前视验证通过后，才允许把它称为有效预警。</span>
            </div>
            @if (timelineErrorMessage) {
              <nz-alert nzType="warning" nzShowIcon nzMessage="历史时间线暂不可用" [nzDescription]="timelineErrorMessage"></nz-alert>
            } @else if (earlyWarningTimelineOptions) {
              <div echarts [options]="earlyWarningTimelineOptions" class="risk-chart"></div>
            } @else {
              <nz-empty nzNotFoundContent="没有足够历史数据绘制实验性预警"></nz-empty>
            }
          </nz-card>

          @if (timeline?.early_warning_validation; as validation) {
            <nz-card class="section" nzSize="small" nzTitle="预警有效性门禁">
              <div class="validation-summary">
                <nz-tag [nzColor]="validation.status === 'RESEARCH_READY' ? 'green' : validation.status === 'PRELIMINARY' ? 'gold' : 'orange'">{{ validationStatusLabel(validation.status) }}</nz-tag>
                <span class="muted">全市场样本 {{ validation.full_market_observations }} 天 · 排除指数代理 {{ validation.proxy_observations }} 天</span>
              </div>
              <nz-table #validationTable [nzData]="validation.metrics" [nzShowPagination]="false" nzSize="small">
                <thead><tr><th>候选信号</th><th>职责</th><th>验证窗口</th><th>样本</th><th>与对应不利波动相关性</th><th>高信号事件率 / 基准</th><th>提升倍数</th></tr></thead>
                <tbody>
                  @for (metric of validationTable.data; track metric.signal_code + metric.window_direction + metric.window_days) {
                    <tr>
                      <td>{{ validationSignalLabel(metric.signal_code) }}</td>
                      <td>{{ validationRoleLabel(metric.validation_role) }}</td>
                      <td>{{ validationWindowLabel(metric.window_direction, metric.window_days) }}</td>
                      <td>{{ metric.labeled_observations }}</td>
                      <td>{{ nullableNumber(metric.correlation_with_adverse_excursion) }}</td>
                      <td>{{ nullablePercent(metric.high_signal_event_rate) }} / {{ nullablePercent(metric.unconditional_event_rate) }}</td>
                      <td>{{ nullableNumber(metric.event_rate_lift) }}</td>
                    </tr>
                  }
                </tbody>
              </nz-table>
              @for (caveat of validation.caveats; track caveat) { <div class="muted" style="margin-top: 5px;">· {{ caveat }}</div> }
            </nz-card>
          }

          @if (result.horizons.length) {
            <div class="baseline-heading">旧规则严重度：保留为滞后压力对照组，不再代表早期预警</div>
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

            <nz-card class="section" nzSize="small" nzTitle="旧规则严重度与大盘走势（滞后对照）">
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
              <nz-descriptions-item nzTitle="行业结构方法">{{ result.lineage.industry_methodology_version || '-' }}</nz-descriptions-item>
              <nz-descriptions-item nzTitle="行业数据来源">{{ result.lineage.industry_source_table || '-' }}</nz-descriptions-item>
              <nz-descriptions-item nzTitle="行业数据日期">{{ result.lineage.industry_as_of_date || '-' }}</nz-descriptions-item>
              <nz-descriptions-item nzTitle="融资数据日期">{{ result.lineage.margin_as_of_date || '-' }}</nz-descriptions-item>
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
  earlyWarningTimelineOptions: EChartsOption | null = null;
  timelineOptions: EChartsOption | null = null;
  componentTimelineOptions: EChartsOption | null = null;
  loading = false;
  errorMessage = '';
  timelineErrorMessage = '';
  asOfDate = '';
  timelineLookback = 60;
  selectedHorizon: RiskHorizonAssessment['horizon'] = '20d';
  readonly marketRiskHelp = '这里监测的是A股整体市场结构在盘后时点暴露出的压力与脆弱性，回答“风险是否正在积聚、主要来自哪里”，不预测下一交易日涨跌。';
  readonly earlyWarningHelp = '实验性预警不猜测具体新闻，而是分开识别“市场是否积累了容易被刺破的结构”和“市场内部是否已经开始断裂”。结构分60、破裂分55是高信号门槛；45/40开始进入关注。';
  readonly structuralHelp = '慢变量：价格与广度背离、领涨集中、全市场与行业成交拥挤、相关性、行业估值和融资杠杆。高分表示市场对任意催化剂更敏感，但泡沫仍可能继续。';
  readonly industryRiskHelp = '行业综合风险 = 65%行业拥挤 + 35%行业估值。拥挤同时考察该行业自身历史收益位置、相对全行业收益、成交占比历史位置、成交放大和20日领涨持续性；估值使用该行业自身历史PE/PB分位。它回答风险集中在哪里，不生成买卖建议。';
  readonly fractureHelp = '快变量：价格、广度、波动、流动性和跨指数同步性是否正在快速恶化。它识别破裂过程，不负责预测突发事件本身。';
  readonly comparisonChartHelp = '将严重度和大盘走势叠加，是为了检验规则能否随压力积聚、回撤和修复而合理响应。它展示同步性和解释力，不证明预测能力。';
  readonly driverHelp = 'Top Drivers 是当前期限内贡献绝对值最大的可观测证据，按对总严重度的影响排序。';
  readonly directionHelp = '“推高风险”表示该观测增加严重度；“压低风险”表示该观测抵消部分风险。';
  readonly thresholdHelp = '观测是本次实际计算值；门槛是规则开始产生显著风险响应的参考值。二者使用相同量纲。';
  readonly contributionHelp = '贡献等于规则分量得分乘以本次有效权重。缺失维度不会按零分处理，其余可用权重会归一化到100%。';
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
        this.earlyWarningTimelineOptions = null;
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

  warningStateLabel(state: EarlyWarningState): string {
    return ({
      NORMAL: '正常',
      BUILDUP: '风险积累',
      FRAGILE: '结构脆弱',
      BREAKING: '正在破裂',
      CONTAGION: '破裂扩散',
      REPAIR: '修复观察',
    })[state];
  }

  warningStateColor(state: EarlyWarningState): string {
    return ({
      NORMAL: 'green',
      BUILDUP: 'gold',
      FRAGILE: 'orange',
      BREAKING: 'volcano',
      CONTAGION: 'red',
      REPAIR: 'blue',
    })[state];
  }

  businessAlertLevelLabel(level: EarlyWarningLevel): string {
    return ({
      NONE: 'L0 正常',
      WATCH: 'L1 关注',
      WARNING: 'L2 预警',
      ALERT: 'L3 警报',
      RECOVERY: 'R1 修复观察',
    } as Record<EarlyWarningLevel, string>)[level];
  }

  businessAlertColor(level: EarlyWarningLevel): string {
    return ({
      NONE: 'green',
      WATCH: 'gold',
      WARNING: 'orange',
      ALERT: 'red',
      RECOVERY: 'blue',
    } as Record<EarlyWarningLevel, string>)[level];
  }

  warningDimensionLevelLabel(score: number): string {
    if (score >= 60) return '高信号';
    if (score >= 40) return '关注';
    return score === 0 ? '低信号 · 已计算' : '低信号';
  }

  warningDimensionLevelColor(score: number): string {
    if (score >= 60) return 'red';
    if (score >= 40) return 'gold';
    return 'green';
  }

  warningMetricSummary(component: RiskComponent): string {
    const metric = component.metrics;
    if (component.code === 'TURNOVER_CROWDING') {
      return `实际观测：近5日成交额 / 60日中位数 ${this.metricValue(metric['market_amount_to_60d_median'], 2)}×；参与度弱化 ${this.metricPercent(metric['participation_weakness'])}。`;
    }
    if (component.code === 'VOLATILITY_ACCELERATION') {
      return `实际观测：5日 / 20日波动率 ${this.metricValue(metric['volatility_5d_to_20d'], 2)}×；相邻5日加速度 ${this.metricValue(metric['volatility_acceleration'], 2)}×。`;
    }
    if (component.code === 'BREADTH_DIVERGENCE') {
      return `实际观测：20日收益 ${this.metricPercent(metric['primary_return_20d'])}；站上MA20 ${this.metricPercent(metric['above_ma20_ratio'])}；广度动量 ${this.metricPercent(metric['breadth_momentum'])}。`;
    }
    if (component.code === 'LEADERSHIP_CONCENTRATION') {
      return `实际观测：指数收益离散 ${this.metricPercent(metric['cross_index_return_dispersion_20d'])}；最大风格价差 ${this.metricPercent(metric['maximum_style_spread_20d'])}。`;
    }
    if (component.code === 'CORRELATION_FRAGILITY') {
      return `实际观测：全市场相关性 ${this.metricValue(metric['market_correlation_20d'], 2)}；核心指数相关性 ${this.metricValue(metric['core_index_correlation_20d'], 2)}。`;
    }
    if (component.code === 'INDUSTRY_CROWDING') {
      return `实际观测：行业Top3拥挤均值 ${this.metricValue(metric['top3_crowding_average'], 1)}；高拥挤行业占比 ${this.metricPercent(metric['high_crowding_industry_ratio'])}；成交集中度历史分位 ${this.metricPercentile(metric['amount_hhi_percentile'])}。`;
    }
    if (component.code === 'VALUATION_STRETCH') {
      return `实际观测：行业Top5估值分位均值 ${this.metricPercentile(metric['top5_valuation_average'])}；高估值行业占比 ${this.metricPercent(metric['high_valuation_industry_ratio'])}。`;
    }
    if (component.code === 'LEVERAGE_BUILDUP') {
      return `实际观测：两融余额/行业总市值 ${this.metricPercent(metric['margin_to_market_cap'])}；历史分位 ${this.metricPercentile(metric['margin_ratio_percentile'])}；20日变化 ${this.metricPercent(metric['margin_ratio_change_20d'])}。`;
    }
    if (component.code === 'PRICE_BREAK') {
      return `实际观测：1日 ${this.metricPercent(metric['primary_return_1d'])}；5日 ${this.metricPercent(metric['primary_return_5d'])}；距MA20 ${this.metricPercent(metric['ma20_distance'])}。`;
    }
    if (component.code === 'BREADTH_BREAK') {
      return `实际观测：上涨比例 ${this.metricPercent(metric['latest_advance_ratio'])}；广度动量 ${this.metricPercent(metric['breadth_momentum'])}；MA20覆盖5日下降 ${this.metricPercent(metric['above_ma20_drop_5d'])}。`;
    }
    if (component.code === 'LIQUIDITY_WITHDRAWAL') {
      return `实际观测：全市场中位收益 ${this.metricPercent(metric['market_median_return'])}；成交额比 ${this.metricValue(metric['market_amount_to_60d_median'], 2)}×。`;
    }
    if (component.code === 'CONTAGION_TRIGGER') {
      return `实际观测：核心指数5日下跌占比 ${this.metricPercent(metric['negative_core_index_ratio_5d'])}；下行相关性 ${this.metricValue(metric['downside_correlation_60d'], 2)}。`;
    }
    return `实际贡献：${component.contribution.toFixed(2)}。`;
  }

  private metricValue(value: number | string | null | undefined, digits: number): string {
    return typeof value === 'number' ? value.toFixed(digits) : '无数据';
  }

  private metricPercent(value: number | string | null | undefined): string {
    return typeof value === 'number' ? `${(value * 100).toFixed(1)}%` : '无数据';
  }

  private metricPercentile(value: number | string | null | undefined): string {
    return typeof value === 'number' ? `${value.toFixed(1)}%` : '无数据';
  }

  warningDimensionHelp(code: string): string {
    return ({
      BREADTH_DIVERGENCE: '指数仍强、但上涨家数、站上均线比例或新高数量持续收缩时升高，寻找“指数繁荣、内部转弱”的背离。',
      LEADERSHIP_CONCENTRATION: '核心指数收益分化、成长/小盘相对沪深300溢价越极端，说明行情越依赖狭窄风格。',
      TURNOVER_CROWDING: '近5日全市场成交额相对60日中位数升高，并且参与度狭窄时才判为拥挤；单纯放量不会直接成为高风险。',
      CORRELATION_FRAGILITY: '股票或核心指数相关性越高，表面分散的资产越可能暴露于同一叙事，冲击时更容易同步下跌。',
      INDUSTRY_CROWDING: '聚合行业自身历史强势、成交占比抬升、成交放大和持续领涨，寻找资金与叙事集中在少数行业的结构。行业缺失时该维度不参与权重，而不是计零分。',
      VALUATION_STRETCH: '先计算每个申万一级行业PE/PB在自身历史中的分位，再观察高估值是否集中。它不是跨行业直接比较绝对PE。',
      LEVERAGE_BUILDUP: '将融资融券余额除以31个申万一级行业总市值，结合该比例的历史分位与20/60日增速，观察杠杆是否在高位继续积累。',
      PRICE_BREAK: '使用1/5日跌幅、相对MA20距离和20日回撤识别价格结构是否开始断裂。',
      BREADTH_BREAK: '上涨比例、MA20覆盖率和新低比例的短期恶化，识别抛售是否由少数股票扩散。',
      VOLATILITY_ACCELERATION: '比较5日与20日波动率以及最近两个5日窗口，关注波动上升速度而不是已经很高的绝对水平。',
      LIQUIDITY_WITHDRAWAL: '全市场中位收益转负并伴随成交显著异常时，表示承接能力可能下降。',
      CONTAGION_TRIGGER: '核心指数大面积同步下跌、下行相关性升高时，表示局部破裂可能开始传染。',
    } as Record<string, string>)[code] ?? '实验性候选维度，必须通过历史前视验证后才能晋级。';
  }

  unavailableDimensionsLabel(values: string[]): string {
    const labels = {
      VALUATION: '估值历史分位',
      LEVERAGE: '融资杠杆',
      INDUSTRY_CROWDING: '行业级成交拥挤',
      FULL_MARKET_BREADTH: '全市场广度',
    } as Record<string, string>;
    return values.map((value) => labels[value] ?? value).join('、');
  }

  validationStatusLabel(status: string): string {
    return ({
      INSUFFICIENT_FULL_MARKET_HISTORY: '样本不足，禁止宣称有效',
      PRELIMINARY: '初步证据，尚未晋级',
      RESEARCH_READY: '达到研究样本门槛',
    } as Record<string, string>)[status] ?? status;
  }

  validationSignalLabel(code: string): string {
    return ({
      STRUCTURAL_FRAGILITY: '结构脆弱度',
      FRACTURE_SIGNAL: '破裂信号',
      LEGACY_20D_SEVERITY: '旧20日严重度',
    } as Record<string, string>)[code] ?? code;
  }

  validationRoleLabel(role: string): string {
    return role === 'LEADING' ? '领先筛选' : role === 'CONFIRMING' ? '断裂确认' : role;
  }

  validationWindowLabel(direction: string, days: number): string {
    return `${direction === 'FORWARD' ? '未来' : direction === 'TRAILING' ? '过去' : ''}${days} 日`;
  }

  nullableNumber(value: number | null): string {
    return value == null ? '—' : value.toFixed(3);
  }

  nullablePercent(value: number | null): string {
    return value == null ? '—' : `${(value * 100).toFixed(1)}%`;
  }

  nullablePercentile(value: number | null): string {
    return value == null ? '—' : `${value.toFixed(1)}%`;
  }

  nullableMultiple(value: number | null): string {
    return value == null ? '—' : `${value.toFixed(2)}×`;
  }

  private buildTimelineCharts(): void {
    const timeline = this.timeline;
    if (!timeline || timeline.points.length === 0) {
      this.earlyWarningTimelineOptions = null;
      this.timelineOptions = null;
      this.componentTimelineOptions = null;
      return;
    }
    const dates = timeline.points.map((point) => point.trade_date);
    const selected = timeline.points.map((point) =>
      point.horizons.find((item) => item.horizon === this.selectedHorizon) ?? null,
    );
    const horizonName = horizonLabelForChart(this.selectedHorizon);
    this.earlyWarningTimelineOptions = {
      animation: false,
      color: ['#1677ff', '#fa8c16', '#cf1322'],
      tooltip: { trigger: 'axis', axisPointer: { type: 'cross' } },
      legend: { data: [timeline.benchmark_name, '结构脆弱度', '破裂信号'] },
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
          name: '实验信号 / 100',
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
          name: '结构脆弱度',
          type: 'line',
          yAxisIndex: 1,
          showSymbol: false,
          lineStyle: { width: 2.5 },
          data: timeline.points.map((point) => point.structural_fragility_score ?? null),
        },
        {
          name: '破裂信号',
          type: 'line',
          yAxisIndex: 1,
          showSymbol: false,
          lineStyle: { width: 2.5 },
          data: timeline.points.map((point) => point.fracture_signal_score ?? null),
        },
      ],
    };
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
