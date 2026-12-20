import { MacroRiskPageComponent } from './pages/macro-risk.page';
import { Routes } from '@angular/router';
import { WorkbenchShellComponent } from './pages/workbench-shell.component';
import { MarketDataPageComponent } from './pages/market-data.page';
import { TTradingPageComponent } from './pages/t-trading.page';
import { ValuationMatrixPageComponent } from './pages/valuation-matrix.page';
import { FeaturePlatformShellComponent } from '../feature-platform/pages/feature-platform-shell.component';
import { FEATURE_PLATFORM_ROUTES } from '../feature-platform/feature-platform.routes';
import { OpportunityDiscoveryShellComponent } from './pages/opportunity-discovery-shell.component';
import { OpportunityDiscoveryPageComponent } from './pages/opportunity-discovery.page';
import { IndustryScanPoolPageComponent } from './pages/industry-scan-pool.page';
import { IndustryCardPilotsPageComponent } from './pages/industry-card-pilots.page';
import { RiskIntelligenceShellComponent } from './pages/risk-intelligence-shell.component';
import { DomesticMarketRiskPageComponent } from './pages/domestic-market-risk.page';
import { IndustryRiskPageComponent } from './pages/industry-risk.page';
import { SecurityRiskPageComponent } from './pages/security-risk.page';

export const WORKBENCH_ROUTES: Routes = [
  {
    path: '',
    component: WorkbenchShellComponent,
    data: {
      breadcrumb: 'Workbench',
      menuGroup: { title: 'Workbench', icon: 'line-chart' },
    },
    children: [
      { path: '', redirectTo: 'market-data', pathMatch: 'full' },
      {
        path: 'market-data',
        component: MarketDataPageComponent,
        data: { breadcrumb: 'Market Data', menu: { label: 'Market Data', order: 1 } },
      },
      {
        path: 'features',
        component: FeaturePlatformShellComponent,
        data: { breadcrumb: 'Feature Platform', menu: { label: 'Feature Platform', order: 4 } },
        children: FEATURE_PLATFORM_ROUTES,
      },
      {
        path: 't-trading',
        component: TTradingPageComponent,
        data: { breadcrumb: '做 T Review', menu: { label: '做 T Review', order: 2 } },
      },
      {
        path: 'valuation-matrix',
        component: ValuationMatrixPageComponent,
        data: { breadcrumb: '估值矩阵', menu: { label: '估值矩阵', order: 3 } },
      },
      {
        path: 'opportunity-discovery',
        component: OpportunityDiscoveryShellComponent,
        data: {
          breadcrumb: 'Opportunity Discovery',
          menu: { label: 'Opportunity Discovery', order: 5 },
        },
        children: [
          { path: '', redirectTo: 'raw-data', pathMatch: 'full' },
          {
            path: 'raw-data',
            component: OpportunityDiscoveryPageComponent,
            data: {
              breadcrumb: '一期原始数据',
              menu: { label: '一期 · 原始数据', order: 1 },
            },
          },
          {
            path: 'industry-pool',
            component: IndustryScanPoolPageComponent,
            data: {
              breadcrumb: '五类行业扫描池',
              menu: { label: '五类行业扫描池', order: 2 },
            },
          },
          {
            path: 'industry-cards',
            component: IndustryCardPilotsPageComponent,
            data: {
              breadcrumb: '行业卡片试点',
              menu: { label: '行业卡片试点', order: 3 },
            },
          },
        ],
      },
      {
        path: 'us-market',
        loadComponent: () => import('./pages/us-market/us-market.page').then(m => m.USMarketPage),
        data: { breadcrumb: '美股研判', menu: { label: '美股研判', order: 7 } },
      },
      {
        path: 'risk',
        component: RiskIntelligenceShellComponent,
        data: {
          breadcrumb: '风险智能',
          menu: { label: '风险智能', order: 6 },
        },
        children: [
          { path: '', redirectTo: 'market', pathMatch: 'full' },
          {
            path: 'market',
            component: DomesticMarketRiskPageComponent,
            data: {
              breadcrumb: '大盘风险',
              menu: { label: '大盘', order: 1 },
            },
          },
          {
            path: 'industry',
            component: IndustryRiskPageComponent,
            data: {
              breadcrumb: '行业风险',
              menu: { label: '行业', order: 2 },
            },
          },
          {
            path: 'security',
            component: SecurityRiskPageComponent,
            data: {
              breadcrumb: '个股风险',
              menu: { label: '个股', order: 3 },
            },
          },
          { path: 'macro', component: MacroRiskPageComponent, data: { breadcrumb: '宏观风险', menu: { label: '宏观风险', order: 4 } } },
          { path: 'domestic-market', redirectTo: 'market', pathMatch: 'full' },
        ],
      },
    ],
  },
];
