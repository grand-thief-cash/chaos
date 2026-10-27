import {Component} from '@angular/core';
import {RouterOutlet, Routes} from '@angular/router';

@Component({selector: 'app-agent-research-shell', standalone: true, imports: [RouterOutlet], template: '<router-outlet></router-outlet>'})
export class AgentResearchShellComponent {}

export const AGENT_RESEARCH_ROUTES: Routes = [{
  path: '', component: AgentResearchShellComponent,
  data: {breadcrumb: '周期研究', menuGroup: {title: '周期研究', icon: 'bars'}},
  children: [
    {path: '', redirectTo: 'weekly', pathMatch: 'full'},
    {path: 'weekly', loadComponent: () => import('./agent-research.page').then(module => module.AgentResearchPage),
      data: {breadcrumb: '周度报告', menu: {label: '周度报告', order: 1}}}
  ]
}];
