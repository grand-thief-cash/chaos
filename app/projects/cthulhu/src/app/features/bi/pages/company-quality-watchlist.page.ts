import { CommonModule } from '@angular/common';
import { Component, inject, OnInit } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { NzAlertModule } from 'ng-zorro-antd/alert';
import { NzButtonModule } from 'ng-zorro-antd/button';
import { NzCardModule } from 'ng-zorro-antd/card';
import { NzInputModule } from 'ng-zorro-antd/input';
import { NzSelectModule } from 'ng-zorro-antd/select';
import { NzSpinModule } from 'ng-zorro-antd/spin';
import { NzTableModule } from 'ng-zorro-antd/table';
import { NzTagModule } from 'ng-zorro-antd/tag';
import {
  CompanyQualityIndustryOption,
  CompanyQualityWatchlistItem,
  CompanyQualityWatchlistResponse,
} from '../models/bi.models';
import { ArtemisBiService } from '../services/artemis-bi.service';

@Component({
  selector: 'app-company-quality-watchlist-page',
  standalone: true,
  imports: [
    CommonModule, FormsModule, NzAlertModule, NzButtonModule, NzCardModule,
    NzInputModule, NzSelectModule, NzSpinModule, NzTableModule, NzTagModule,
  ],
  template: `
    <div class="quality-page">
      <nz-alert
        nzType="info"
        nzShowIcon
        nzMessage="Company Quality Operations V2 · 生产数据只读"
        nzDescription="一套12项基础经营质量分，固定权重与五年度窗口；基础指标全部可计算才评分，精细指标仅作拆解。亏损是风险，不是缺数。不含股价、估值或投资建议。">
      </nz-alert>
      @if (response?.ranking_coverage; as coverage) {
        <p>排名覆盖：{{ coverage.ranked }} / {{ coverage.universe }} 家；窗口 {{ response?.scoring_window?.start_period }} — {{ response?.scoring_window?.end_period }}。{{ coverage.scope }}</p>
        @if (industryCoverage; as industry) { <p>所选行业参与排名 {{ industry.ranked }} / {{ industry.universe }} 家（{{ industry.coverage | percent:'1.0-1' }}）；百分位仅相对参与排名样本。</p> }
      }

      <section class="summary-grid">
        <div class="summary-card">
          <span>筛选结果</span><strong>{{ response?.total ?? '-' }}</strong><small>家公司</small>
        </div>
        <div class="summary-card accent">
          <span>可可靠评分</span><strong>{{ response?.summary?.published ?? '-' }}</strong><small>当前筛选范围内</small>
        </div>
        <div class="summary-card">
          <span>平均质量分</span><strong>{{ response?.summary?.average_score ?? '-' }}</strong><small>仅统计可评分公司 / 100</small>
        </div>
        <div class="summary-card">
          <span>行业覆盖</span><strong>{{ response?.summary?.industries ?? '-' }}</strong><small>申万二级</small>
        </div>
      </section>

      <nz-card nzTitle="公司质量榜" [nzBordered]="false">
        <div class="filters">
          <label>
            <span>代码 / 名称</span>
            <input nz-input [(ngModel)]="query" placeholder="例如 600519 / 茅台" (keyup.enter)="search()" />
          </label>
          <label>
            <span>申万二级行业</span>
            <nz-select [(ngModel)]="industryCategoryId" nzAllowClear nzShowSearch nzPlaceHolder="全部行业">
              @for (industry of industries; track industry.category_id) {
                <nz-option [nzValue]="industry.category_id" [nzLabel]="industry.name + ' (' + industry.scored_count + '/' + industry.company_count + ')'" />
              }
            </nz-select>
          </label>
          <label>
            <span>最低质量分</span>
            <input nz-input type="number" min="0" max="100" [(ngModel)]="minScore" placeholder="不限" />
          </label>
          <label>
            <span>数据置信度</span>
            <nz-select [(ngModel)]="confidence" nzAllowClear nzPlaceHolder="全部">
              <nz-option nzValue="high" nzLabel="高" />
              <nz-option nzValue="medium" nzLabel="中" />
              <nz-option nzValue="low" nzLabel="低" />
              <nz-option nzValue="excluded" nzLabel="未评分" />
            </nz-select>
          </label>
          <label>
            <span>展示范围</span>
            <nz-select [(ngModel)]="includeUnavailable">
              <nz-option [nzValue]="false" nzLabel="可可靠评分公司" />
              <nz-option [nzValue]="true" nzLabel="全部公司（含数据不足）" />
            </nz-select>
          </label>
          <div class="actions">
            <button nz-button nzType="primary" (click)="search()">查询</button>
            <button nz-button (click)="reset()">重置</button>
            <button nz-button (click)="refresh()">手动重建 72h 快照</button>
          </div>
        </div>

        @if (error) {
          <nz-alert nzType="error" nzShowIcon [nzMessage]="error" class="error-alert" />
        }
        @if (loading) {
          <div class="loading"><nz-spin nzTip="首次构建需要读取生产原始年报和当前行业映射..." /></div>
        } @else {
          <nz-table
            #qualityTable
            [nzData]="items"
            nzSize="middle"
            [nzFrontPagination]="false"
            [nzPageIndex]="pageIndex"
            [nzPageSize]="pageSize"
            [nzTotal]="total"
            [nzShowSizeChanger]="false"
            (nzPageIndexChange)="changePage($event)">
            <thead>
              <tr>
                <th>公司</th>
                <th>申万二级</th>
                <th nzAlign="right">公司质量分</th>
                <th nzAlign="right">行业百分位</th>
                <th>分档</th>
                <th>覆盖 / 置信度</th>
                <th>报告期</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              @for (item of qualityTable.data; track item.security_id) {
                <tr>
                  <td>
                    <div class="company-cell"><strong>{{ item.name }}</strong><code>{{ item.symbol }} · {{ item.exchange }}</code></div>
                  </td>
                  <td>{{ item.industry?.name || '未映射' }}</td>
                  <td nzAlign="right"><span class="score">{{ item.company_score ?? '暂无法可靠评分' }}</span></td>
                  <td nzAlign="right">{{ item.industry_percentile == null ? '-' : (item.industry_percentile | number:'1.1-1') + '%' }}
                    <small>{{ item.industry_rank_scope === 'market' ? '回退可评分市场样本' : '行业可评分样本' }}</small>
                    @if (item.industry_rank_coverage; as coverage) { <small>行业覆盖 {{ coverage.ranked }} / {{ coverage.universe }}</small> }
                  </td>
                  <td><nz-tag [nzColor]="bandColor(item.company_score)">{{ item.company_score == null ? '数据不足或不适用' : '财务质量分' }}</nz-tag></td>
                  <td>
                    <div class="coverage-cell">
                      <span>{{ item.coverage | percent:'1.0-0' }}</span>
                      <nz-tag [nzColor]="confidenceColor(item.confidence)">{{ confidenceLabel(item.confidence) }}</nz-tag>
                    </div>
                    @if (item.company_score == null) {
                      <small class="excluded-reason">原因：{{ exclusionLabel(item.score_unpublished_reasons || item.exclusion_reasons) }}</small>
                    }
                  </td>
                  <td>{{ item.as_of_period || '-' }}</td>
                  <td><button nz-button nzType="link" (click)="openDetail(item)">状态 · 拆解 · 趋势 →</button></td>
                </tr>
              }
            </tbody>
          </nz-table>
        }

        @if (response?.boundaries?.length) {
          <div class="cache-note">快照：{{ response?.cache?.backend }} · 失效时间 {{ response?.cache?.expires_at | date:'yyyy-MM-dd HH:mm' }}</div>
          <div class="boundaries">
            @for (boundary of response!.boundaries; track boundary) { <span>· {{ boundary }}</span> }
          </div>
        }
      </nz-card>
    </div>
  `,
  styles: [`
    .quality-page { display: flex; flex-direction: column; gap: 16px; }
    .summary-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
    .summary-card { background: linear-gradient(145deg, #fff, #f7f9fc); border: 1px solid #edf0f5; border-radius: 10px; padding: 16px 18px; display: grid; gap: 3px; box-shadow: 0 3px 12px rgba(26, 40, 68, .05); }
    .summary-card.accent { background: linear-gradient(145deg, #fff7e6, #fff); border-color: #ffe0a3; }
    .summary-card span { color: #5f6b7a; font-size: 13px; }
    .summary-card strong { font-size: 28px; line-height: 1.15; color: #17233d; }
    .summary-card small { color: #98a2b3; }
    .filters { display: grid; grid-template-columns: 1.2fr 1.2fr .7fr .8fr 1fr; gap: 12px; align-items: end; margin-bottom: 18px; }
    .filters label { display: grid; gap: 5px; color: #596579; font-size: 12px; }
    .filters nz-select { width: 100%; }
    .actions { display: flex; gap: 8px; white-space: nowrap; grid-column: 1 / -1; }
    .loading { min-height: 260px; display: grid; place-items: center; }
    .error-alert { margin-bottom: 12px; }
    .company-cell { display: grid; gap: 3px; }
    .company-cell code { color: #8b95a5; font-size: 12px; }
    .score { color: #cf1322; font-size: 18px; font-weight: 700; }
    .coverage-cell { display: flex; gap: 6px; align-items: center; }
    .excluded-reason { display: block; margin-top: 4px; color: #cf1322; max-width: 220px; }
    .cache-note { margin-top: 14px; color: #1677ff; font-size: 12px; }
    .boundaries { margin-top: 14px; padding-top: 12px; border-top: 1px solid #f0f0f0; display: grid; gap: 3px; color: #8c8c8c; font-size: 12px; }
    @media (max-width: 1200px) { .summary-grid { grid-template-columns: repeat(2, 1fr); } .filters { grid-template-columns: repeat(2, 1fr); } .actions { grid-column: 1 / -1; } }
  `],
})
export class CompanyQualityWatchlistPageComponent implements OnInit {
  private readonly api = inject(ArtemisBiService);
  private readonly router = inject(Router);

  loading = false;
  error = '';
  response: CompanyQualityWatchlistResponse | null = null;
  items: CompanyQualityWatchlistItem[] = [];
  industries: CompanyQualityIndustryOption[] = [];
  total = 0;
  pageIndex = 1;
  readonly pageSize = 50;
  query = '';
  industryCategoryId: number | null = null;
  minScore: number | null = null;
  confidence: string | null = null;
  includeUnavailable = false;
  get industryCoverage() { return this.response?.ranking_coverage?.industries.find((item) => item.category_id === this.industryCategoryId); }

  ngOnInit(): void {
    this.api.getCompanyQualityIndustries().subscribe({
      next: (response) => this.industries = response.items,
      error: () => this.industries = [],
    });
    this.load(false);
  }

  search(): void { this.pageIndex = 1; this.load(false); }
  refresh(): void { this.pageIndex = 1; this.load(true); }
  changePage(page: number): void { this.pageIndex = page; this.load(false); }

  reset(): void {
    this.query = '';
    this.industryCategoryId = null;
    this.minScore = null;
    this.confidence = null;
    this.includeUnavailable = false;
    this.search();
  }

  openDetail(item: CompanyQualityWatchlistItem): void {
    this.router.navigate(['/bi/company-quality', item.security_id]);
  }

  bandColor(score: number | null): string {
    if (score == null) return 'default';
    if (score >= 95) return 'red';
    if (score >= 90) return 'orange';
    if (score >= 80) return 'green';
    if (score >= 70) return 'blue';
    return 'default';
  }

  confidenceColor(value: string): string {
    return { high: 'green', medium: 'blue', low: 'orange', excluded: 'default' }[value] || 'default';
  }

  confidenceLabel(value: string): string {
    return { high: '高', medium: '中', low: '低', excluded: '未评分' }[value] || value;
  }

  exclusionLabel(values: string[]): string {
    const labels: Record<string, string> = {
      missing_core_metrics: '基础原始指标缺失，固定权重不可比较', incomplete_shared_annual_window: '统一五年度窗口不完整',
      coverage_below_80_percent: '可用指标覆盖低于 80%', fewer_than_6_annual_periods: '年度数据不足 6 年',
      missing_swhy_l2_industry: '缺少申万二级行业', non_positive_latest_parent_equity: '最新归母权益非正',
      non_consecutive_annual_periods: '年度不连续', stale_annual_statements: '年报过旧',
    };
    return values.length ? values.map((value) => labels[value] || value).join('；') : '原始数据不足';
  }

  private load(refresh: boolean): void {
    this.loading = true;
    this.error = '';
    this.api.getCompanyQualityWatchlist({
      q: this.query.trim() || undefined,
      industry_category_id: this.industryCategoryId ?? undefined,
      min_score: this.minScore == null ? undefined : Number(this.minScore),
      confidence: this.confidence || undefined,
      include_excluded: this.includeUnavailable,
      limit: this.pageSize,
      offset: (this.pageIndex - 1) * this.pageSize,
      refresh,
    }).subscribe({
      next: (response) => {
        this.response = response;
        this.items = response.items;
        this.total = response.total;
        this.loading = false;
        if (refresh) {
          this.api.getCompanyQualityIndustries().subscribe({ next: (result) => this.industries = result.items });
        }
      },
      error: (error) => {
        this.items = [];
        this.total = 0;
        this.loading = false;
        this.error = error?.error?.detail || '质量评分数据加载失败';
      },
    });
  }
}
