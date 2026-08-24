import { CommonModule } from '@angular/common';
import { Component, OnInit, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { forkJoin } from 'rxjs';
import { NzAlertModule } from 'ng-zorro-antd/alert';
import { NzButtonModule } from 'ng-zorro-antd/button';
import { NzCardModule } from 'ng-zorro-antd/card';
import { NzSelectModule } from 'ng-zorro-antd/select';
import { NzSpinModule } from 'ng-zorro-antd/spin';
import { NzStatisticModule } from 'ng-zorro-antd/statistic';
import { NzTableModule } from 'ng-zorro-antd/table';
import { NzTabsModule } from 'ng-zorro-antd/tabs';
import { NzTagModule } from 'ng-zorro-antd/tag';

import {
  CommoditySpotSeries,
  IndustrySeries,
  MacroSeries,
  OpportunityChange,
  OpportunityChangeSummary,
  OpportunityDiscoveryApiService,
  RawObservation,
  SecurityIdentity,
} from '../services/opportunity-discovery-api.service';

const CAPEX_SYMBOLS = ['AAPL', 'MSFT', 'AMZN', 'GOOGL', 'META', 'NVDA', 'AVGO'];
@Component({
  selector: 'app-opportunity-discovery-page',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    NzAlertModule,
    NzButtonModule,
    NzCardModule,
    NzSelectModule,
    NzSpinModule,
    NzStatisticModule,
    NzTableModule,
    NzTabsModule,
    NzTagModule,
  ],
  styles: [`
    .page { padding: 16px; }
    .intro { margin-bottom: 12px; }
    .toolbar { display: flex; align-items: flex-end; gap: 12px; flex-wrap: wrap; }
    .field label { display: block; margin-bottom: 4px; color: #666; font-size: 12px; }
    .range { width: 145px; }
    .summary { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; margin: 12px 0; }
    .change-grid { display: grid; grid-template-columns: repeat(4, minmax(160px, 1fr)); gap: 10px; margin: 12px 0; }
    .change-card { border-left: 3px solid #d9d9d9; }
    .change-card.up { border-left-color: #cf1322; }
    .change-card.down { border-left-color: #389e0d; }
    .change-card.flat { border-left-color: #1677ff; }
    .change-value { margin: 5px 0; font-size: 20px; font-weight: 650; font-variant-numeric: tabular-nums; }
    .change-card.up .change-value { color: #cf1322; }
    .change-card.down .change-value { color: #389e0d; }
    .coverage-line { display: flex; gap: 16px; flex-wrap: wrap; margin-top: 4px; }
    .muted { color: #8c8c8c; font-size: 12px; }
    .code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
    .number { font-variant-numeric: tabular-nums; }
    pre { max-width: 420px; margin: 0; white-space: pre-wrap; word-break: break-word; font-size: 11px; }
    @media (max-width: 980px) { .change-grid { grid-template-columns: repeat(2, minmax(150px, 1fr)); } }
    @media (max-width: 760px) { .page { padding: 8px; } .field, nz-select, .range { width: 100% !important; } .change-grid { grid-template-columns: 1fr; } }
  `],
  template: `
    <div class="page">
      <nz-alert
        class="intro"
        nzType="info"
        nzShowIcon
        nzMessage="Opportunity Discovery · 原始数据与 Change First"
        nzDescription="先看数据覆盖和当前、前值、1/3/12 个月变化；保留 PhoenixA 原始记录供核对。本期不计算机会评分。"
      ></nz-alert>

      <nz-tabset [nzSelectedIndex]="activeTab" (nzSelectedIndexChange)="changeTab($event)">
        <nz-tab nzTitle="Macro 宏观"></nz-tab>
        <nz-tab nzTitle="Industry 产业"></nz-tab>
        <nz-tab nzTitle="Commodity Spot 现货"></nz-tab>
        <nz-tab nzTitle="Futures 期货"></nz-tab>
        <nz-tab nzTitle="Company CapEx"></nz-tab>
      </nz-tabset>

      <nz-card nzSize="small">
        <div class="toolbar">
          @if (activeTab === 0) {
            <div class="field">
              <label>宏观模块 / 序列</label>
              <nz-select [(ngModel)]="selectedMacroId" (ngModelChange)="selectDefaultSource()" style="width: 330px;" nzShowSearch>
                @for (item of macroSeries; track item.series_id) {
                  <nz-option [nzValue]="item.series_id" [nzLabel]="macroLabel(item)"></nz-option>
                }
              </nz-select>
            </div>
          } @else if (activeTab === 1) {
            <div class="field">
              <label>产业模块 / 序列</label>
              <nz-select [(ngModel)]="selectedIndustryId" (ngModelChange)="selectDefaultSource()" style="width: 330px;" nzShowSearch>
                @for (item of industrySeries; track item.series_id) {
                  <nz-option [nzValue]="item.series_id" [nzLabel]="industryLabel(item)"></nz-option>
                }
              </nz-select>
            </div>
          } @else if (activeTab === 2) {
            <div class="field">
              <label>商品现货序列</label>
              <nz-select [(ngModel)]="selectedSpotId" (ngModelChange)="selectDefaultSource()" style="width: 330px;" nzShowSearch>
                @for (item of commoditySpots; track item.spot_id) {
                  <nz-option [nzValue]="item.spot_id" [nzLabel]="item.name_zh + ' · ' + item.market_code"></nz-option>
                }
              </nz-select>
            </div>
          } @else if (activeTab === 3) {
            <div class="field">
              <label>国内期货连续合约</label>
              <nz-select [(ngModel)]="selectedFutureId" style="width: 330px;" nzShowSearch>
                @for (item of futures; track item.security_id) {
                  <nz-option [nzValue]="item.security_id" [nzLabel]="item.symbol + ' · ' + item.name"></nz-option>
                }
              </nz-select>
            </div>
          } @else if (activeTab === 4) {
            <div class="field">
              <label>大型科技公司</label>
              <nz-select [(ngModel)]="selectedCompanyId" style="width: 330px;" nzShowSearch>
                @for (item of companies; track item.security_id) {
                  <nz-option [nzValue]="item.security_id" [nzLabel]="item.symbol + ' · ' + item.name"></nz-option>
                }
              </nz-select>
            </div>
          }
          @if (activeTab < 3) {
            <div class="field">
              <label>数据来源</label>
              <nz-select [(ngModel)]="selectedSource" style="width: 240px;">
                @for (item of sourceOptions(); track item.value) {
                  <nz-option [nzValue]="item.value" [nzLabel]="item.label"></nz-option>
                }
              </nz-select>
            </div>
          }
          <div class="field"><label>开始日期</label><input class="range" type="date" [(ngModel)]="startDate" /></div>
          <div class="field"><label>结束日期</label><input class="range" type="date" [(ngModel)]="endDate" /></div>
          <button nz-button nzType="primary" [nzLoading]="loading" [disabled]="catalogLoading || !hasSelection()" (click)="loadActive()">刷新数据与变化</button>
        </div>
      </nz-card>

      @if (error) {
        <nz-alert nzType="error" nzShowIcon [nzMessage]="error" style="display:block; margin-top:12px;"></nz-alert>
      }

      <nz-spin [nzSpinning]="catalogLoading || loading">
        <div class="summary">
          <nz-card nzSize="small"><nz-statistic nzTitle="历史覆盖记录" [nzValue]="changeSummary?.coverage?.row_count ?? displayRows().length"></nz-statistic></nz-card>
          <nz-card nzSize="small"><nz-statistic nzTitle="最新日期" [nzValue]="changeSummary?.coverage?.latest_date || latestDate() || '-'"></nz-statistic></nz-card>
          <nz-card nzSize="small"><nz-statistic nzTitle="最新值" [nzValue]="formatNumber(changeSummary?.latest?.value ?? latestNumericValue())"></nz-statistic><span class="muted">{{ activeUnit() }}</span></nz-card>
          <nz-card nzSize="small"><div class="muted">当前数据</div><strong>{{ activeName() || '请选择序列' }}</strong><br><nz-tag nzColor="blue">{{ sourceName() }}</nz-tag></nz-card>
        </div>

        @if (changeSummary) {
          <nz-card nzSize="small" nzTitle="变化视图 · 不做利好/利空解释">
            <div class="coverage-line muted">
              <span>覆盖 {{ changeSummary.coverage.first_date || '-' }} → {{ changeSummary.coverage.latest_date || '-' }}</span>
              <span>距今天 {{ changeSummary.coverage.freshness_days ?? '-' }} 天</span>
              <span>主观察窗口 {{ changeSummary.primary_period || '-' }}</span>
            </div>
            <div class="change-grid">
              @for (period of changePeriods; track period.key) {
                <div class="change-card" [class]="'change-card ' + (changeSummary.changes[period.key]?.direction || 'flat')">
                  <div class="muted">{{ period.label }}</div>
                  <div class="change-value">{{ formatChange(changeSummary.changes[period.key]) }}</div>
                  <div class="muted">基准 {{ changeSummary.changes[period.key]?.reference_date || '无足够历史' }}</div>
                </div>
              }
            </div>
            @if (changeSummary.note) { <nz-alert nzType="warning" [nzMessage]="changeSummary.note"></nz-alert> }
          </nz-card>
        }

        <div class="muted" style="margin:14px 0 6px;">PhoenixA 原始记录（用于核对，不是评分结果）</div>

        @if (activeTab < 3) {
          <nz-table #observationTable [nzData]="rows" [nzPageSize]="25" nzSize="small" nzBordered>
            <thead><tr><th>日期</th><th>数值</th><th>单位</th><th>来源</th><th>原始字段</th></tr></thead>
            <tbody>
              @for (row of observationTable.data; track rowDate(row) + '-' + rowValue(row)) {
                <tr>
                  <td>{{ rowDate(row) }}</td>
                  <td class="number"><strong>{{ formatNumber(rowValue(row)) }}</strong></td>
                  <td>{{ activeUnit() }}</td>
                  <td>{{ sourceName() }}</td>
                  <td><pre>{{ row.extra_json | json }}</pre></td>
                </tr>
              }
            </tbody>
          </nz-table>
        } @else if (activeTab === 3) {
          <nz-table #futureTable [nzData]="rows" [nzPageSize]="25" nzSize="small" nzBordered>
            <thead><tr><th>交易日</th><th>开</th><th>高</th><th>低</th><th>收</th><th>涨跌幅</th><th>成交量</th></tr></thead>
            <tbody>
              @for (row of futureTable.data; track row.trade_date) {
                <tr>
                  <td>{{ row.trade_date }}</td><td>{{ formatNumber(row.open) }}</td><td>{{ formatNumber(row.high) }}</td>
                  <td>{{ formatNumber(row.low) }}</td><td><strong>{{ formatNumber(row.close) }}</strong></td>
                  <td>{{ formatNumber(row.pct_chg) }}%</td><td>{{ formatNumber(row.volume, 0) }}</td>
                </tr>
              }
            </tbody>
          </nz-table>
        } @else if (activeTab === 4) {
          <nz-table #capexTable [nzData]="capexRows" [nzPageSize]="25" nzSize="small" nzBordered>
            <thead><tr><th>报告期</th><th>表单</th><th>财季</th><th>CapEx (USD)</th><th>披露日</th><th>SEC Tag / Accession</th></tr></thead>
            <tbody>
              @for (row of capexTable.data; track row.reporting_period + '-' + row.statement_code) {
                <tr>
                  <td>{{ row.reporting_period }}</td><td>{{ row.report_type }}</td><td>{{ capexData(row).fp || '-' }}</td>
                  <td class="number"><strong>{{ formatNumber(capexData(row).capex, 0) }}</strong></td>
                  <td>{{ row.actual_ann_date || row.ann_date }}</td>
                  <td><span class="code">{{ capexData(row).tag }}</span><br><span class="muted">{{ capexData(row).accn }}</span></td>
                </tr>
              }
            </tbody>
          </nz-table>
        }
      </nz-spin>
    </div>
  `,
})
export class OpportunityDiscoveryPageComponent implements OnInit {
  private readonly api = inject(OpportunityDiscoveryApiService);

  activeTab = 0;
  startDate = '2015-01-01';
  endDate = new Date().toISOString().slice(0, 10);
  catalogLoading = true;
  loading = false;
  error = '';
  rows: RawObservation[] = [];
  capexRows: any[] = [];
  changeSummary: OpportunityChangeSummary | null = null;
  readonly changePeriods: Array<{ key: 'previous' | '1m' | '3m' | '12m'; label: string }> = [
    { key: 'previous', label: '较前值' },
    { key: '1m', label: '较 1 个月' },
    { key: '3m', label: '较 3 个月' },
    { key: '12m', label: '较 12 个月' },
  ];

  macroSeries: MacroSeries[] = [];
  industrySeries: IndustrySeries[] = [];
  commoditySpots: CommoditySpotSeries[] = [];
  futures: SecurityIdentity[] = [];
  companies: SecurityIdentity[] = [];
  selectedMacroId = 0;
  selectedIndustryId = 0;
  selectedSpotId = 0;
  selectedFutureId = 0;
  selectedCompanyId = 0;
  selectedSource = 'akshare';

  ngOnInit(): void {
    forkJoin({
      macro: this.api.listMacroSeries(),
      industry: this.api.listIndustrySeries(),
      spots: this.api.listCommoditySpots(),
      futures: this.api.listSecurities('futures', 'zh'),
      companies: this.api.listSecurities('stock', 'us', CAPEX_SYMBOLS),
    }).subscribe({
      next: result => {
        this.macroSeries = (result.macro.data || []).filter(item => item.enabled);
        this.industrySeries = (result.industry.data || []).filter(item => item.enabled);
        this.commoditySpots = (result.spots.data || []).filter(item => item.enabled);
        this.futures = result.futures.data || [];
        this.companies = (result.companies.data || []).sort((a, b) => a.symbol.localeCompare(b.symbol));
        this.selectedMacroId = this.macroSeries.find(item => item.series_code === 'CN_PMI_MANUFACTURING')?.series_id || this.macroSeries[0]?.series_id || 0;
        this.selectedIndustryId = this.industrySeries[0]?.series_id || 0;
        this.selectedSpotId = this.commoditySpots[0]?.spot_id || 0;
        this.selectedFutureId = this.futures[0]?.security_id || 0;
        this.selectedCompanyId = this.companies[0]?.security_id || 0;
        this.selectDefaultSource();
        this.catalogLoading = false;
        if (this.hasSelection()) this.loadActive();
      },
      error: (err: any) => {
        this.catalogLoading = false;
        this.error = `读取 Opportunity Discovery 数据目录失败：${err?.message || err}`;
      },
    });
  }

  changeTab(index: number): void {
    this.activeTab = index;
    this.rows = [];
    this.capexRows = [];
    this.changeSummary = null;
    this.error = '';
    this.selectDefaultSource();
    if (!this.catalogLoading && this.hasSelection()) this.loadActive();
  }

  loadActive(): void {
    this.loading = true;
    this.error = '';
    const rawRequest: any = this.activeTab === 0
      ? this.api.queryMacro(this.selectedSource, this.selectedMacroId, this.startDate, this.endDate)
      : this.activeTab === 1
        ? this.api.queryIndustry(this.selectedSource, this.selectedIndustryId, this.startDate, this.endDate)
        : this.activeTab === 2
          ? this.api.queryCommodity(this.selectedSource, this.selectedSpotId, this.startDate, this.endDate)
          : this.activeTab === 3
            ? this.api.queryFutures(this.selectedFutureId, this.startDate, this.endDate)
            : this.api.queryCapex(this.selectedCompanyId, this.startDate, this.endDate);
    const domain = (['macro', 'industry', 'spot', 'futures', 'capex'] as const)[this.activeTab];
    const identityId = [
      this.selectedMacroId, this.selectedIndustryId, this.selectedSpotId,
      this.selectedFutureId, this.selectedCompanyId,
    ][this.activeTab];
    forkJoin({
      raw: rawRequest,
      change: this.api.queryChange(
        domain, identityId, this.changeSource(), this.startDate, this.endDate
      ),
    }).subscribe({
      next: ({ raw: payload, change }: any) => {
        const data = payload?.data;
        const records = Array.isArray(payload?.rows)
          ? payload.rows.map((item: any) => ({ ...(item.top_level || {}), data_json: item.data_json || {} }))
          : Array.isArray(data) ? data : (data?.items || data?.list || []);
        if (this.activeTab === 4) {
          this.capexRows = [...records].sort((a, b) => String(b.reporting_period || '').localeCompare(String(a.reporting_period || '')));
          this.rows = [];
        } else {
          this.rows = [...records].sort((a, b) => this.rowDate(b).localeCompare(this.rowDate(a)));
          this.capexRows = [];
        }
        this.changeSummary = change?.data || null;
        this.loading = false;
      },
      error: (err: any) => {
        this.loading = false;
        this.error = `读取原始数据失败：${err?.message || err}`;
      },
    });
  }

  displayRows(): any[] { return this.activeTab === 4 ? this.capexRows : this.rows; }
  hasSelection(): boolean {
    return [
      this.selectedMacroId, this.selectedIndustryId, this.selectedSpotId,
      this.selectedFutureId, this.selectedCompanyId,
    ][this.activeTab] > 0;
  }
  selectedMacro(): MacroSeries | undefined { return this.macroSeries.find(item => item.series_id === this.selectedMacroId); }
  selectedIndustry(): IndustrySeries | undefined { return this.industrySeries.find(item => item.series_id === this.selectedIndustryId); }
  selectedSpot(): CommoditySpotSeries | undefined { return this.commoditySpots.find(item => item.spot_id === this.selectedSpotId); }
  selectedFuture(): SecurityIdentity | undefined { return this.futures.find(item => item.security_id === this.selectedFutureId); }
  selectedCompany(): SecurityIdentity | undefined { return this.companies.find(item => item.security_id === this.selectedCompanyId); }
  macroLabel(item: MacroSeries): string { return `${this.categoryLabel(item.category)} · ${item.name_zh}`; }
  industryLabel(item: IndustrySeries): string { return `${item.industry_code.toUpperCase()} · ${item.name_zh}`; }
  categoryLabel(category: string): string { return ({ growth: '增长', inflation: '通胀', liquidity: '利率与流动性', bond_yield: '利率', yield_spread: '利差', gdp_yoy: '增长' } as Record<string, string>)[category] || category; }

  activeName(): string {
    return this.activeTab === 0 ? this.selectedMacro()?.name_zh || ''
      : this.activeTab === 1 ? this.selectedIndustry()?.name_zh || ''
      : this.activeTab === 2 ? this.selectedSpot()?.name_zh || ''
      : this.activeTab === 3 ? `${this.selectedFuture()?.symbol || ''} ${this.selectedFuture()?.name || ''}`.trim()
      : `${this.selectedCompany()?.symbol || ''} ${this.selectedCompany()?.name || ''}`.trim();
  }

  activeUnit(): string {
    return this.activeTab === 0 ? this.selectedMacro()?.unit || ''
      : this.activeTab === 1 ? this.selectedIndustry()?.unit || ''
      : this.activeTab === 2 ? this.selectedSpot()?.unit || ''
      : this.activeTab === 3 ? 'contract quote'
      : 'USD';
  }

  macroSource(): string { return ['US_RETAIL_SALES', 'US_INDUSTRIAL_PRODUCTION'].includes(this.selectedMacro()?.series_code || '') ? 'fred' : 'akshare'; }
  changeSource(): string { return this.activeTab < 3 ? this.selectedSource : ['sina_akshare', 'sec'][this.activeTab - 3]; }
  sourceName(): string {
    if (this.activeTab < 3) return this.sourceOptions().find(item => item.value === this.selectedSource)?.label || this.selectedSource;
    return ['Sina / AKShare', 'SEC'][this.activeTab - 3];
  }

  sourceOptions(): Array<{ value: string; label: string }> {
    if (this.activeTab === 0) return [
      { value: 'akshare', label: 'AKShare' },
      { value: 'fred', label: 'FRED' },
    ];
    if (this.activeTab === 1) return [
      { value: 'akshare', label: 'AKShare' },
      { value: 'fred', label: 'FRED' },
    ];
    return [{ value: 'akshare', label: 'AKShare' }];
  }

  selectDefaultSource(): void {
    if (this.activeTab === 0) {
      this.selectedSource = this.macroSource();
      return;
    }
    if (this.activeTab === 1) {
      this.selectedSource = (this.selectedIndustry()?.series_code || '').startsWith('US_') ? 'fred' : 'akshare';
      return;
    }
    if (this.activeTab === 2) this.selectedSource = 'akshare';
  }
  rowDate(row: RawObservation): string { return row.observation_date || row.quote_date || row.trade_date || ''; }
  rowValue(row: RawObservation): number | undefined { return row.value ?? row.price ?? row.close; }
  latestDate(): string { const row = this.displayRows()[0]; return row ? (this.activeTab === 4 ? row.reporting_period : this.rowDate(row)) : ''; }
  latestValue(): string { const row = this.displayRows()[0]; const value = row ? (this.activeTab === 4 ? this.capexData(row).capex : this.rowValue(row)) : undefined; return this.formatNumber(value); }
  latestNumericValue(): number | undefined { const row = this.displayRows()[0]; return row ? (this.activeTab === 4 ? this.capexData(row).capex : this.rowValue(row)) : undefined; }

  formatChange(change: OpportunityChange | null): string {
    if (!change) return '-';
    if (this.changeSummary?.change_type === 'percentage_point') {
      return `${change.absolute_change >= 0 ? '+' : ''}${this.formatNumber(change.absolute_change, 3)} pp`;
    }
    if (this.changeSummary?.change_type === 'absolute') {
      return `${change.absolute_change >= 0 ? '+' : ''}${this.formatNumber(change.absolute_change, 2)} 元/头`;
    }
    if (change.percent_change === null) return '-';
    return `${change.percent_change >= 0 ? '+' : ''}${this.formatNumber(change.percent_change, 2)}%`;
  }

  capexData(row: any): any {
    if (typeof row?.data_json === 'string') {
      try { return JSON.parse(row.data_json); } catch { return {}; }
    }
    return row?.data_json || {};
  }

  formatNumber(value: unknown, digits = 4): string {
    const number = Number(value);
    if (!Number.isFinite(number)) return '-';
    return number.toLocaleString('zh-CN', { maximumFractionDigits: digits });
  }
}
