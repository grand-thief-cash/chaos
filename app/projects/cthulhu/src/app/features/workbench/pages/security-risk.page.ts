import { Component } from '@angular/core';
import { NzAlertModule } from 'ng-zorro-antd/alert';
import { NzCardModule } from 'ng-zorro-antd/card';
import { NzTagModule } from 'ng-zorro-antd/tag';
import { NzToolTipModule } from 'ng-zorro-antd/tooltip';

@Component({
  selector: 'app-security-risk-page',
  standalone: true,
  imports: [NzAlertModule, NzCardModule, NzTagModule, NzToolTipModule],
  styles: [`
    .page { padding: 18px; min-height: 100%; background: #f5f7fa; }
    h2 { margin: 0 0 4px; font-size: 22px; }
    .muted { color: #6b7280; font-size: 12px; }
    .help { display: inline-flex; align-items: center; justify-content: center; width: 16px; height: 16px; border: 1px solid #91a0b5; border-radius: 50%; color: #526176; font-size: 11px; font-weight: 700; cursor: help; }
    .section { margin-top: 12px; }
    .layers { display: grid; grid-template-columns: repeat(3, minmax(210px, 1fr)); gap: 12px; margin-top: 12px; }
    .layer-title { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px; font-weight: 650; }
    .gate { margin: 7px 0; padding: 8px 10px; border-radius: 6px; background: #fafbfc; color: #526176; font-size: 12px; }
    @media (max-width: 900px) { .page { padding: 10px; } .layers { grid-template-columns: 1fr; } }
  `],
  template: `
    <div class="page">
      <h2>A 股个股风险 <span class="help" nz-tooltip [nzTooltipTitle]="pageHelp" tabindex="0">?</span></h2>
      <div class="muted">独立主体入口已建立；在个股方法和数据门禁通过前不展示伪造分数</div>

      <nz-alert nzCloseable
        class="section"
        nzType="info"
        nzShowIcon
        nzMessage="个股风险计算暂未开放"
        nzDescription="当前完成的是大盘结构风险和行业结构风险。个股页不会把大盘或行业分数复制到每只股票，也不会把已有估值页面包装成个股综合风险。"
      ></nz-alert>

      <div class="layers">
        <nz-card nzSize="small">
          <div class="layer-title"><span>市场共同风险</span><nz-tag nzColor="green">已有输入</nz-tag></div>
          <div class="muted">继承大盘结构脆弱度与破裂环境，但只作为公共背景，不能重复计分。</div>
        </nz-card>
        <nz-card nzSize="small">
          <div class="layer-title"><span>行业共同风险</span><nz-tag nzColor="gold">待归因</nz-tag></div>
          <div class="muted">需要稳定的个股—行业身份及历史成分关系，才能把行业风险投影到正确时点。</div>
        </nz-card>
        <nz-card nzSize="small">
          <div class="layer-title"><span>公司特有风险</span><nz-tag nzColor="orange">待实现</nz-tag></div>
          <div class="muted">价格、流动性、估值、财务质量、业绩变化与公司行为必须形成独立证据。</div>
        </nz-card>
      </div>

      <nz-card class="section" nzSize="small" nzTitle="开放前门禁">
        <div class="gate">1. 使用稳定 security_id，且上交所、深交所证券身份与复权行情连续。</div>
        <div class="gate">2. 行业归属能够按历史时点重建，禁止使用今天的行业分类回填过去。</div>
        <div class="gate">3. 估值必须同时相对公司自身历史与可比行业判断，金融行业使用独立适用域。</div>
        <div class="gate">4. 市场、行业、公司三层风险可解释相加，但同一价格或成交证据不得重复计分。</div>
        <div class="gate">5. 先做样本外风险识别验证；未通过前不输出概率、买卖建议或仓位。</div>
      </nz-card>
    </div>
  `,
})
export class SecurityRiskPageComponent {
  readonly pageHelp = '个股风险应回答风险来自市场、行业还是公司自身。当前只建立独立页面边界，不提前实现文档 Phase 6 的综合模型。';
}
