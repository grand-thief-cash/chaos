import { CommonModule } from '@angular/common';
import { Component, OnInit, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { NzAlertModule } from 'ng-zorro-antd/alert';
import { NzButtonModule } from 'ng-zorro-antd/button';
import { NzCardModule } from 'ng-zorro-antd/card';
import { NzSpinModule } from 'ng-zorro-antd/spin';
import { NzTabsModule } from 'ng-zorro-antd/tabs';
import { NzTagModule } from 'ng-zorro-antd/tag';

import {
  IndustryCardIndicator,
  IndustryCausalEvidenceStatus,
  IndustryIndicatorAvailability,
  IndustryIndicatorPhase,
  OpportunityChange,
  OpportunityChangeSummary,
  OpportunityDiscoveryApiService,
  OpportunityIndustryCard,
} from '../services/opportunity-discovery-api.service';

@Component({
  selector: 'app-industry-card-pilots-page',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    NzAlertModule,
    NzButtonModule,
    NzCardModule,
    NzSpinModule,
    NzTabsModule,
    NzTagModule,
  ],
  styles: [`
    .page { padding: 16px; }
    .intro { margin-bottom: 12px; }
    .toolbar { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }
    .field label { display: block; color: #777; font-size: 12px; margin-bottom: 4px; }
    .field input { width: 150px; }
    .thesis { margin: 8px 0 12px; padding: 10px 12px; border-left: 3px solid #1677ff; background: #f6faff; }
    .chain-wrap { margin: 0 0 12px; padding: 12px; border: 1px solid #d9e7ff; border-radius: 8px; background: #fbfdff; }
    .chain-title { display: flex; justify-content: space-between; gap: 12px; margin-bottom: 10px; font-weight: 650; }
    .chain-rule { color: #595959; font-size: 12px; font-weight: 400; }
    .causal-chain { display: flex; align-items: stretch; gap: 6px; overflow-x: auto; padding-bottom: 4px; }
    .chain-node { flex: 1 0 145px; min-width: 145px; padding: 9px; border: 1px solid #d9d9d9; border-top: 3px solid #389e0d; border-radius: 6px; background: #fff; }
    .chain-node.proxy { border-top-color: #d48806; }
    .chain-node.missing { border-top-color: #bfbfbf; background: #fafafa; }
    .chain-node-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 5px; margin-bottom: 5px; }
    .chain-stage { color: #8c8c8c; font-size: 10px; }
    .chain-node-title { font-weight: 650; font-size: 12px; }
    .chain-logic { color: #595959; font-size: 11px; line-height: 1.5; }
    .chain-arrow { display: flex; align-items: center; color: #91caff; font-size: 18px; }
    .capability { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; }
    .phase-grid { display: grid; grid-template-columns: repeat(3, minmax(260px, 1fr)); gap: 12px; align-items: start; }
    .phase-title { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; font-weight: 650; }
    .indicator { margin-bottom: 10px; border-left: 4px solid #d9d9d9; }
    .indicator.direct { border-left-color: #389e0d; }
    .indicator.proxy { border-left-color: #d48806; }
    .indicator.missing { border-left-color: #bfbfbf; background: #fafafa; }
    .indicator-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
    .indicator-name { font-weight: 650; }
    .description { color: #595959; font-size: 12px; margin: 7px 0; }
    .source { color: #8c8c8c; font-size: 11px; }
    .limitation { margin-top: 8px; padding: 6px 8px; border-radius: 4px; background: #fffbe6; color: #ad6800; font-size: 12px; }
    .next { margin-top: 8px; padding: 6px 8px; border-radius: 4px; background: #f5f5f5; color: #595959; font-size: 12px; }
    .summary-row { display: grid; grid-template-columns: minmax(80px, 1fr) auto auto; gap: 8px; align-items: baseline; padding: 5px 0; border-top: 1px dashed #eee; font-size: 12px; }
    .summary-row:first-child { margin-top: 7px; }
    .summary-code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; color: #595959; }
    .period { margin-top: 2px; color: #595959; font-size: 11px; }
    .period.stale { color: #cf1322; }
    .summary-value { font-weight: 650; font-variant-numeric: tabular-nums; }
    .change.up { color: #cf1322; }
    .change.down { color: #389e0d; }
    .change.flat { color: #1677ff; }
    .coverage { margin-top: 3px; color: #b0b0b0; font-size: 10px; }
    .empty-phase { padding: 20px 0; color: #aaa; text-align: center; }
    @media (max-width: 1100px) { .phase-grid { grid-template-columns: 1fr; } }
    @media (max-width: 760px) { .page { padding: 8px; } .field, .field input { width: 100%; } .summary-row { grid-template-columns: 1fr auto; } .summary-row .change { grid-column: 1 / -1; } }
  `],
  template: `
    <div class="page">
      <nz-alert
        class="intro"
        nzType="info"
        nzShowIcon
        nzMessage="行业卡片试点 · PCB / Memory"
        nzDescription="每张卡片固定八个研究问题，按领先、同步、滞后排列。绿色是直接数据，黄色是有限代理，灰色是当前缺口；本页不生成行业评分或买卖结论。"
      ></nz-alert>

      <div class="toolbar">
        <div class="field"><label>历史开始</label><input type="date" [(ngModel)]="startDate" /></div>
        <div class="field"><label>截至日期</label><input type="date" [(ngModel)]="endDate" /></div>
        <button nz-button nzType="primary" [nzLoading]="loading" (click)="loadCards()">刷新行业卡片</button>
      </div>

      @if (error) {
        <nz-alert nzType="error" nzShowIcon [nzMessage]="error" style="display:block; margin-bottom:12px;"></nz-alert>
      }

      <nz-spin [nzSpinning]="loading">
        <nz-tabset [(nzSelectedIndex)]="selectedIndex">
          @for (card of cards; track card.industry_code) {
            <nz-tab [nzTitle]="card.name"></nz-tab>
          }
        </nz-tabset>

        @if (activeCard(); as card) {
          <div class="thesis"><strong>本卡验证目标：</strong>{{ card.thesis }}</div>
          @if (card.causal_chain?.length) {
            <div class="chain-wrap">
              <div class="chain-title">
                <span>产业因果链（研究路径，不是自动结论）</span>
                <span class="chain-rule">{{ card.validation_rule }}</span>
              </div>
              <div class="causal-chain">
                @for (node of card.causal_chain; track node.stage; let last = $last) {
                  <div class="chain-node" [class.proxy]="node.evidence_status === 'proxy'" [class.missing]="node.evidence_status === 'missing'">
                    <div class="chain-node-head">
                      <div>
                        <div class="chain-stage">阶段 {{ node.stage }}</div>
                        <div class="chain-node-title">{{ node.title }}</div>
                      </div>
                      <nz-tag [nzColor]="causalStatusColor(node.evidence_status)">{{ causalStatusLabel(node.evidence_status) }}</nz-tag>
                    </div>
                    <div class="chain-logic">{{ node.logic }}</div>
                  </div>
                  @if (!last) { <div class="chain-arrow">→</div> }
                }
              </div>
            </div>
          }
          <div class="capability">
            <nz-tag nzColor="success">直接数据 {{ card.capability.direct }}</nz-tag>
            <nz-tag nzColor="warning">有限代理 {{ card.capability.proxy }}</nz-tag>
            <nz-tag>当前缺口 {{ card.capability.missing }}</nz-tag>
            <nz-tag nzColor="blue">合计 {{ card.indicator_count }} 个指标位</nz-tag>
          </div>

          <div class="phase-grid">
            @for (phase of phases; track phase.key) {
              <nz-card nzSize="small">
                <div class="phase-title">
                  <span>{{ phase.label }}</span>
                  <nz-tag>{{ indicatorsForPhase(card, phase.key).length }}</nz-tag>
                </div>
                @for (indicator of indicatorsForPhase(card, phase.key); track indicator.code) {
                  <nz-card nzSize="small" class="indicator" [class.direct]="indicator.availability === 'direct'" [class.proxy]="indicator.availability === 'proxy'" [class.missing]="indicator.availability === 'missing'">
                    <div class="indicator-head">
                      <div>
                        <div class="indicator-name">{{ indicator.name }}</div>
                        <div class="source">{{ indicator.source }} · {{ indicator.code }}</div>
                      </div>
                      <nz-tag [nzColor]="availabilityColor(indicator.availability)">{{ availabilityLabel(indicator.availability) }}</nz-tag>
                    </div>
                    <div class="description">{{ indicator.description }}</div>

                    @for (summary of indicator.summaries; track summary.identity_id + ':' + summary.source) {
                      <div class="summary-row">
                        <div>
                          <div class="summary-code">{{ summary.code }} · {{ sourceLabel(summary.source) }}</div>
                          <div class="period" [class.stale]="isStale(summary)">{{ periodDescription(summary) }}</div>
                          <div class="coverage">历史覆盖 {{ summary.coverage.first_date || '-' }} → {{ summary.coverage.latest_date || '-' }} · {{ summary.coverage.row_count }} 期</div>
                        </div>
                        <span class="summary-value">{{ formatLatest(summary) }}</span>
                        <span class="change" [class]="'change ' + changeDirection(indicator, summary)">{{ formatPreferredChange(indicator, summary) }}</span>
                      </div>
                    }

                    @if (indicator.runtime_status === 'empty') {
                      <div class="next">身份已接入，但所选日期内没有数据。</div>
                    } @else if (indicator.runtime_status === 'stale') {
                      <div class="limitation">已有历史数据，但全部超过允许的新鲜度窗口。</div>
                    } @else if (indicator.runtime_status === 'error') {
                      <div class="next">读取失败：{{ indicator.runtime_error }}</div>
                    }
                    @if (indicator.limitation) { <div class="limitation"><strong>限制：</strong>{{ indicator.limitation }}</div> }
                    @if (indicator.next_action) { <div class="next"><strong>补数方向：</strong>{{ indicator.next_action }}</div> }
                  </nz-card>
                } @empty {
                  <div class="empty-phase">本阶段暂无指标位</div>
                }
              </nz-card>
            }
          </div>
        }
      </nz-spin>
    </div>
  `,
})
export class IndustryCardPilotsPageComponent implements OnInit {
  private readonly api = inject(OpportunityDiscoveryApiService);

  readonly phases: Array<{ key: IndustryIndicatorPhase; label: string }> = [
    { key: 'leading', label: '领先指标' },
    { key: 'coincident', label: '同步指标' },
    { key: 'lagging', label: '滞后确认' },
  ];
  startDate = '2015-01-01';
  endDate = new Date().toISOString().slice(0, 10);
  cards: OpportunityIndustryCard[] = [];
  selectedIndex = 0;
  loading = true;
  error = '';

  ngOnInit(): void { this.loadCards(); }

  loadCards(): void {
    this.loading = true;
    this.error = '';
    this.api.queryIndustryCards(this.startDate, this.endDate).subscribe({
      next: payload => {
        this.cards = payload.data?.cards || [];
        this.selectedIndex = Math.min(this.selectedIndex, Math.max(0, this.cards.length - 1));
        this.loading = false;
      },
      error: (err: any) => {
        this.loading = false;
        this.error = `读取行业卡片失败：${err?.message || err}`;
      },
    });
  }

  activeCard(): OpportunityIndustryCard | undefined { return this.cards[this.selectedIndex]; }

  indicatorsForPhase(card: OpportunityIndustryCard, phase: IndustryIndicatorPhase): IndustryCardIndicator[] {
    return card.indicators.filter(item => item.phase === phase);
  }

  availabilityLabel(value: IndustryIndicatorAvailability): string {
    return ({ direct: '直接数据', proxy: '有限代理', missing: '缺失' } as const)[value];
  }

  availabilityColor(value: IndustryIndicatorAvailability): string {
    return ({ direct: 'success', proxy: 'warning', missing: 'default' } as const)[value];
  }

  causalStatusLabel(value: IndustryCausalEvidenceStatus): string {
    return ({ observed: '可观察', proxy: '仅代理', missing: '缺口' } as const)[value];
  }

  causalStatusColor(value: IndustryCausalEvidenceStatus): string {
    return ({ observed: 'success', proxy: 'warning', missing: 'default' } as const)[value];
  }

  preferredChange(indicator: { preferred_period?: 'previous' | '1m' | '3m' | '12m' }, summary: OpportunityChangeSummary): OpportunityChange | null {
    const period = indicator.preferred_period || '3m';
    return summary.changes?.[period] || null;
  }

  changeDirection(indicator: { preferred_period?: 'previous' | '1m' | '3m' | '12m' }, summary: OpportunityChangeSummary): string {
    return this.preferredChange(indicator, summary)?.direction || 'flat';
  }

  formatPreferredChange(indicator: { preferred_period?: 'previous' | '1m' | '3m' | '12m' }, summary: OpportunityChangeSummary): string {
    const period = indicator.preferred_period || '3m';
    const change = this.preferredChange(indicator, summary);
    const label = summary.domain === 'capex' && period === '12m' ? '同比' : period;
    if (!change) return summary.domain === 'capex' ? `${label} 无可对齐期间` : `${label} -`;
    if (summary.change_type === 'percentage_point') {
      return `${label} ${this.signed(change.absolute_change, 2)} pp`;
    }
    return `${label} ${change.percent_change === null ? '-' : `${this.signed(change.percent_change, 2)}%`}`;
  }

  formatLatest(summary: OpportunityChangeSummary): string {
    const value = Number(summary.latest?.value);
    if (!Number.isFinite(value)) return '-';
    if (summary.unit === 'USD') {
      const absolute = Math.abs(value);
      if (absolute >= 1_000_000_000) return `$${(value / 1_000_000_000).toLocaleString('zh-CN', { maximumFractionDigits: 3 })}B`;
      if (absolute >= 1_000_000) return `$${(value / 1_000_000).toLocaleString('zh-CN', { maximumFractionDigits: 1 })}M`;
    }
    const digits = Math.abs(value) >= 1_000_000 ? 0 : 2;
    return `${value.toLocaleString('zh-CN', { maximumFractionDigits: digits })} ${this.unitLabel(summary.unit)}`.trim();
  }

  periodDescription(summary: OpportunityChangeSummary): string {
    if (summary.domain !== 'capex') {
      return `最新观测 ${summary.coverage.latest_date || '-'}`;
    }
    const latest = summary.latest;
    if (!latest) return '无标准财年累计数据';
    const fiscal = latest.fiscal_year && latest.fiscal_period
      ? `FY${latest.fiscal_year} ${latest.fiscal_period}`
      : latest.fiscal_period || '';
    const range = latest.start && latest.end ? `${latest.start} → ${latest.end}` : latest.date;
    const stale = this.isStale(summary) ? ' · 已过期' : '';
    const label = [fiscal, latest.period_label].filter(Boolean).join(' · ') || '财年累计';
    return `${label} · ${range}${stale}`;
  }

  isStale(summary: OpportunityChangeSummary): boolean {
    return summary.coverage.freshness_status === 'stale';
  }

  sourceLabel(source: string): string {
    return ({
      akshare: 'AKShare',
      fred: 'FRED',
      sec: 'SEC',
      sina_akshare: 'Sina / AKShare',
    } as Record<string, string>)[source] || source;
  }

  unitLabel(unit: string): string {
    return unit || '';
  }

  private signed(value: number, digits: number): string {
    return `${value >= 0 ? '+' : ''}${value.toLocaleString('zh-CN', { maximumFractionDigits: digits })}`;
  }
}
