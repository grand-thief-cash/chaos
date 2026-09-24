import { CommonModule } from '@angular/common';
import { Component, inject, OnInit } from '@angular/core';
import { ActivatedRoute, Router } from '@angular/router';
import type { EChartsOption } from 'echarts';
import { NgxEchartsModule } from 'ngx-echarts';
import { NzAlertModule } from 'ng-zorro-antd/alert';
import { NzButtonModule } from 'ng-zorro-antd/button';
import { NzCardModule } from 'ng-zorro-antd/card';
import { NzProgressModule } from 'ng-zorro-antd/progress';
import { NzSpinModule } from 'ng-zorro-antd/spin';
import { NzTableModule } from 'ng-zorro-antd/table';
import { NzTagModule } from 'ng-zorro-antd/tag';
import {
  CompanyQualityDetail,
  CompanyQualityMetric,
  CompanyQualityYoyValue,
} from '../models/bi.models';
import { ArtemisBiService } from '../services/artemis-bi.service';

@Component({
  selector: 'app-company-quality-detail-page',
  standalone: true,
  imports: [
    CommonModule, NgxEchartsModule, NzAlertModule, NzButtonModule, NzCardModule,
    NzProgressModule, NzSpinModule, NzTableModule, NzTagModule,
  ],
  template: `
    <div class="detail-page">
      <div class="page-actions">
        <button nz-button (click)="back()">← 返回质量榜单</button>
        <button nz-button (click)="load(true)" [disabled]="loading">刷新原始数据</button>
      </div>

      @if (loading) {
        <div class="loading"><nz-spin nzTip="读取年度基线和最新季报/半年报..." /></div>
      } @else if (error) {
        <nz-alert nzType="error" nzShowIcon [nzMessage]="error" />
      } @else if (detail) {
        <section class="hero">
          <div>
            <div class="eyebrow">COMPANY QUALITY · RAW DATA PILOT</div>
            <h1>{{ detail.name }} <code>{{ detail.symbol }}</code></h1>
            <div class="hero-meta">
              <nz-tag nzColor="blue">{{ detail.exchange }}</nz-tag>
              <nz-tag nzColor="purple">{{ detail.industry?.name || '行业未映射' }}</nz-tag>
              <span>年度基线 {{ detail.as_of_period }}</span>
              <span>数据源：生产 PhoenixA（只读）</span>
            </div>
          </div>
          <div class="hero-score">
            <span>4 指标试算分</span>
            <strong>{{ detail.pilot_score ?? '-' }}</strong>
            <small>行业百分位 {{ detail.industry_percentile == null ? '-' : (detail.industry_percentile | number:'1.1-1') + '%' }}</small>
          </div>
        </section>

        <nz-alert
          nzType="warning"
          nzShowIcon
          nzMessage="这不是最终 Company Score"
          nzDescription="财务健康等其余指标和 Elite 门禁尚未进入总分；本页用于验证原始财报口径、行业相对分和趋势灵敏度。">
        </nz-alert>

        @if (detail.current_pulse; as pulse) {
          <nz-card [nzBordered]="false">
            <div class="section-title">
              <div><span>当前经营脉搏</span><small>{{ pulse.latest_period }} · {{ pulse.report_type_label }} · TTM/YTD</small></div>
              <nz-tag [nzColor]="pulseColor(pulse.status)">{{ pulseLabel(pulse.status) }}</nz-tag>
            </div>
            <div class="pulse-grid">
              <div class="pulse-card"><span>TTM 营业收入</span><strong>{{ amount(pulse.ttm.revenue) }}</strong><small>YTD 同比 {{ growth(pulse.ytd_yoy.revenue) }}</small></div>
              <div class="pulse-card"><span>TTM 扣非净利润</span><strong>{{ amount(pulse.ttm.adjusted_net_profit) }}</strong><small>YTD 同比 {{ growth(pulse.ytd_yoy.adjusted_net_profit) }}</small></div>
              <div class="pulse-card"><span>TTM 经营现金流</span><strong>{{ amount(pulse.ttm.operating_cashflow) }}</strong><small>YTD 同比 {{ growth(pulse.ytd_yoy.operating_cashflow) }}</small></div>
              <div class="pulse-card"><span>TTM ROIC</span><strong>{{ ratio(pulse.ttm.roic) }}</strong><small>5年中位 {{ ratio(metric('roic_5y_median')?.raw_value) }}</small></div>
              <div class="pulse-card"><span>TTM 扣非 ROE</span><strong>{{ ratio(pulse.ttm.adjusted_roe) }}</strong><small>5年中位 {{ ratio(metric('adjusted_roe_5y_median')?.raw_value) }}</small></div>
            </div>
            <div class="method-note">{{ pulse.method }}</div>
          </nz-card>
        }

        <section class="two-column">
          <nz-card nzTitle="模块拆解" [nzBordered]="false">
            <div class="module-list">
              @for (module of detail.modules; track module.code) {
                <div class="module-row">
                  <div><strong>{{ module.label }}</strong><small>最终权重 {{ module.final_weight }} 分 · Pilot 已覆盖 {{ module.pilot_metric_weight }} 分</small></div>
                  @if (module.score != null) {
                    <div class="module-score"><nz-progress nzType="circle" [nzPercent]="module.score" [nzWidth]="62" /><span>Pilot</span></div>
                  } @else {
                    <nz-tag>待扩展</nz-tag>
                  }
                </div>
              }
            </div>
          </nz-card>

          <nz-card nzTitle="当前状态" [nzBordered]="false">
            <dl class="status-list">
              <div><dt>试算分档</dt><dd><nz-tag [nzColor]="bandColor(detail.pilot_score)">{{ detail.pilot_band }}</nz-tag></dd></div>
              <div><dt>指标覆盖</dt><dd>{{ detail.coverage | percent:'1.0-0' }}</dd></div>
              <div><dt>置信度</dt><dd>{{ confidenceLabel(detail.confidence) }}</dd></div>
              <div><dt>正式分</dt><dd>未发布</dd></div>
              <div><dt>行业同行</dt><dd>{{ detail.industry?.name || '回退全市场' }}</dd></div>
              <div><dt>是否进入 Pilot 榜单</dt><dd>{{ detail.eligible_for_pilot_watchlist ? '是' : '否' }}</dd></div>
            </dl>
          </nz-card>
        </section>

        <section class="two-column charts">
          <nz-card nzTitle="年度规模与现金趋势（亿元）" [nzBordered]="false">
            <div echarts [options]="annualAmountOptions" class="chart"></div>
          </nz-card>
          <nz-card nzTitle="年度盈利能力趋势" [nzBordered]="false">
            <div echarts [options]="annualRateOptions" class="chart"></div>
          </nz-card>
        </section>

        <nz-card nzTitle="季报 / 半年报灵敏趋势（累计同比）" [nzBordered]="false">
          <div echarts [options]="quarterlyOptions" class="chart wide"></div>
          <div class="method-note">季报、半年报、三季报均为年初至今累计值；图中按相同报告期同比，不把累计值当独立季度流量。</div>
        </nz-card>

        <nz-card nzTitle="指标证据与贡献" [nzBordered]="false">
          <nz-table #metricTable [nzData]="metricRows" nzSize="small" [nzFrontPagination]="false">
            <thead><tr><th>指标</th><th>原始值</th><th nzAlign="right">绝对分</th><th nzAlign="right">同行分</th><th nzAlign="right">合成分</th><th nzAlign="right">试算权重</th><th>Peer</th></tr></thead>
            <tbody>
              @for (item of metricTable.data; track item.code) {
                <tr>
                  <td><strong>{{ item.label }}</strong><div class="metric-code">{{ item.code }}</div></td>
                  <td>{{ metricValue(item) }}</td>
                  <td nzAlign="right">{{ item.absolute_score == null ? '-' : (item.absolute_score | number:'1.1-1') }}</td>
                  <td nzAlign="right">{{ item.relative_score == null ? '-' : (item.relative_score | number:'1.1-1') }}</td>
                  <td nzAlign="right"><strong>{{ item.metric_score == null ? '-' : (item.metric_score | number:'1.1-1') }}</strong></td>
                  <td nzAlign="right">{{ item.weight }}</td>
                  <td>{{ item.peer ? (item.peer.scope === 'swhy_l2' ? '申万二级' : '全市场回退') + ' · n=' + item.peer.sample_size : '-' }}</td>
                </tr>
              }
            </tbody>
          </nz-table>
        </nz-card>

        <nz-card nzTitle="模型边界与数据警告" [nzBordered]="false">
          <div class="notes">
            @for (warning of detail.warnings; track warning) { <nz-tag nzColor="orange">{{ warningLabel(warning) }}</nz-tag> }
            @for (boundary of detail.boundaries; track boundary) { <p>· {{ boundary }}</p> }
          </div>
        </nz-card>
      }
    </div>
  `,
  styles: [`
    .detail-page { display: flex; flex-direction: column; gap: 16px; }
    .page-actions { display: flex; justify-content: space-between; }
    .loading { min-height: 420px; display: grid; place-items: center; }
    .hero { display: flex; justify-content: space-between; align-items: center; background: radial-gradient(circle at 80% 10%, #e9f2ff, transparent 36%), linear-gradient(145deg, #fff, #f7f9fc); border: 1px solid #e9edf3; border-radius: 12px; padding: 24px 28px; }
    .eyebrow { color: #1677ff; font-size: 11px; font-weight: 700; letter-spacing: .12em; }
    h1 { margin: 7px 0 9px; font-size: 28px; color: #17233d; }
    h1 code { color: #6f7b8d; font-size: 16px; font-weight: 500; }
    .hero-meta { display: flex; gap: 8px; align-items: center; color: #7b8595; font-size: 12px; flex-wrap: wrap; }
    .hero-score { min-width: 150px; display: grid; text-align: right; }
    .hero-score span, .hero-score small { color: #7b8595; }
    .hero-score strong { color: #cf1322; font-size: 48px; line-height: 1.05; }
    .section-title { display: flex; align-items: center; justify-content: space-between; margin-bottom: 16px; }
    .section-title > div { display: grid; gap: 3px; }
    .section-title span { font-size: 17px; font-weight: 600; }
    .section-title small { color: #8c8c8c; }
    .pulse-grid { display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; }
    .pulse-card { display: grid; gap: 5px; padding: 14px; background: #f8fafc; border-radius: 8px; border: 1px solid #edf0f4; }
    .pulse-card span, .pulse-card small { color: #748094; font-size: 12px; }
    .pulse-card strong { color: #17233d; font-size: 20px; }
    .method-note { margin-top: 12px; color: #8c8c8c; font-size: 12px; }
    .two-column { display: grid; grid-template-columns: 1.3fr 1fr; gap: 16px; }
    .module-list { display: grid; gap: 12px; }
    .module-row { min-height: 76px; display: flex; align-items: center; justify-content: space-between; padding: 10px 14px; border: 1px solid #edf0f4; border-radius: 8px; }
    .module-row > div:first-child { display: grid; gap: 4px; }
    .module-row small { color: #8c8c8c; }
    .module-score { display: flex; align-items: center; gap: 7px; color: #8c8c8c; font-size: 11px; }
    .status-list { margin: 0; display: grid; }
    .status-list div { display: flex; justify-content: space-between; padding: 10px 0; border-bottom: 1px solid #f0f0f0; }
    .status-list dt { color: #7b8595; } .status-list dd { margin: 0; font-weight: 600; }
    .chart { height: 330px; width: 100%; } .chart.wide { height: 360px; }
    .metric-code { color: #98a2b3; font-family: monospace; font-size: 11px; }
    .notes { display: flex; flex-wrap: wrap; gap: 7px; color: #687386; }
    .notes p { width: 100%; margin: 0; }
    @media (max-width: 1200px) { .pulse-grid { grid-template-columns: repeat(2, 1fr); } .two-column { grid-template-columns: 1fr; } }
  `],
})
export class CompanyQualityDetailPageComponent implements OnInit {
  private readonly api = inject(ArtemisBiService);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);

  securityId = 0;
  loading = false;
  error = '';
  detail: CompanyQualityDetail | null = null;
  metricRows: CompanyQualityMetric[] = [];
  annualAmountOptions: EChartsOption = {};
  annualRateOptions: EChartsOption = {};
  quarterlyOptions: EChartsOption = {};

  ngOnInit(): void {
    this.securityId = Number(this.route.snapshot.paramMap.get('security_id'));
    this.load(false);
  }

  back(): void { this.router.navigate(['/bi/company-quality']); }

  load(refresh: boolean): void {
    if (!this.securityId) { this.error = '无效 security_id'; return; }
    this.loading = true;
    this.error = '';
    this.api.getCompanyQualityDetail(this.securityId, 'production', 'amazing_data', refresh).subscribe({
      next: (detail) => {
        this.detail = detail;
        this.metricRows = Object.values(detail.metrics);
        this.buildCharts(detail);
        this.loading = false;
      },
      error: (error) => {
        this.loading = false;
        this.error = error?.error?.detail || '公司质量详情加载失败';
      },
    });
  }

  metric(code: string): CompanyQualityMetric | null { return this.detail?.metrics?.[code] || null; }
  ratio(value: number | null | undefined): string { return value == null ? '-' : `${(value * 100).toFixed(1)}%`; }
  amount(value: number | null | undefined): string { return value == null ? '-' : `${(value / 1e8).toFixed(2)} 亿`; }
  growth(value: CompanyQualityYoyValue | null): string { return value?.growth == null ? '-' : `${value.growth >= 0 ? '+' : ''}${(value.growth * 100).toFixed(1)}%`; }
  pulseColor(value: string): string { return value === 'improving' ? 'green' : value === 'weakening' ? 'red' : 'blue'; }
  pulseLabel(value: string): string { return value === 'improving' ? '改善' : value === 'weakening' ? '走弱' : '稳定'; }
  confidenceLabel(value: string): string { return { high: '高', medium: '中', low: '低', excluded: '未评分' }[value] || value; }
  bandColor(score: number | null): string { return score == null ? 'default' : score >= 95 ? 'red' : score >= 90 ? 'orange' : score >= 80 ? 'green' : score >= 70 ? 'blue' : 'default'; }

  metricValue(item: CompanyQualityMetric): string {
    if (item.raw_value == null) return item.reason_code || '-';
    return item.unit === 'ratio' ? this.ratio(item.raw_value) : `${item.raw_value.toFixed(2)}x`;
  }

  warningLabel(value: string): string {
    return {
      sparse_debt_fields_zero_assumption: '稀疏债务字段暂按 0 试算',
      current_industry_snapshot_only: '仅当前行业快照',
    }[value] || value;
  }

  private buildCharts(detail: CompanyQualityDetail): void {
    const periods = detail.trend.map((point) => point.period);
    const base: Partial<EChartsOption> = {
      tooltip: { trigger: 'axis' }, legend: { top: 0 },
      grid: { left: 58, right: 24, top: 42, bottom: 48 },
      xAxis: { type: 'category', data: periods, axisLabel: { rotate: 25 } },
      dataZoom: [{ type: 'inside' }, { type: 'slider', bottom: 4, height: 18 }],
    };
    this.annualAmountOptions = {
      ...base,
      yAxis: { type: 'value', name: '亿元', scale: true },
      series: [
        { name: '营业收入', type: 'bar', data: detail.trend.map((point) => point.revenue == null ? null : point.revenue / 1e8) },
        { name: '扣非净利润', type: 'line', smooth: true, data: detail.trend.map((point) => point.adjusted_net_profit == null ? null : point.adjusted_net_profit / 1e8) },
        { name: '经营现金流', type: 'line', smooth: true, data: detail.trend.map((point) => point.operating_cashflow == null ? null : point.operating_cashflow / 1e8) },
      ],
    };
    this.annualRateOptions = {
      ...base,
      yAxis: { type: 'value', name: '%', scale: true },
      series: [
        { name: 'ROIC', type: 'line', smooth: true, data: detail.trend.map((point) => point.roic == null ? null : point.roic * 100) },
        { name: '扣非 ROE', type: 'line', smooth: true, data: detail.trend.map((point) => point.adjusted_roe == null ? null : point.adjusted_roe * 100) },
      ],
    };
    const quarterPeriods = detail.quarterly_trend.map((point) => point.period);
    this.quarterlyOptions = {
      tooltip: { trigger: 'axis' }, legend: { top: 0 },
      grid: { left: 58, right: 24, top: 42, bottom: 56 },
      xAxis: { type: 'category', data: quarterPeriods, axisLabel: { rotate: 30 } },
      yAxis: { type: 'value', name: '同比 %', scale: true },
      dataZoom: [{ type: 'inside' }, { type: 'slider', bottom: 5, height: 20 }],
      series: [
        { name: '营业收入累计同比', type: 'line', smooth: true, data: detail.quarterly_trend.map((point) => point.revenue_yoy == null ? null : point.revenue_yoy * 100) },
        { name: '扣非净利润累计同比', type: 'line', smooth: true, data: detail.quarterly_trend.map((point) => point.adjusted_net_profit_yoy == null ? null : point.adjusted_net_profit_yoy * 100) },
      ],
    };
  }
}
