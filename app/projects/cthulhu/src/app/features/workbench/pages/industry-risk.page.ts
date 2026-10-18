import { CommonModule } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, OnInit, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { NzAlertModule } from 'ng-zorro-antd/alert';
import { NzButtonModule } from 'ng-zorro-antd/button';
import { NzCardModule } from 'ng-zorro-antd/card';
import { NzDescriptionsModule } from 'ng-zorro-antd/descriptions';
import { NzEmptyModule } from 'ng-zorro-antd/empty';
import { NzSpinModule } from 'ng-zorro-antd/spin';
import { NzTableModule } from 'ng-zorro-antd/table';
import { NzTagModule } from 'ng-zorro-antd/tag';
import { NzToolTipModule } from 'ng-zorro-antd/tooltip';
import type { EChartsOption } from 'echarts';
import { NgxEchartsModule } from 'ngx-echarts';

import {
  IndustryCategory,
  IndustryRiskAssessment,
  IndustryRiskSignal,
} from '../models/risk-intelligence.model';
import { RiskIntelligenceApiService } from '../services/risk-intelligence-api.service';

type IndustryBand = 'ALL' | 'HIGH' | 'WATCH' | 'LOW';
type IndustryLevel = 1 | 2 | 3;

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
    .toolbar, .scope-line, .match-list { display: flex; align-items: flex-end; gap: 8px; flex-wrap: wrap; }
    label { display: block; margin-bottom: 4px; color: #6b7280; font-size: 12px; }
    input, select { height: 32px; padding: 0 8px; border: 1px solid #d9d9d9; border-radius: 6px; background: #fff; }
    .hierarchy-search { display: grid; grid-template-columns: minmax(250px, 420px) auto 1fr; gap: 8px; align-items: end; }
    .hierarchy-search input { width: 100%; }
    .hierarchy-browser { display: grid; grid-template-columns: repeat(3, minmax(180px, 1fr)) auto; gap: 8px; align-items: end; margin-bottom: 12px; padding-bottom: 12px; border-bottom: 1px dashed #d9e0e8; }
    .hierarchy-browser select { width: 100%; }
    .scope-line { margin-top: 10px; align-items: center; }
    .match-list { margin-top: 10px; align-items: center; }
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
    .model-notes { margin-top: 12px; border: 1px solid #dfe5ec; border-radius: 8px; background: #fff; }
    .model-notes summary { padding: 12px 14px; cursor: pointer; font-weight: 650; color: #27364a; }
    .model-spec { margin: 0; padding: 0 14px 14px; white-space: pre-wrap; word-break: break-word; color: #374151; font: 12px/1.75 ui-monospace, SFMono-Regular, Menlo, monospace; }
    @media (max-width: 900px) {
      .page { padding: 10px; }
      .summary { grid-template-columns: repeat(2, minmax(130px, 1fr)); }
      .detail-grid, .hierarchy-search, .hierarchy-browser { grid-template-columns: 1fr; }
    }
  `],
  template: `
    <div class="page">
      <div class="head">
        <div>
          <h2>A 股行业风险 <span class="help" nz-tooltip [nzTooltipTitle]="pageHelp" tabindex="0">?</span></h2>
          <div class="muted">申万一级总览与二、三级按需钻取 · 行业专项风险不再改变大盘警报</div>
        </div>
        <div class="toolbar">
          <div><label>查询上界（可选）</label><input type="date" [(ngModel)]="asOfDate" /></div>
          <div><label>当前清单筛选</label><input [(ngModel)]="keyword" placeholder="名称或代码" /></div>
          <div>
            <label>风险分层</label>
            <select [(ngModel)]="band">
              <option value="ALL">全部</option><option value="HIGH">高信号 ≥60</option><option value="WATCH">关注 40–60</option><option value="LOW">低信号 &lt;40</option>
            </select>
          </div>
          <button nz-button nzType="primary" [nzLoading]="loading" (click)="load()">刷新行业风险</button>
        </div>
      </div>

      <nz-card nzSize="small" nzTitle="定位细分行业">
        <div class="hierarchy-browser">
          <div>
            <label>① 申万一级</label>
            <select [(ngModel)]="selectedLevelOneCode" (ngModelChange)="selectLevelOne($event)">
              <option value="">请选择一级行业</option>
              @for (item of levelOneCategories; track item.id) { <option [value]="item.code">{{ item.name }}</option> }
            </select>
          </div>
          <div>
            <label>② 申万二级</label>
            <select [(ngModel)]="selectedLevelTwoCode" [disabled]="!levelTwoCategories.length" (ngModelChange)="selectLevelTwo($event)">
              <option value="">请选择二级行业</option>
              @for (item of levelTwoCategories; track item.id) { <option [value]="item.code">{{ item.name }}</option> }
            </select>
          </div>
          <div>
            <label>③ 申万三级</label>
            <select [(ngModel)]="selectedLevelThreeCode" [disabled]="!levelThreeCategories.length" (ngModelChange)="selectLevelThree($event)">
              <option value="">请选择三级行业</option>
              @for (item of levelThreeCategories; track item.id) { <option [value]="item.code">{{ item.name }}</option> }
            </select>
          </div>
          <span class="muted">{{ hierarchyLoading ? '正在加载分类…' : '逐级点选后自动打开对应同层风险范围' }}</span>
        </div>
        <div class="hierarchy-search">
          <div><label>可输入名称、分类代码或别名</label><input [(ngModel)]="hierarchyQuery" placeholder="例如：PCB、印制电路板、850822.SI" (keyup.enter)="searchHierarchy()" /></div>
          <button nz-button [nzLoading]="searching" (click)="searchHierarchy()">搜索全部层级</button>
          <span class="muted">一级 31 个、二级 134 个、三级 346 个；只有选中细分范围后才加载该父级下的历史。</span>
        </div>
        @if (searchErrorMessage) { <div class="muted" style="color:#cf1322;margin-top:8px;">{{ searchErrorMessage }}</div> }
        @if (searchMatches.length) {
          <div class="match-list">
            <span class="muted">匹配：</span>
            @for (item of searchMatches; track item.id) {
              <button nz-button nzSize="small" (click)="openCategory(item)">{{ levelLabel(item.level) }} · {{ item.name }}{{ item.parent_name ? ' / ' + item.parent_name : '' }}</button>
            }
          </div>
        }
        <div class="scope-line">
          <nz-tag nzColor="blue">当前范围：{{ scopeTitle() }}</nz-tag>
          @if (scopeLevel > 1) { <button nz-button nzSize="small" (click)="returnToLevelOne()">返回一级总览</button> }
          <span class="muted">{{ assessment?.comparison_scope || '行业风险在同层、同父级范围内相对比较。' }}</span>
        </div>
      </nz-card>

      @if (errorMessage) {
        <nz-alert nzCloseable class="section" nzType="error" nzShowIcon nzMessage="行业风险输入不可用" [nzDescription]="errorMessage"></nz-alert>
      }

      <nz-spin [nzSpinning]="loading">
        @if (assessment; as result) {
          @if (result.signals.length) {
            <nz-alert nzCloseable class="section" nzShowIcon [nzType]="result.high_signal_count ? 'warning' : 'success'" [nzMessage]="result.business_alert" nzDescription="行业高分用于决定先复核哪里，不代表该行业一定下跌，也不是买卖排名。"></nz-alert>

            <div class="summary">
              <div class="summary-item"><strong>{{ filteredIndustries().length }} / {{ result.universe_size }}</strong><span class="muted">当前显示 / 有效行业数</span></div>
              <div class="summary-item"><strong style="color:#cf1322">{{ result.high_signal_count }}</strong><span class="muted">高信号行业（≥60）</span></div>
              <div class="summary-item"><strong style="color:#d48806">{{ result.watch_signal_count }}</strong><span class="muted">关注行业（40–60）</span></div>
              <div class="summary-item"><strong>{{ result.as_of_date || '—' }}</strong><span class="muted">行业计算截面</span></div>
            </div>

            @if (result.universe_size < 5) {
              <nz-alert nzCloseable nzType="info" nzShowIcon nzMessage="当前比较域较窄" nzDescription="该父级下可比行业少于 5 个，分数仍按同层口径计算，但横截面相对排名稳定性较弱；请优先阅读拥挤和估值原始证据。"></nz-alert>
            }

            <nz-card nzSize="small" nzTitle="拥挤 × 估值风险地图">
              <div class="muted">越靠右表示成交与领涨越拥挤，越靠上表示PE/PB越接近行业自身历史极端位置；点的大小代表综合风险。估值缺失行业不绘制在二维图中，但仍按拥挤度形成综合分。</div>
              @if (riskMapOptions) { <div echarts [options]="riskMapOptions" class="chart"></div> }
            </nz-card>

            <nz-card class="section" nzSize="small" [nzTitle]="scopeTitle() + '风险清单（完整展示）'">
              <div class="muted" style="margin-bottom:8px;">当前展示 {{ filteredIndustries().length }} 条；表格不再隐藏分页后只显示默认前 10 条。点击行业查看证据，或下钻到下一层。</div>
              <nz-table #industryTable [nzData]="filteredIndustries()" [nzShowPagination]="false" [nzFrontPagination]="false" nzSize="small" [nzScroll]="{ x: '1280px' }">
                <thead><tr><th nzLeft>行业</th><th>分层</th><th>综合</th><th>拥挤 / 贡献</th><th>估值极端度 / 贡献</th><th>20日收益</th><th>相对同层中位</th><th>成交占比</th><th>占比历史分位</th><th>成交放大</th><th>PE / 分位</th><th>PB / 分位</th><th>层级</th></tr></thead>
                <tbody>
                  @for (item of industryTable.data; track item.category_id) {
                    <tr class="selectable" (click)="selected = item">
                      <td nzLeft><span class="industry-name">{{ item.name }}</span><div class="muted">{{ item.index_code || item.code }}</div></td>
                      <td><nz-tag [nzColor]="scoreColorName(item.risk_score)">{{ scoreLevel(item.risk_score) }}</nz-tag></td>
                      <td class="score">{{ item.risk_score | number:'1.0-1' }}</td>
                      <td>{{ item.crowding_score | number:'1.0-1' }} / {{ item.crowding_contribution | number:'1.0-1' }} <div class="muted">有效权重 {{ item.crowding_weight | percent:'1.0-0' }}</div></td>
                      <td>{{ number(item.valuation_score) }} / {{ number(item.valuation_contribution) }} <div class="muted">{{ item.valuation_status === 'VALID' ? '有效权重 ' + percent(item.valuation_weight) : '估值缺失，不按0分' }}</div></td>
                      <td>{{ percent(item.return_20d) }}</td><td>{{ percent(item.relative_return_20d) }}</td><td>{{ percent(item.amount_share_5d) }}</td>
                      <td>{{ percentile(item.amount_share_percentile) }}</td><td>{{ multiple(item.amount_to_252d_median) }}</td>
                      <td>{{ number(item.pe) }} / {{ percentile(item.pe_percentile) }}</td><td>{{ number(item.pb) }} / {{ percentile(item.pb_percentile) }}</td>
                      <td>
                        @if (scopeLevel < 3) { <button nz-button nzSize="small" (click)="$event.stopPropagation(); drillDown(item)">查看{{ levelLabel(nextLevel()) }}</button> }
                        @else { <span class="muted">最细层级</span> }
                      </td>
                    </tr>
                  }
                </tbody>
              </nz-table>
            </nz-card>

            @if (selected; as item) {
              <nz-card class="section" nzSize="small" [nzTitle]="item.name + ' · 风险证据'">
                <div class="detail-grid">
                  <div class="evidence"><strong>相对强势与持续性</strong><div class="evidence-value">{{ percent(item.relative_return_20d) }}</div><div class="muted">20日相对当前同层中位；20日领涨持续率 {{ percent(item.leadership_persistence_20d) }}</div></div>
                  <div class="evidence"><strong>成交拥挤</strong><div class="evidence-value">{{ percentile(item.amount_share_percentile) }}</div><div class="muted">在当前同层范围内的5日成交占比历史分位；成交为252日中位 {{ multiple(item.amount_to_252d_median) }}</div></div>
                  <div class="evidence"><strong>估值极端度</strong><div class="evidence-value">{{ item.valuation_status === 'VALID' ? number(item.valuation_score) : '未知' }}</div><div class="muted">PE {{ number(item.pe) }} / {{ percentile(item.pe_percentile) }}；PB {{ number(item.pb) }} / {{ percentile(item.pb_percentile) }}。估值极端不等于必跌。</div></div>
                </div>
              </nz-card>
            }

            <nz-card class="section" nzSize="small" nzTitle="口径与血缘">
              <nz-descriptions [nzColumn]="2" nzSize="small">
                <nz-descriptions-item nzTitle="分类范围">{{ result.comparison_scope }}</nz-descriptions-item>
                <nz-descriptions-item nzTitle="分类层级">{{ levelLabel(result.level) }}</nz-descriptions-item>
                <nz-descriptions-item nzTitle="行业方法">{{ result.methodology_version }}</nz-descriptions-item>
                <nz-descriptions-item nzTitle="行业来源">{{ result.source_table }}</nz-descriptions-item>
                <nz-descriptions-item nzTitle="行业日期">{{ result.as_of_date }}</nz-descriptions-item>
                <nz-descriptions-item nzTitle="持久化">不落库，按需计算</nz-descriptions-item>
              </nz-descriptions>
            </nz-card>
          } @else {
            <nz-empty nzNotFoundContent="行业、估值或历史长度尚未通过质量门禁"></nz-empty>
          }
        }
      </nz-spin>

      <details class="model-notes">
        <summary>行业风险模型说明（展开后可复制给其他 AI 评审）</summary>
        <pre class="model-spec">{{ industryModelReviewText }}</pre>
      </details>
    </div>
  `,
})
export class IndustryRiskPageComponent implements OnInit {
  private readonly api = inject(RiskIntelligenceApiService);

  assessment: IndustryRiskAssessment | null = null;
  selected: IndustryRiskSignal | null = null;
  riskMapOptions: EChartsOption | null = null;
  loading = false;
  searching = false;
  hierarchyLoading = false;
  errorMessage = '';
  searchErrorMessage = '';
  asOfDate = '';
  keyword = '';
  hierarchyQuery = '';
  band: IndustryBand = 'ALL';
  scopeLevel: IndustryLevel = 1;
  scopeParentCode: string | null = null;
  scopeParentName = '';
  searchMatches: IndustryCategory[] = [];
  levelOneCategories: IndustryCategory[] = [];
  levelTwoCategories: IndustryCategory[] = [];
  levelThreeCategories: IndustryCategory[] = [];
  selectedLevelOneCode = '';
  selectedLevelTwoCode = '';
  selectedLevelThreeCode = '';
  pendingSelectedCode: string | null = null;
  readonly pageHelp = '本页只回答“结构风险集中在哪些行业、由拥挤还是估值驱动”。一级用于全市场行业总览，二、三级只在所选父级内相对比较；大盘共同风险留在大盘页。';
  readonly industryModelReviewText = `模型目标
- 识别行业结构中“强势、成交、估值过度集中”的脆弱性，作为风险复核优先级；不是行业涨跌概率或买卖排名。

分类与比较域
- 数据分类：AmazingData 申万行业（swhy），一级 31、二级 134、三级 346。
- 一级在全部一级行业之间比较；二、三级只在选中父行业下的同层兄弟行业之间比较，避免跨层级直接排名。
- 每个行业至少需要 253 条、且与同层多数行业对齐到共同交易日；缺失不会按低风险处理。

综合分数
- 行业综合风险 = 65% × 成交/领涨拥挤分 + 35% × 估值位置分。
- 高信号：综合分 >= 60；关注：40 <= 综合分 < 60；低信号：综合分 < 40。

拥挤分
- 30% 强势极端：20日收益在行业自身历史中的分位，并结合相对当前同层中位收益。
- 30% 成交份额极端：近5日成交额占当前同层总成交的份额，在该行业自身历史中的分位。
- 25% 成交放大：近5日平均成交额 / 近252日成交额中位数。
- 15% 领涨持续性：最近20个共同交易日中，行业日收益超过同层中位数的比例。

估值分
- 60% PE自身历史分位 + 40% PB自身历史分位；只使用正值和最多约1250条历史。
- PE或PB单项缺失时对可用项重新归一化；两项都缺失时估值为UNKNOWN，并从综合分分母移除，综合分由100%有效拥挤证据形成，绝不把缺失解释为低估值风险。
- 估值表示valuation extremeness，只能与拥挤、集中等结构共同解释，不能单独理解为泡沫或必跌。

行业到大盘的聚合
- 大盘行业拥挤 = 55% × Top3拥挤均值 + 25% × 成交HHI历史极端度 + 20% × 高拥挤行业比例。
- 大盘行业估值极端度 = 70% × Top5有效估值均值 + 30% × 高估值极端行业比例。
- 使用非线性Top-N与超阈值比例，目的是让局部行业极端能够进入大盘S，同时不允许行业业务警报直接改写大盘状态。

业务判定
- >=60：进入行业专项复核，检查组合暴露、估值位置和成交拥挤。
- 40–60：维持观察，等待拥挤、估值或价格破裂证据是否继续强化。
- 行业提示只存在于行业页，不能升级或改写大盘 L0/L1/L2/L3 状态。

限制
- 当前是规则严重度，不是概率模型；不预测突发新闻，也不产生交易或仓位建议。
- 二、三级分数是父级内相对分数，不能与一级分数直接横向比较。
- 父级下少于5个可比行业时，横截面相对位置稳定性较弱，页面会显式提示并要求优先复核原始分量。
- 当前结果按需计算、不持久化；规则需要继续接受跨周期和样本外验证。

版本
- methodology: swhy-hierarchical-structural-risk-v0.3.0
- source: ods.industry_daily
- access: PhoenixA production GET API through development Aegis; read only`;

  ngOnInit(): void {
    this.load();
    this.loadHierarchyRoots();
  }

  private loadHierarchyRoots(): void {
    this.hierarchyLoading = true;
    this.api.listIndustryCategories(1).subscribe({
      next: (items) => {
        this.levelOneCategories = items;
        this.hierarchyLoading = false;
      },
      error: (error: HttpErrorResponse) => {
        this.hierarchyLoading = false;
        this.searchErrorMessage = error.error?.detail || error.message || '行业层级目录暂不可用。';
      },
    });
  }

  selectLevelOne(code: string): void {
    this.selectedLevelTwoCode = '';
    this.selectedLevelThreeCode = '';
    this.levelTwoCategories = [];
    this.levelThreeCategories = [];
    if (!code) return;
    const category = this.levelOneCategories.find((item) => item.code === code);
    if (!category) return;
    this.pendingSelectedCode = category.code;
    this.scopeLevel = 1;
    this.scopeParentCode = null;
    this.scopeParentName = '';
    this.keyword = '';
    this.band = 'ALL';
    this.load();
    this.hierarchyLoading = true;
    this.api.listIndustryCategories(2, category.code).subscribe({
      next: (items) => {
        this.levelTwoCategories = items;
        this.hierarchyLoading = false;
      },
      error: (error: HttpErrorResponse) => {
        this.hierarchyLoading = false;
        this.searchErrorMessage = error.error?.detail || error.message || '二级行业目录暂不可用。';
      },
    });
  }

  selectLevelTwo(code: string): void {
    this.selectedLevelThreeCode = '';
    this.levelThreeCategories = [];
    if (!code) return;
    const parent = this.levelOneCategories.find((item) => item.code === this.selectedLevelOneCode);
    const category = this.levelTwoCategories.find((item) => item.code === code);
    if (!parent || !category) return;
    this.pendingSelectedCode = category.code;
    this.scopeLevel = 2;
    this.scopeParentCode = parent.code;
    this.scopeParentName = parent.name;
    this.keyword = '';
    this.band = 'ALL';
    this.load();
    this.hierarchyLoading = true;
    this.api.listIndustryCategories(3, category.code).subscribe({
      next: (items) => {
        this.levelThreeCategories = items;
        this.hierarchyLoading = false;
      },
      error: (error: HttpErrorResponse) => {
        this.hierarchyLoading = false;
        this.searchErrorMessage = error.error?.detail || error.message || '三级行业目录暂不可用。';
      },
    });
  }

  selectLevelThree(code: string): void {
    if (!code) return;
    const parent = this.levelTwoCategories.find((item) => item.code === this.selectedLevelTwoCode);
    const category = this.levelThreeCategories.find((item) => item.code === code);
    if (!parent || !category) return;
    this.pendingSelectedCode = category.code;
    this.scopeLevel = 3;
    this.scopeParentCode = parent.code;
    this.scopeParentName = parent.name;
    this.keyword = '';
    this.band = 'ALL';
    this.load();
  }

  load(): void {
    this.loading = true;
    this.errorMessage = '';
    this.api.getLatestIndustryAssessment(this.scopeLevel, this.scopeParentCode || undefined, this.asOfDate || undefined).subscribe({
      next: (assessment) => {
        this.assessment = assessment;
        const preferred = this.pendingSelectedCode ? assessment.signals.find((item) => item.code === this.pendingSelectedCode) : null;
        this.selected = preferred ?? assessment.signals[0] ?? null;
        this.pendingSelectedCode = null;
        this.buildRiskMap(assessment.signals);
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

  searchHierarchy(): void {
    const query = this.hierarchyQuery.trim();
    this.searchMatches = [];
    this.searchErrorMessage = '';
    if (query.length < 2) {
      this.searchErrorMessage = '请至少输入两个字符。';
      return;
    }
    this.searching = true;
    this.api.searchIndustryCategories(query).subscribe({
      next: (matches) => {
        this.searchMatches = matches;
        this.searching = false;
        if (!matches.length) this.searchErrorMessage = '没有匹配的申万行业分类。';
      },
      error: (error: HttpErrorResponse) => {
        this.searching = false;
        this.searchErrorMessage = error.error?.detail || error.message || '行业分类搜索暂不可用。';
      },
    });
  }

  openCategory(category: IndustryCategory): void {
    this.pendingSelectedCode = category.code;
    this.scopeLevel = category.level;
    this.scopeParentCode = category.level === 1 ? null : category.parent_code;
    this.scopeParentName = category.level === 1 ? '' : (category.parent_name || category.parent_code || '');
    this.keyword = '';
    this.band = 'ALL';
    this.load();
  }

  drillDown(item: IndustryRiskSignal): void {
    if (this.scopeLevel >= 3) return;
    this.scopeLevel = (this.scopeLevel + 1) as IndustryLevel;
    this.scopeParentCode = item.code;
    this.scopeParentName = item.name;
    this.pendingSelectedCode = null;
    this.keyword = '';
    this.band = 'ALL';
    this.load();
  }

  returnToLevelOne(): void {
    this.scopeLevel = 1;
    this.scopeParentCode = null;
    this.scopeParentName = '';
    this.pendingSelectedCode = null;
    this.keyword = '';
    this.band = 'ALL';
    this.load();
  }

  nextLevel(): IndustryLevel { return Math.min(3, this.scopeLevel + 1) as IndustryLevel; }
  levelLabel(level: number): string { return ({ 1: '一级', 2: '二级', 3: '三级' } as Record<number, string>)[level] ?? `${level}级`; }
  scopeTitle(): string { return this.scopeLevel === 1 ? '申万一级总览' : `${this.scopeParentName || this.scopeParentCode} · 申万${this.levelLabel(this.scopeLevel)}`; }

  filteredIndustries(): IndustryRiskSignal[] {
    const needle = this.keyword.trim().toLowerCase();
    return [...(this.assessment?.signals ?? [])]
      .filter((item) => !needle || `${item.name} ${item.code} ${item.index_code ?? ''}`.toLowerCase().includes(needle))
      .filter((item) => this.band === 'ALL'
        || (this.band === 'HIGH' && item.risk_score >= 60)
        || (this.band === 'WATCH' && item.risk_score >= 40 && item.risk_score < 60)
        || (this.band === 'LOW' && item.risk_score < 40))
      .sort((left, right) => right.risk_score - left.risk_score);
  }

  scoreLevel(score: number): string { return score >= 60 ? '高信号' : score >= 40 ? '关注' : '低信号'; }
  scoreColorName(score: number): string { return score >= 60 ? 'red' : score >= 40 ? 'gold' : 'green'; }
  percent(value: number | null): string { return value == null ? '—' : `${(value * 100).toFixed(1)}%`; }
  percentile(value: number | null): string { return value == null ? '—' : `${value.toFixed(1)}%`; }
  multiple(value: number | null): string { return value == null ? '—' : `${value.toFixed(2)}×`; }
  number(value: number | null): string { return value == null ? '—' : value.toFixed(2); }

  private buildRiskMap(items: IndustryRiskSignal[]): void {
    const plottable = items.filter((item) => item.valuation_score != null);
    this.riskMapOptions = plottable.length ? {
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
      yAxis: { type: 'value', name: '估值极端度', min: 0, max: 100 },
      visualMap: { min: 0, max: 100, dimension: 2, orient: 'horizontal', left: 'center', bottom: 0, text: ['综合风险高', '低'], inRange: { color: ['#52c41a', '#faad14', '#cf1322'] } },
      series: [{
        type: 'scatter',
        data: plottable.map((item) => [item.crowding_score, item.valuation_score, item.risk_score, item.name]),
        symbolSize: (value: unknown) => {
          const point = value as Array<number | string>;
          return 8 + Number(point[2]) * 0.22;
        },
        label: { show: true, position: 'top', formatter: (params: unknown) => String((params as { data?: Array<number | string> }).data?.[3] ?? ''), fontSize: 10 },
      }],
    } : null;
  }
}
