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
  CompanyQualityAIReviewResponse,
  CompanyQualityMetric,
  CompanyQualityYoyValue,
  CompanyQualityOperatingTrendPoint,
} from '../models/bi.models';
import { ArtemisBiService } from '../services/artemis-bi.service';

type TrendMode = 'annual' | 'half_yearly' | 'quarterly' | 'ttm';
type HistoryWindow = '5' | '10' | 'all';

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
        <div class="action-group">
          <button nz-button (click)="copyEvidence()" [disabled]="!detail">{{ copyStatus || '复制详细拆解 JSON' }}</button>
          <button nz-button nzType="primary" (click)="runAIReview()" [nzLoading]="aiLoading" [disabled]="!detail">匿名 AI Review</button>
          <button nz-button (click)="load(true)" [disabled]="loading">手动重建 72h 快照</button>
        </div>
      </div>

      @if (loading) {
        <div class="loading"><nz-spin nzTip="读取年度基线和最新季报/半年报..." /></div>
      } @else if (error) {
        <nz-alert nzType="error" nzShowIcon [nzMessage]="error" />
      } @else if (detail) {
        <h2 class="phase-title"><span>一</span> 当前状态 <small>最新季报/半年报/年报反映现在经营得怎么样</small></h2>
        <section class="hero">
          <div>
            <div class="eyebrow">COMPANY QUALITY · OPERATIONS V2</div>
            <h1>{{ detail.name }} <code>{{ detail.symbol }}</code></h1>
            <div class="hero-meta">
              <nz-tag nzColor="blue">{{ detail.exchange }}</nz-tag>
              <nz-tag nzColor="purple">{{ detail.industry?.name || '行业未映射' }}</nz-tag>
              <span>年度基线 {{ detail.as_of_period }}</span>
              <span>数据源：生产 PhoenixA（只读）</span>
            </div>
          </div>
          <div class="hero-score">
            <span>{{ detail.company_score != null ? '公司质量分' : '暂无法可靠评分' }}</span>
            <strong>{{ detail.company_score ?? '-' }}</strong>
            <small>{{ detail.valid_metric_count ?? '-' }} / {{ detail.metric_count ?? 12 }} 项基础指标 · 数据覆盖 {{ detail.coverage | percent:'1.0-0' }}</small>
            <small>{{ detail.industry_rank_scope === 'market' ? '市场样本百分位（同行不足/未映射）' : '行业样本百分位' }} {{ detail.industry_percentile == null ? '-' : (detail.industry_percentile | number:'1.1-1') + '%' }}</small>
            @if (detail.industry_rank_coverage; as coverage) { <small>行业参与排名 {{ coverage.ranked }} / {{ coverage.universe }} 家</small> }
          </div>
        </section>

        <nz-alert
          [nzType]="detail.company_score != null ? 'info' : 'warning'"
          nzShowIcon
          [nzMessage]="detail.company_score != null ? '公司质量分 · 不等于完整治理评级' : '暂无法可靠评分：数据不足或不适用'"
          [nzDescription]="detail.company_score != null ? '12项基础经营指标，固定30/25/25/20权重；精细指标仅供拆解，不进入总分，不按缺项重分配权重。不含估值、股价或投资建议。' : reasonList(detail.score_unpublished_reasons || detail.exclusion_reasons)">
        </nz-alert>
        <p class="method-note">统一评分窗口 {{ detail.scoring_window?.start_period }} — {{ detail.scoring_window?.end_period }}；五个年度点、四年增长，平均权益/资产只使用窗口内后四年。历史趋势独立展示。</p>
        @if (detail.risk_flags?.length) {
          <nz-alert nzType="warning" nzShowIcon nzMessage="经营风险（不是缺数）" [nzDescription]="reasonList(detail.risk_flags || [])"></nz-alert>
        }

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
              <div class="pulse-card"><span>TTM 扣非 ROE</span><strong>{{ ratio(pulse.ttm.adjusted_roe) }}</strong><small>窗口内4个年度中位 {{ ratio(metric('adjusted_roe_recent')?.raw_value) }}</small></div>
            </div>
            <div class="method-note">{{ pulse.method }}</div>
          </nz-card>
        }

        <nz-card nzTitle="经营状态学习" [nzBordered]="false">
          <div class="analysis-head">
            <nz-tag [nzColor]="analysisColor(detail.operating_analysis.assessment)">{{ analysisLabel(detail.operating_analysis.assessment) }}</nz-tag>
            <span>收入趋势：{{ directionLabel(detail.operating_analysis.growth_direction) }}</span>
            <span>只基于结构化财务数据，不猜测品类、渠道或管理动作</span>
          </div>
          <div class="signal-grid">
            @for (signal of detail.operating_analysis.signals; track signal.code) {
              <div class="signal" [class.negative]="signal.tone === 'negative'" [class.positive]="signal.tone === 'positive'">
                <strong>{{ signal.label }}</strong>
                <small>{{ signalEvidence(signal.evidence) }}</small>
              </div>
            }
          </div>
        </nz-card>

        <h2 class="phase-title"><span>二</span> 评分拆解 <small>为什么得到这个分，缺失项和同行比较是什么</small></h2>

        <section class="two-column">
          <nz-card nzTitle="模块拆解" [nzBordered]="false">
            <div class="module-list">
              @for (module of detail.modules; track module.code) {
                <div class="module-row">
                  <div><strong>{{ module.label }}</strong><small>模型权重 {{ module.final_weight }} 分 · 有效权重 {{ module.pilot_metric_weight }} 分</small></div>
                  @if (module.score != null) {
                    <div class="module-score"><nz-progress nzType="circle" [nzPercent]="module.score" [nzWidth]="62" /><span>模块分</span></div>
                  } @else {
                    <nz-tag>待扩展</nz-tag>
                  }
                </div>
              }
            </div>
          </nz-card>

          <nz-card nzTitle="评分与数据状态" [nzBordered]="false">
            @if (detail.report_revision_warnings?.length) {
              <p class="method-note">部分调整报表缺少原表已有的评分字段，保留普通合并报表整行，未跨版本补值；置信度最高为中。以下为原始数据版本限制：</p>
              @for (audit of detail.report_revision_warnings || []; track $index) {
                <div class="metric-code">{{ audit.period }} · {{ audit.statement_type }} · 调整表公告 {{ audit.adjusted_available_at }} 缺 {{ audit.missing_fields.join(', ') }}；使用普通合并表公告 {{ audit.retained_available_at }}</div>
              }
            }
            <dl class="status-list">
              <div><dt>指标覆盖</dt><dd>{{ detail.coverage | percent:'1.0-0' }}</dd></div>
              <div><dt>置信度</dt><dd>{{ confidenceLabel(detail.confidence) }}</dd></div>
              <div><dt>评分状态</dt><dd>{{ detail.company_score != null ? '可可靠评分' : '暂无法可靠评分' }}</dd></div>
              <div><dt>行业同行</dt><dd>{{ detail.industry?.name || '回退全市场' }}</dd></div>
            </dl>
          </nz-card>
        </section>

        <nz-card nzTitle="12项基础评分：证据与固定贡献" [nzBordered]="false">
          <nz-table #metricTable [nzData]="metricRows" nzSize="small" [nzFrontPagination]="false">
            <thead><tr><th>模块</th><th>指标 / 原始字段</th><th>原始值 / 缺失原因</th><th nzAlign="right">绝对分</th><th nzAlign="right">同行分</th><th nzAlign="right">合成分</th><th nzAlign="right">权重 / 贡献</th><th>Peer</th></tr></thead>
            <tbody>
              @for (item of metricTable.data; track item.code) {
                <tr>
                  <td>{{ moduleLabel(item.module) }}</td>
                  <td><strong>{{ item.label }}</strong><div class="metric-code">{{ item.code }}</div><div class="metric-code">{{ item.source_fields?.join(', ') }}</div></td>
                  <td>{{ metricValue(item) }}
                    @for (gap of item.data_gaps || []; track $index) {
                      <div class="metric-code">影响 {{ gap.affected_period }} · {{ gap.source_period }} {{ gapRole(gap.role) }} · {{ gap.field }}：{{ reasonLabel(gap.reason_code) }}</div>
                    }
                  </td>
                  <td nzAlign="right">{{ item.absolute_score == null ? '-' : (item.absolute_score | number:'1.1-1') }}</td>
                  <td nzAlign="right">{{ item.relative_score == null ? '-' : (item.relative_score | number:'1.1-1') }}</td>
                  <td nzAlign="right"><strong>{{ item.metric_score == null ? '-' : (item.metric_score | number:'1.1-1') }}</strong></td>
                  <td nzAlign="right">{{ item.weight }} / {{ item.contribution == null ? '-' : (item.contribution | number:'1.2-2') }}</td>
                  <td>{{ item.peer ? (item.peer.scope === 'swhy_l2' ? '申万二级' : '全市场回退') + ' · n=' + item.peer.sample_size : '-' }}
                    @if (item.comparison; as comparison) {
                      <div class="metric-code">比较基准：{{ comparison.basis === 'absolute_score' ? '绝对分（0–100分）' : '原始指标' }}</div>
                    }
                  </td>
                </tr>
              }
            </tbody>
          </nz-table>
          <p class="method-note">合成分 = √(绝对分 × 同行分)；单项贡献 = 固定权重 × 合成分 / 100。模块分按模块内权重汇总，总分直接累加各项加权结果并保留两位小数；显示值四舍五入可能有微小差异。流动比率先映射为绝对分再比较同行，比较值与缩尾边界的单位为分，不是倍数。</p>
          <p class="method-note">总分衡量统一五年度窗口内的经营质量；最新季报、半年报和TTM反映近期变化，不混入总分。补充指标仅提供证据，缺失不扣分；现金流较好也不等同于利润真实性或无审计风险的证明。</p>
        </nz-card>

        <nz-card nzTitle="补充精细指标：仅供拆解，不参与总分" [nzBordered]="false">
          <p class="method-note">以下字段完整时显示原始指标，缺失时说明原因；不生成另一套参考分，也不改变基础评分权重。部分补充指标保留六年度点/五年计算要求，与基础评分窗口不同。</p>
          <nz-table #supplementalTable [nzData]="supplementalRows" nzSize="small" [nzFrontPagination]="false">
            <thead><tr><th>指标 / 原始字段</th><th>原始值 / 原因与证据</th></tr></thead>
            <tbody>@for (item of supplementalTable.data; track item.code) {
              <tr><td><strong>{{ item.label }}</strong><div class="metric-code">{{ item.source_fields?.join(', ') }}</div></td>
                <td>{{ metricValue(item) }}
                  @for (gap of item.data_gaps || []; track $index) {
                    <div class="metric-code">{{ gap.affected_period }} · {{ gap.source_period }} {{ gapRole(gap.role) }} · {{ gap.field }}：{{ reasonLabel(gap.reason_code) }}</div>
                  }
                </td></tr>
            }</tbody>
          </nz-table>
        </nz-card>

        @if (metric('adjusted_eps_cagr_5y')?.evidence; as shareEvidence) {
          <nz-card nzTitle="重建扣非 EPS：股本与送转股对账" [nzBordered]="false">
            <p>按日加权总股本，并按已实施送转股重建可比口径；不是公告基本／稀释 EPS，也不使用价格复权因子。</p>
            @if (shareEvidence.status === 'valid') {
              <p>六个年度股本对账通过 · 已核对 {{ shareEvidence.bonus_events.length }} 次送转股。</p>
              <nz-table #shareTable [nzData]="shareEvidence.annual" nzSize="small" [nzFrontPagination]="false">
                <thead><tr><th>年度</th><th>送转股调整后加权总股本（股）</th><th>重建扣非 EPS（元／股）</th></tr></thead>
                <tbody>@for (row of shareTable.data; track row.period) {
                  <tr><td>{{ row.period }}</td><td>{{ row.weighted_shares_bonus_restated | number:'1.0-0' }}</td><td>{{ row.reconstructed_adjusted_eps | number:'1.4-4' }}</td></tr>
                }</tbody>
              </nz-table>
            } @else { <p>{{ reasonLabel(shareEvidence.reason_code || 'share_history_missing') }}；本指标未计分。</p> }
          </nz-card>
        }

        <h2 class="phase-title"><span>三</span> 发展趋势 <small>同一原始报表，按独立口径观察长期与近期变化</small></h2>
        <div class="action-group">
          @for (view of trendModes; track view.key) {
            <button nz-button [nzType]="trendMode === view.key ? 'primary' : 'default'" (click)="setTrendMode(view.key)">{{ view.label }}</button>
          }
          @for (window of historyWindows; track window.key) {
            <button nz-button [nzType]="historyWindow === window.key ? 'primary' : 'default'" (click)="setHistoryWindow(window.key)">{{ window.label }}</button>
          }
        </div>
        <div class="method-note">{{ trendMethod }} · {{ displayedTrend.length }} 个点 · 原始历史 {{ detail.trend_views?.metadata?.history_start || detail.annual_periods[0] }} 至 {{ detail.trend_views?.metadata?.history_end || detail.as_of_period }}。展示范围不改变统一的五年度点评分窗口。</div>
        @if (detail.trend_views; as views) {
          <div class="action-group">
            @for (horizon of views.growth_horizons; track horizon.years) {
              <nz-tag>{{ horizon.years }}年 CAGR：收入 {{ ratio(horizon.revenue_cagr) }} · 扣非利润 {{ ratio(horizon.adjusted_profit_cagr) }}</nz-tag>
            }
          </div>
        }

        <section class="two-column charts">
          <nz-card [nzTitle]="trendLabel + '规模与现金趋势（亿元）'" [nzBordered]="false">
            <div echarts [options]="annualAmountOptions" class="chart"></div>
          </nz-card>
          <nz-card [nzTitle]="trendLabel + '盈利能力趋势'" [nzBordered]="false">
            <div echarts [options]="annualRateOptions" class="chart"></div>
          </nz-card>
        </section>

        <nz-card [nzTitle]="trendLabel + '同比变化率（%）'" [nzBordered]="false">
          <div echarts [options]="quarterlyOptions" class="chart wide"></div>
          <div class="method-note">同比比较同一季度/半年/年度或TTM。负基数使用绝对值分母，应结合金额判断扭亏，不解释为正常增长；空值不补零，曲线不跨缺口连接。</div>
        </nz-card>
        <nz-card nzTitle="趋势原始金额与计算依据" [nzBordered]="false">
          <nz-table #trendTable [nzData]="displayedTrend" nzSize="small" [nzPageSize]="12">
            <thead><tr><th>期间</th><th>收入（亿元）</th><th>扣非利润（亿元）</th><th>经营现金流（亿元）</th><th>来源报告期 / 最晚公告日</th></tr></thead>
            <tbody>@for (point of trendTable.data; track point.period) {
              <tr><td>{{ point.label || point.period }}</td><td>{{ amount(point.revenue) }}</td><td>{{ amount(point.adjusted_net_profit) }}</td><td>{{ amount(point.operating_cashflow) }}</td><td>{{ point.source_periods?.join(' / ') || point.period }}<div class="metric-code">{{ point.source_max_available_at || '公告日未提供' }}</div></td></tr>
            }</tbody>
          </nz-table>
        </nz-card>

        @if (aiError) { <nz-alert nzType="error" nzShowIcon [nzMessage]="aiError" /> }
        @if (aiReview) {
          <nz-card nzTitle="匿名 AI Review（不含公司名称、代码与估值）" [nzBordered]="false">
            <div class="ai-meta">{{ aiReview.provider }} · {{ aiReview.routed_model }} · 截至 {{ aiReview.latest_period || aiReview.as_of_period }}</div>
            <div class="review-grid">
              @for (item of aiReview.review | keyvalue; track item.key) {
                <div class="review-item"><strong>{{ reviewLabel(item.key) }}</strong><pre>{{ reviewValue(item.value) }}</pre></div>
              }
            </div>
          </nz-card>
        }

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
    .action-group { display: flex; gap: 8px; flex-wrap: wrap; }
    .phase-title { margin: 10px 0 -4px; display: flex; align-items: baseline; gap: 9px; color: #17233d; font-size: 22px; }
    .phase-title span { display: inline-grid; place-items: center; width: 28px; height: 28px; border-radius: 50%; background: #1677ff; color: #fff; font-size: 14px; }
    .phase-title small { color: #8c8c8c; font-size: 12px; font-weight: 400; }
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
    .analysis-head { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; color: #687386; margin-bottom: 14px; }
    .signal-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
    .signal { display: grid; gap: 6px; border-left: 4px solid #b7c1ce; padding: 12px; background: #f8fafc; border-radius: 6px; }
    .signal.positive { border-left-color: #52c41a; } .signal.negative { border-left-color: #ff4d4f; }
    .signal small { color: #7b8595; word-break: break-word; }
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
    .ai-meta { color: #8c8c8c; margin-bottom: 12px; }
    .review-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; }
    .review-item { border: 1px solid #edf0f4; border-radius: 8px; padding: 12px; }
    .review-item pre { white-space: pre-wrap; margin: 8px 0 0; color: #586174; font: inherit; }
    @media (max-width: 1200px) { .pulse-grid { grid-template-columns: repeat(2, 1fr); } .two-column, .signal-grid, .review-grid { grid-template-columns: 1fr; } }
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
  supplementalRows: CompanyQualityMetric[] = [];
  annualAmountOptions: EChartsOption = {};
  annualRateOptions: EChartsOption = {};
  quarterlyOptions: EChartsOption = {};
  trendMode: TrendMode = 'quarterly';
  historyWindow: HistoryWindow = '10';
  displayedTrend: CompanyQualityOperatingTrendPoint[] = [];
  readonly trendModes: { key: TrendMode; label: string }[] = [
    { key: 'annual', label: '年度' }, { key: 'half_yearly', label: '半年 H1 / H2' },
    { key: 'quarterly', label: '单季度' }, { key: 'ttm', label: '滚动12个月 TTM' },
  ];
  readonly historyWindows: { key: HistoryWindow; label: string }[] = [
    { key: '5', label: '近5年' }, { key: '10', label: '近10年' }, { key: 'all', label: '全部历史' },
  ];
  get trendLabel(): string { return this.trendModes.find((v) => v.key === this.trendMode)?.label || ''; }
  get trendMethod(): string {
    return { annual: '已披露完整年度，不以未完成年度冒充全年',
      half_yearly: 'H1直接读取半年报；H2=全年−上半年',
      quarterly: 'Q1直接读取；Q2=H1−Q1；Q3=前三季度−H1；Q4=全年−前三季度',
      ttm: '本期累计 + 上年全年 − 上年同期累计；年末TTM=全年' }[this.trendMode];
  }
  setTrendMode(mode: TrendMode): void { this.trendMode = mode; if (this.detail) this.buildCharts(this.detail); }
  setHistoryWindow(window: HistoryWindow): void { this.historyWindow = window; if (this.detail) this.buildCharts(this.detail); }
  copyStatus = '';
  aiLoading = false;
  aiError = '';
  aiReview: CompanyQualityAIReviewResponse | null = null;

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
        this.supplementalRows = Object.values(detail.supplemental_metrics || {});
        this.buildCharts(detail);
        this.loading = false;
      },
      error: (error) => {
        this.loading = false;
        this.error = error?.error?.detail || '公司质量详情加载失败';
      },
    });
  }

  metric(code: string): CompanyQualityMetric | null { return this.detail?.metrics?.[code] || this.detail?.supplemental_metrics?.[code] || null; }
  ratio(value: number | null | undefined): string { return value == null ? '-' : `${(value * 100).toFixed(1)}%`; }
  amount(value: number | null | undefined): string { return value == null ? '-' : `${(value / 1e8).toFixed(2)} 亿`; }
  growth(value: CompanyQualityYoyValue | null): string { return value?.growth == null ? '-' : `${value.growth >= 0 ? '+' : ''}${(value.growth * 100).toFixed(1)}%`; }
  pulseColor(value: string): string { return value === 'improving' ? 'green' : value === 'weakening' ? 'red' : 'blue'; }
  pulseLabel(value: string): string { return value === 'improving' ? '改善' : value === 'weakening' ? '走弱' : '稳定'; }
  confidenceLabel(value: string): string { return { high: '高', medium: '中', low: '低', excluded: '未评分' }[value] || value; }
  bandColor(score: number | null): string { return score == null ? 'default' : score >= 95 ? 'red' : score >= 90 ? 'orange' : score >= 80 ? 'green' : score >= 70 ? 'blue' : 'default'; }
  analysisColor(value: string): string { return value === 'improving' ? 'green' : value === 'weakening' ? 'red' : 'blue'; }
  analysisLabel(value: string): string { return value === 'improving' ? '经营改善' : value === 'weakening' ? '经营走弱' : '信号分化'; }
  directionLabel(value: string): string { return { accelerating: '加快', decelerating: '放缓', stable: '稳定', insufficient_data: '数据不足' }[value] || value; }
  moduleLabel(value: string): string { return { profitability: '盈利能力', earnings_quality: '盈利质量', growth: '成长能力', financial_health: '财务健康' }[value] || value; }

  signalEvidence(value: Record<string, unknown>): string {
    return Object.entries(value).map(([key, item]) => `${key}: ${this.displayEvidenceValue(item)}`).join(' · ');
  }

  async copyEvidence(): Promise<void> {
    if (!this.detail) return;
    const detail = this.detail;
    const payload = {
      company: { security_id: detail.security_id, symbol: detail.symbol, name: detail.name, exchange: detail.exchange, industry: detail.industry },
      reporting: { annual_as_of: detail.as_of_period, latest_period: detail.current_pulse?.latest_period, generated_at: detail.generated_at, revision_warnings: detail.report_revision_warnings },
      score_status: { company_score: detail.company_score, status: detail.score_status, coverage: detail.coverage, valid_metric_count: detail.valid_metric_count, metric_count: detail.metric_count, missing_metrics: detail.missing_metrics, unpublished_reasons: detail.score_unpublished_reasons, confidence: detail.confidence, exclusion_reasons: detail.exclusion_reasons },
      operating_analysis: detail.operating_analysis,
      scoring_window: detail.scoring_window,
      evidence_contract_version: detail.evidence_contract_version,
      score_method: detail.score_method,
      risk_flags: detail.risk_flags,
      supplemental_metrics: detail.supplemental_metrics,
      current_pulse: detail.current_pulse,
      modules: detail.modules,
      metrics: detail.metrics,
      annual_trend: detail.trend,
      quarterly_trend: detail.quarterly_trend,
      trend_views: detail.trend_views,
      warnings: detail.warnings,
      boundaries: detail.boundaries,
    };
    const text = JSON.stringify(payload, null, 2);
    const copied = await this.copyText(text);
    this.copyStatus = copied ? '已复制' : '请手动复制';
    if (!copied) window.prompt('浏览器禁止了自动复制，请按 Ctrl+C 复制：', text);
    window.setTimeout(() => { this.copyStatus = ''; }, 1800);
  }

  private async copyText(text: string): Promise<boolean> {
    if (window.isSecureContext && navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch {
        // Fall through to the legacy selection API, which also works on HTTP pages.
      }
    }

    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.setAttribute('readonly', '');
    textarea.style.position = 'fixed';
    textarea.style.left = '-9999px';
    textarea.style.opacity = '0';
    textarea.style.pointerEvents = 'none';
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    textarea.setSelectionRange(0, text.length);
    try {
      return document.execCommand('copy');
    } catch {
      return false;
    } finally {
      document.body.removeChild(textarea);
    }
  }

  runAIReview(): void {
    if (!this.detail || this.aiLoading) return;
    this.aiLoading = true;
    this.aiError = '';
    this.api.reviewCompanyQuality(this.securityId).subscribe({
      next: (response) => { this.aiReview = response; this.aiLoading = false; },
      error: (error) => {
        this.aiLoading = false;
        this.aiError = error?.status === 503 ? 'AI Review 尚未配置 OpenRouter 密钥' : (error?.error?.detail || 'AI Review 调用失败');
      },
    });
  }

  reviewLabel(value: string): string {
    return {
      overall_assessment: '总体判断', operating_strengths: '经营优势', operating_concerns: '经营关注点',
      growth_assessment: '成长判断', earnings_quality_assessment: '盈利质量', financial_health_assessment: '财务健康',
      watch_items: '后续跟踪', data_limitations: '数据局限', conclusion: '结论',
    }[value] || value;
  }
  reviewValue(value: unknown): string { return Array.isArray(value) ? value.map((item) => `• ${item}`).join('\n') : typeof value === 'string' ? value : JSON.stringify(value, null, 2); }

  metricValue(item: CompanyQualityMetric): string {
    if (item.code === 'adjusted_margin_change_recent' && item.raw_value != null) return `${(item.raw_value * 100).toFixed(1)} 个百分点`;
    if (item.raw_value == null || item.status !== 'valid') return `${item.raw_value == null ? '' : this.ratio(item.raw_value) + ' · '}${this.reasonLabel(item.reason_code || 'insufficient_or_invalid_raw_fields')}`;
    return item.unit === 'ratio' ? this.ratio(item.raw_value) : `${item.raw_value.toFixed(2)}x`;
  }

  warningLabel(value: string): string {
    return {
      sparse_debt_fields_zero_assumption: '稀疏债务字段暂按 0 试算',
      current_industry_snapshot_only: '仅当前行业快照',
      unknown_sparse_fields_not_zero: '债务和商誉空值不视为零',
      corporate_action_adjustment_unverified: 'EPS送转股调整尚未验证，未计分',
      reconstructed_total_share_eps_not_reported_eps: '扣非EPS为按日加权总股本重建口径，不是公告基本或稀释EPS',
      governance_not_reviewed: '尚未排查完整审计和治理风险',
      industry_peer_fallback: '部分指标同行不足，回退全市场并降低置信度',
      publication_date_missing_current_snapshot_only: '部分公告日缺失，仅作当前快照评价，不支持历史时点回测',
    }[value] || value;
  }

  reasonLabel(value: string): string {
    return { missing_core_metrics: '基础指标缺失，不能按固定权重可靠评分',
      incomplete_shared_annual_window: '统一的五年度窗口不完整', missing_core_raw_fields: '基础原始字段缺失或无效',
      non_positive_equity_risk: '窗口内归母权益非正，扣非ROE按风险规则计0分（不是补零）',
      non_positive_revenue_risk: '窗口内营业收入非正，相关比率按风险规则计0分',
      non_positive_assets_risk: '窗口内总资产非正，相关指标按风险规则计0分',
      disclosed_zero_current_liabilities: '存在明确披露为零的流动负债，按各年度有界得分汇总，未虚构比率',
      latest_adjusted_profit_non_positive: '最新完整年度扣非利润非正', latest_operating_cashflow_negative: '最新完整年度经营现金流为负',
      coverage_below_80_percent: '有效权重不足80%，暂无法可靠评分',
      fewer_than_6_annual_periods: '不足6个完整年度点', non_consecutive_annual_periods: '年度不连续',
      requires_6_consecutive_annual_periods: '需要6个连续年度点', missing_swhy_l2_industry: '缺少申万二级行业',
      non_positive_latest_parent_equity: '最新归母权益非正', stale_annual_statements: '最新年报过旧',
      corporate_action_adjustment_unverified: '送转股调整未验证，不计算正式EPS增速',
      share_history_missing: '缺少股本结构历史', share_opening_history_missing: '缺少年初股本基线',
      share_history_requires_6_annual_periods: '股本重建需要6个完整年度',
      share_event_date_or_validity_unknown: '股本事件日期或有效性不明',
      share_event_amount_invalid: '股本事件数量无效', conflicting_share_revisions: '股本修订存在冲突',
      dividend_publication_date_unknown: '分红事件公告日期不明', bonus_ratio_unknown: '送转股比例缺失',
      conflicting_bonus_ratios: '同一除权日送转股比例冲突', bonus_event_not_reconciled: '送转股与股本变动未对账',
      bonus_share_ratio_mismatch: '送转股比例与股本增量不一致，暂不重建EPS',
      share_financial_reconciliation_failed: '股本历史与财报期末股本不一致', adjusted_profit_missing: '扣非利润缺失',
      debt_components_missing_zero_semantics_unverified: '债务分项有缺失，不能按零计算',
      debt_components_missing_or_invalid_invested_capital: '债务分项缺失或投入资本无效（见具体年份与字段）',
      historical_lease_opening_balance_requires_verification: '历史租赁字段缺失，需核对准则首次执行及期初调整表；未补零',
      missing_or_invalid_raw_field: '原始字段缺失或无效；未补零',
      non_positive_average_invested_capital: '期初期末平均投入资本非正，不适用此ROIC口径',
      short_debt_components_missing: '短期债务分项缺失', goodwill_missing_zero_semantics_unverified: '商誉未提供，不能视为零',
      interest_expense_missing_or_non_positive: '利息支出缺失或无法解释非正值', non_positive_ebitda: 'EBITDA非正',
      non_positive_cagr_endpoint: '利润增速端点非正，不能计算CAGR', insufficient_industry_peers: '有效行业同行不足15家',
      insufficient_or_invalid_raw_fields: '原始字段不足或无效' }[value] || value;
  }
  reasonList(values: string[]): string { return values.map((v) => this.reasonLabel(v)).join('；') || '暂无有效分数'; }
  gapRole(role: string): string {
    return { opening_balance: '期初基线', closing_balance: '期末', income: '利润表', average_capital: '平均投入资本' }[role] || role;
  }

  private displayEvidenceValue(value: unknown): string {
    if (typeof value === 'number') return Math.abs(value) < 5 ? `${(value * 100).toFixed(1)}%` : value.toFixed(2);
    if (Array.isArray(value)) return value.map((item) => JSON.stringify(item)).join(', ');
    return String(value ?? '-');
  }

  private buildCharts(detail: CompanyQualityDetail): void {
    const series = detail.trend_views?.[this.trendMode] || (this.trendMode === 'annual' ? detail.trend : []);
    const endYear = Number(series[series.length - 1]?.period.slice(0, 4));
    const years = this.historyWindow === 'all' ? Infinity : Number(this.historyWindow);
    this.displayedTrend = series.filter((p) => Number(p.period.slice(0, 4)) > endYear - years);
    const points = this.displayedTrend;
    const periods = points.map((point) => point.label || point.period);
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
        { name: '营业收入', type: 'bar', data: points.map((point) => point.revenue == null ? null : point.revenue / 1e8) },
        { name: '扣非净利润', type: 'line', data: points.map((point) => point.adjusted_net_profit == null ? null : point.adjusted_net_profit / 1e8) },
        { name: '经营现金流', type: 'line', data: points.map((point) => point.operating_cashflow == null ? null : point.operating_cashflow / 1e8) },
      ],
    };
    this.annualRateOptions = {
      ...base,
      yAxis: { type: 'value', name: '%', scale: true },
      series: [
        { name: '毛利率', type: 'line', data: points.map((point) => point.gross_margin == null ? null : point.gross_margin * 100) },
        { name: '扣非净利率', type: 'line', data: points.map((point) => point.adjusted_net_margin == null ? null : point.adjusted_net_margin * 100) },
        ...(this.trendMode === 'annual' ? [
          { name: 'ROIC', type: 'line' as const, data: points.map((point) => point.roic == null ? null : point.roic * 100) },
          { name: '扣非 ROE', type: 'line' as const, data: points.map((point) => point.adjusted_roe == null ? null : point.adjusted_roe * 100) },
        ] : []),
      ],
    };
    const quarterPeriods = periods;
    this.quarterlyOptions = {
      tooltip: { trigger: 'axis' }, legend: { top: 0 },
      grid: { left: 58, right: 24, top: 42, bottom: 56 },
      xAxis: { type: 'category', data: quarterPeriods, axisLabel: { rotate: 30 } },
      yAxis: { type: 'value', name: '同比变化率 %', scale: true },
      dataZoom: [{ type: 'inside' }, { type: 'slider', bottom: 5, height: 20 }],
      series: [
        { name: '营业收入同比变化率', type: 'line', data: points.map((point) => point.revenue_yoy == null ? null : point.revenue_yoy * 100) },
        { name: '扣非净利润同比变化率', type: 'line', data: points.map((point) => point.adjusted_net_profit_yoy == null ? null : point.adjusted_net_profit_yoy * 100) },
        { name: '经营现金流同比变化率', type: 'line', data: points.map((point) => point.operating_cashflow_yoy == null ? null : point.operating_cashflow_yoy * 100) },
      ],
    };
  }
}
