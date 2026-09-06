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

import {
  DomesticMarketRiskAssessment,
  IndustryRiskSignal,
} from '../models/risk-intelligence.model';
import { RiskIntelligenceApiService } from '../services/risk-intelligence-api.service';

type IndustryBand = 'ALL' | 'HIGH' | 'WATCH' | 'LOW';

@Component({
  selector: 'app-industry-risk-page',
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
    .page { padding: 18px; min-height: 100%; background: #f5f7fa; }
    .head { display: flex; justify-content: space-between; align-items: flex-end; gap: 14px; flex-wrap: wrap; margin-bottom: 12px; }
    h2 { margin: 0 0 4px; font-size: 22px; }
    .muted { color: #6b7280; font-size: 12px; }
    .toolbar { display: flex; align-items: flex-end; gap: 8px; flex-wrap: wrap; }
    label { display: block; margin-bottom: 4px; color: #6b7280; font-size: 12px; }
    input, select { height: 32px; padding: 0 8px; border: 1px solid #d9d9d9; border-radius: 6px; background: #fff; }
    .summary { display: grid; grid-template-columns: repeat(4, minmax(140px, 1fr)); gap: 10px; margin: 12px 0; }
    .summary-item { padding: 12px; border: 1px solid #edf0f4; border-radius: 7px; background: #fff; }
    .summary-item strong { display: block; font-size: 24px; font-variant-numeric: tabular-nums; }
    .section { margin-top: 12px; }
    .help { display: inline-flex; align-items: center; justify-content: center; width: 16px; height: 16px; border: 1px solid #91a0b5; border-radius: 50%; color: #526176; font-size: 11px; font-weight: 700; cursor: help; }
    .chart { width: 100%; height: 430px; }
    .industry-name { font-weight: 650; white-space: nowrap; }
    .score { font-weight: 650; font-variant-numeric: tabular-nums; }
    tr.selectable { cursor: pointer; }
    tr.selectable:hover td { background: #f0f7ff; }
    .detail-grid { display: grid; grid-template-columns: repeat(3, minmax(190px, 1fr)); gap: 10px; }
    .evidence { padding: 11px; border: 1px solid #e8edf3; border-radius: 7px; background: #fafcff; }
    .evidence strong { display: block; margin-bottom: 5px; }
    .evidence-value { font-size: 20px; font-variant-numeric: tabular-nums; }
    @media (max-width: 900px) {
      .page { padding: 10px; }
      .summary { grid-template-columns: repeat(2, minmax(130px, 1fr)); }
      .detail-grid { grid-template-columns: 1fr; }
    }
  `],
  template: `
    <div class="page">
      <div class="head">
        <div>
          <h2>A 股行业风险 <span class="help" nz-tooltip [nzTooltipTitle]="pageHelp" tabindex="0">?</span></h2>
          <div class="muted">申万一级行业结构拥挤与估值风险 · 与大盘共同风险分开观察</div>
        </div>
        <div class="toolbar">
          <div><label>查询上界（可选）</label><input type="date" [(ngModel)]="asOfDate" /></div>
          <div><label>行业筛选</label><input [(ngModel)]="keyword" placeholder="名称或代码" /></div>
          <div>
            <label>风险分层</label>
            <select [(ngModel)]="band">
              <option value="ALL">全部</option><option value="HIGH">高信号 ≥60</option><option value="WATCH">关注 40–60</option><option value="LOW">低信号 &lt;40</option>
            </select>
          </div>
          <button nz-button nzType="primary" [nzLoading]="loading" (click)="load()">刷新行业风险</button>
        </div>
      </div>

      @if (errorMessage) {
        <nz-alert nzType="error" nzShowIcon nzMessage="行业风险输入不可用" [nzDescription]="errorMessage"></nz-alert>
      }

      <nz-spin [nzSpinning]="loading">
        @if (assessment?.early_warning; as warning) {
          @if (warning.industry_signals.length) {
            <nz-alert
              nzShowIcon
              [nzType]="highCount(warning.industry_signals) ? 'warning' : 'success'"
              [nzMessage]="warning.business_alert"
              nzDescription="行业高分用于决定先复核哪里，不代表该行业一定下跌，也不是买卖排名。"
            ></nz-alert>

            <div class="summary">
              <div class="summary-item"><strong>{{ warning.industry_universe_size }}</strong><span class="muted">有效行业数</span></div>
              <div class="summary-item"><strong style="color:#cf1322">{{ highCount(warning.industry_signals) }}</strong><span class="muted">高信号行业（≥60）</span></div>
              <div class="summary-item"><strong style="color:#d48806">{{ watchCount(warning.industry_signals) }}</strong><span class="muted">关注行业（40–60）</span></div>
              <div class="summary-item"><strong>{{ warning.industry_as_of_date || '—' }}</strong><span class="muted">行业计算截面</span></div>
            </div>

            <nz-card nzSize="small" nzTitle="拥挤 × 估值风险地图">
              <div class="muted">越靠右表示成交与领涨越拥挤，越靠上表示PE/PB越接近行业自身历史高位；点的大小代表综合风险。</div>
              @if (riskMapOptions) { <div echarts [options]="riskMapOptions" class="chart"></div> }
            </nz-card>

            <nz-card class="section" nzSize="small" nzTitle="行业风险清单">
              <nz-table #industryTable [nzData]="filteredIndustries()" [nzShowPagination]="false" nzSize="small" [nzScroll]="{ x: '1190px' }">
                <thead><tr><th nzLeft>行业</th><th>分层</th><th>综合</th><th>拥挤</th><th>估值</th><th>20日收益</th><th>相对行业中位</th><th>成交占比</th><th>占比历史分位</th><th>成交放大</th><th>PE / 分位</th><th>PB / 分位</th></tr></thead>
                <tbody>
                  @for (item of industryTable.data; track item.category_id) {
                    <tr class="selectable" (click)="selected = item">
                      <td nzLeft><span class="industry-name">{{ item.name }}</span><div class="muted">{{ item.index_code || item.code }}</div></td>
                      <td><nz-tag [nzColor]="scoreColorName(item.risk_score)">{{ scoreLevel(item.risk_score) }}</nz-tag></td>
                      <td class="score">{{ item.risk_score | number:'1.0-1' }}</td>
                      <td>{{ item.crowding_score | number:'1.0-1' }}</td><td>{{ item.valuation_score | number:'1.0-1' }}</td>
                      <td>{{ percent(item.return_20d) }}</td><td>{{ percent(item.relative_return_20d) }}</td><td>{{ percent(item.amount_share_5d) }}</td>
                      <td>{{ percentile(item.amount_share_percentile) }}</td><td>{{ multiple(item.amount_to_252d_median) }}</td>
                      <td>{{ number(item.pe) }} / {{ percentile(item.pe_percentile) }}</td><td>{{ number(item.pb) }} / {{ percentile(item.pb_percentile) }}</td>
                    </tr>
                  }
                </tbody>
              </nz-table>
            </nz-card>

            @if (selected; as item) {
              <nz-card class="section" nzSize="small" [nzTitle]="item.name + ' · 风险证据'">
                <div class="detail-grid">
                  <div class="evidence"><strong>相对强势与持续性</strong><div class="evidence-value">{{ percent(item.relative_return_20d) }}</div><div class="muted">20日相对行业中位；20日领涨持续率 {{ percent(item.leadership_persistence_20d) }}</div></div>
                  <div class="evidence"><strong>成交拥挤</strong><div class="evidence-value">{{ percentile(item.amount_share_percentile) }}</div><div class="muted">5日成交占比历史分位；成交为252日中位 {{ multiple(item.amount_to_252d_median) }}</div></div>
                  <div class="evidence"><strong>估值位置</strong><div class="evidence-value">PE {{ percentile(item.pe_percentile) }}</div><div class="muted">PE {{ number(item.pe) }}；PB {{ number(item.pb) }} / 历史分位 {{ percentile(item.pb_percentile) }}</div></div>
                </div>
              </nz-card>
            }

            <nz-card class="section" nzSize="small" nzTitle="口径与血缘">
              <nz-descriptions [nzColumn]="2" nzSize="small">
                <nz-descriptions-item nzTitle="行业方法">{{ assessment?.lineage?.industry_methodology_version || '-' }}</nz-descriptions-item>
                <nz-descriptions-item nzTitle="行业来源">{{ assessment?.lineage?.industry_source_table || '-' }}</nz-descriptions-item>
                <nz-descriptions-item nzTitle="行业日期">{{ warning.industry_as_of_date || '-' }}</nz-descriptions-item>
                <nz-descriptions-item nzTitle="融资日期">{{ warning.leverage_as_of_date || '-' }}</nz-descriptions-item>
              </nz-descriptions>
            </nz-card>
          } @else {
            <nz-empty nzNotFoundContent="行业、估值或历史长度尚未通过质量门禁"></nz-empty>
          }
        }
      </nz-spin>
    </div>
  `,
})
export class IndustryRiskPageComponent implements OnInit {
  private readonly api = inject(RiskIntelligenceApiService);

  assessment: DomesticMarketRiskAssessment | null = null;
  selected: IndustryRiskSignal | null = null;
  riskMapOptions: EChartsOption | null = null;
  loading = false;
  errorMessage = '';
  asOfDate = '';
  keyword = '';
  band: IndustryBand = 'ALL';
  readonly pageHelp = '本页只回答“结构风险集中在哪些行业、由拥挤还是估值驱动”。大盘共同风险留在大盘页，个股风险不能从行业分数直接推导。';

  ngOnInit(): void { this.load(); }

  load(): void {
    this.loading = true;
    this.errorMessage = '';
    this.api.getLatestDomesticMarketAssessment('POST_CLOSE', this.asOfDate || undefined).subscribe({
      next: (assessment) => {
        this.assessment = assessment;
        const signals = assessment.early_warning?.industry_signals ?? [];
        this.selected = signals[0] ?? null;
        this.buildRiskMap(signals);
        this.loading = false;
      },
      error: (error: HttpErrorResponse) => {
        this.assessment = null;
        this.selected = null;
        this.riskMapOptions = null;
        this.loading = false;
        this.errorMessage = error.error?.detail || error.message || 'Aegis 暂时无法读取行业风险输入。';
      },
    });
  }

  filteredIndustries(): IndustryRiskSignal[] {
    const needle = this.keyword.trim().toLowerCase();
    return [...(this.assessment?.early_warning?.industry_signals ?? [])]
      .filter((item) => !needle || `${item.name} ${item.code} ${item.index_code ?? ''}`.toLowerCase().includes(needle))
      .filter((item) => this.band === 'ALL'
        || (this.band === 'HIGH' && item.risk_score >= 60)
        || (this.band === 'WATCH' && item.risk_score >= 40 && item.risk_score < 60)
        || (this.band === 'LOW' && item.risk_score < 40))
      .sort((left, right) => right.risk_score - left.risk_score);
  }

  highCount(items: IndustryRiskSignal[]): number { return items.filter((item) => item.risk_score >= 60).length; }
  watchCount(items: IndustryRiskSignal[]): number { return items.filter((item) => item.risk_score >= 40 && item.risk_score < 60).length; }
  scoreLevel(score: number): string { return score >= 60 ? '高信号' : score >= 40 ? '关注' : '低信号'; }
  scoreColorName(score: number): string { return score >= 60 ? 'red' : score >= 40 ? 'gold' : 'green'; }
  percent(value: number | null): string { return value == null ? '—' : `${(value * 100).toFixed(1)}%`; }
  percentile(value: number | null): string { return value == null ? '—' : `${value.toFixed(1)}%`; }
  multiple(value: number | null): string { return value == null ? '—' : `${value.toFixed(2)}×`; }
  number(value: number | null): string { return value == null ? '—' : value.toFixed(2); }

  private buildRiskMap(items: IndustryRiskSignal[]): void {
    this.riskMapOptions = items.length ? {
      animation: false,
      tooltip: {
        trigger: 'item',
        formatter: (params: unknown) => {
          const value = (params as { data?: Array<number | string> }).data ?? [];
          return `${value[3] ?? ''}<br/>拥挤 ${value[0] ?? '—'}<br/>估值 ${value[1] ?? '—'}<br/>综合 ${value[2] ?? '—'}`;
        },
      },
      grid: { left: 54, right: 34, top: 28, bottom: 52 },
      xAxis: { type: 'value', name: '拥挤风险', min: 0, max: 100 },
      yAxis: { type: 'value', name: '估值风险', min: 0, max: 100 },
      visualMap: {
        min: 0,
        max: 100,
        dimension: 2,
        orient: 'horizontal',
        left: 'center',
        bottom: 0,
        text: ['综合风险高', '低'],
        inRange: { color: ['#52c41a', '#faad14', '#cf1322'] },
      },
      series: [{
        type: 'scatter',
        data: items.map((item) => [
          item.crowding_score,
          item.valuation_score,
          item.risk_score,
          item.name,
        ]),
        symbolSize: (value: unknown) => {
          const point = value as Array<number | string>;
          return 8 + Number(point[2]) * 0.22;
        },
        label: {
          show: true,
          position: 'top',
          formatter: (params: unknown) => String((params as { data?: Array<number | string> }).data?.[3] ?? ''),
          fontSize: 10,
        },
      }],
    } : null;
  }
}
