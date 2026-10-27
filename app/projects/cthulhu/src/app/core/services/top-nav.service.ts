import {Injectable} from '@angular/core';
import {environment} from '../../../environments/environment';

export interface TopNavItem { key: string; label: string; icon: string; path: string; }

@Injectable({ providedIn: 'root' })
export class TopNavService {
  private readonly items: TopNavItem[] = [
    { key: 'cronjobs', label: 'Cron Jobs', icon: 'user', path: '/cronjobs' },
    { key: 'artemis', label: 'Artemis', icon: 'bars', path: '/artemis' },
    { key: 'agent-research', label: '周期研究', icon: 'bars', path: '/agent-research' },
    { key: 'workbench', label: 'Workbench', icon: 'line-chart', path: '/workbench' },
    { key: 'atlas', label: 'Atlas', icon: 'deployment-unit', path: '/atlas' },
    { key: 'phoenixa', label: 'PhoenixA', icon: 'database', path: '/phoenixa' },
    { key: 'bi', label: 'BI', icon: 'line-chart', path: '/bi' }
  ];
  getItems(): ReadonlyArray<TopNavItem> {
    return environment.letoEnabled
      ? [...this.items, {key:'leto',label:'Leto',icon:'cloud',path:'/leto'}]
      : this.items;
  }
}
