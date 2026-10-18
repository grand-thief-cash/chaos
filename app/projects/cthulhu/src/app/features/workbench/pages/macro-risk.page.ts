import { Component } from '@angular/core';
import { CommonModule } from '@angular/common';
import { LegacyMacroRiskPanelComponent } from './legacy-macro-risk.panel';
import { USMarketRiskPanelComponent } from './us-market-risk.panel';

@Component({
  selector: 'app-macro-risk-page', standalone: true,
  imports: [CommonModule, LegacyMacroRiskPanelComponent, USMarketRiskPanelComponent],
  template: `
    <section class="risk-workspace">
      <nav class="views" aria-label="风险监控视图">
        <button type="button" [class.selected]="view==='macro'" [attr.aria-pressed]="view==='macro'" (click)="view='macro'">宏观变化</button>
        <button type="button" [class.selected]="view==='market'" [attr.aria-pressed]="view==='market'" (click)="view='market'">美股风险与事件</button>
        <button type="button" [class.selected]="view==='legacy'" [attr.aria-pressed]="view==='legacy'" (click)="view='legacy'">原宏观监控</button>
      </nav>
      <app-us-market-risk-panel *ngIf="view==='macro'" [macroOnly]="true"></app-us-market-risk-panel>
      <app-us-market-risk-panel *ngIf="view==='market'"></app-us-market-risk-panel>
      <app-legacy-macro-risk-panel *ngIf="view==='legacy'"></app-legacy-macro-risk-panel>
    </section>`,
  styles: [`.risk-workspace{background:#f5f7fa;min-height:100%}.views{display:flex;gap:8px;padding:16px 20px 0;flex-wrap:wrap}.views button{border:1px solid #d8dee9;background:#fff;padding:8px 15px;border-radius:6px;cursor:pointer;color:#475467}.views button.selected{border-color:#1677ff;color:#0958d9;background:#edf5ff;font-weight:600}.views button:focus-visible{outline:2px solid #1677ff;outline-offset:2px}`],
})
export class MacroRiskPageComponent { view: 'macro'|'market'|'legacy' = 'macro'; }
