import { CommonModule } from '@angular/common';
import { Component } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { NzAlertModule } from 'ng-zorro-antd/alert';
import { NzCardModule } from 'ng-zorro-antd/card';
import { NzInputModule } from 'ng-zorro-antd/input';
import { NzTagModule } from 'ng-zorro-antd/tag';

import {
  INDUSTRY_SCAN_GROUPS,
  IndustryScanGroup,
  IndustryScanNode,
} from './industry-scan-taxonomy';

@Component({
  selector: 'app-industry-scan-pool-page',
  standalone: true,
  imports: [CommonModule, FormsModule, NzAlertModule, NzCardModule, NzInputModule, NzTagModule],
  styles: [`
    .page { padding: 16px; }
    .intro { margin-bottom: 12px; }
    .toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin: 14px 0; }
    .toolbar h2 { margin: 0; font-size: 20px; }
    .toolbar input { width: 320px; }
    .board-scroll { overflow-x: auto; padding-bottom: 8px; }
    .board { display: grid; grid-template-columns: repeat(5, minmax(245px, 1fr)); gap: 12px; min-width: 1285px; align-items: start; }
    .column { border-top: 4px solid var(--accent); }
    .column-head { min-height: 94px; }
    .group-code { display: inline-flex; width: 24px; height: 24px; align-items: center; justify-content: center; margin-right: 6px; border-radius: 50%; color: white; background: var(--accent); }
    .group-name { font-weight: 650; font-size: 16px; }
    .group-description { color: #777; font-size: 12px; margin: 8px 0 0; }
    .industry { border: 1px solid #f0f0f0; border-left: 3px solid var(--accent); border-radius: 5px; padding: 9px; margin-top: 9px; background: #fff; }
    .industry-name { font-weight: 600; }
    .cross-tags { margin-top: 5px; }
    .level-two { margin-top: 7px; padding-top: 6px; border-top: 1px dashed #eee; }
    .level-two-name { color: #444; font-size: 13px; margin-bottom: 4px; }
    .leaf-list { display: flex; flex-wrap: wrap; gap: 4px; }
    .leaf { padding: 2px 6px; border-radius: 3px; background: #f5f5f5; color: #595959; font-size: 12px; }
    .empty { color: #999; text-align: center; padding: 30px 0; }
    @media (max-width: 760px) { .page { padding: 8px; } .toolbar { align-items: stretch; flex-direction: column; } .toolbar input { width: 100%; } }
  `],
  template: `
    <div class="page">
      <nz-alert
        class="intro"
        nzType="info"
        nzShowIcon
        nzMessage="五类行业扫描池"
        nzDescription="这是投资研究分组，不是官方行业标准。每个行业只设一个主归属；跨周期、科技、制造或政策属性用标签表达。层级为五类 → 一级行业 → 二/三级细分。"
      ></nz-alert>

      <div class="toolbar">
        <div>
          <h2>Opportunity Discovery · Industry Universe</h2>
          <span class="group-description">{{ totalPrimaryIndustries() }} 个一级行业，{{ totalLeafIndustries() }} 个可扫描细分</span>
        </div>
        <input nz-input placeholder="搜索行业或细分，例如 PCB、猪、机器人" [(ngModel)]="keyword" />
      </div>

      <div class="board-scroll">
        <div class="board">
          @for (group of groups; track group.id) {
            <nz-card class="column" nzSize="small" [style.--accent]="group.color">
              <div class="column-head">
                <div><span class="group-code">{{ group.code }}</span><span class="group-name">{{ group.name }}</span></div>
                <p class="group-description">{{ group.description }}</p>
                <nz-tag [nzColor]="group.color">{{ filteredIndustries(group).length }} 个一级行业</nz-tag>
              </div>

              @for (industry of filteredIndustries(group); track industry.name) {
                <div class="industry">
                  <div class="industry-name">{{ industry.name }}</div>
                  @if (industry.crossTags?.length) {
                    <div class="cross-tags">
                      @for (tag of industry.crossTags; track tag) { <nz-tag>{{ tag }}</nz-tag> }
                    </div>
                  }
                  @for (child of industry.children || []; track child.name) {
                    <div class="level-two">
                      <div class="level-two-name">{{ child.name }}</div>
                      @if (child.children?.length) {
                        <div class="leaf-list">
                          @for (leaf of child.children; track leaf.name) { <span class="leaf">{{ leaf.name }}</span> }
                        </div>
                      }
                    </div>
                  }
                </div>
              } @empty {
                <div class="empty">本列无匹配行业</div>
              }
            </nz-card>
          }
        </div>
      </div>
    </div>
  `,
})
export class IndustryScanPoolPageComponent {
  readonly groups = INDUSTRY_SCAN_GROUPS;
  keyword = '';

  filteredIndustries(group: IndustryScanGroup): IndustryScanNode[] {
    const keyword = this.keyword.trim().toLowerCase();
    if (!keyword) return group.industries;
    return group.industries.filter(industry => this.nodeMatches(industry, keyword));
  }

  totalPrimaryIndustries(): number {
    return this.groups.reduce((total, group) => total + group.industries.length, 0);
  }

  totalLeafIndustries(): number {
    return this.groups.reduce(
      (total, group) => total + group.industries.reduce((sum, item) => sum + this.leafCount(item), 0),
      0,
    );
  }

  private nodeMatches(node: IndustryScanNode, keyword: string): boolean {
    return node.name.toLowerCase().includes(keyword)
      || (node.crossTags || []).some(tag => tag.toLowerCase().includes(keyword))
      || (node.children || []).some(child => this.nodeMatches(child, keyword));
  }

  private leafCount(node: IndustryScanNode): number {
    if (!node.children?.length) return 1;
    return node.children.reduce((total, child) => total + this.leafCount(child), 0);
  }
}
