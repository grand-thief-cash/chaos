import {Component} from '@angular/core';
import {Route} from '@angular/router';

export type HermesView = 'chat' | 'models' | 'runtime' | 'plugins' | 'skills' | 'strata' | 'runs' | 'storage' | 'research';

@Component({selector: 'app-hermes-section-route', standalone: true, template: ''})
export class HermesSectionRoute {}

function section(path: string, label: string, hermesView: HermesView, order: number): Route {
  return {path, component: HermesSectionRoute, data: {breadcrumb: label, menu: {label, order}, hermesView}};
}

export const HERMES_WORKBENCH_ROUTE: Route = {
  path: 'agent',
  loadComponent: () => import('./hermes-workbench.page').then(module => module.HermesWorkbenchPage),
  data: {breadcrumb: 'Hermes Agent', menu: {label: 'Hermes Agent', order: 5}},
  children: [
    {path: '', redirectTo: 'chat', pathMatch: 'full'},
    section('chat', '会话', 'chat', 1),
    section('research', '周报调试', 'research', 4),
    {
      path: 'config',
      data: {breadcrumb: '配置', menu: {label: '配置', order: 2}},
      children: [
        {path: '', redirectTo: 'models', pathMatch: 'full'},
        section('models', '模型连接', 'models', 1),
        section('runtime', '运行设置', 'runtime', 2),
      ],
    },
    {
      path: 'manage',
      data: {breadcrumb: '管理', menu: {label: '管理', order: 3}},
      children: [
        {path: '', redirectTo: 'plugins', pathMatch: 'full'},
        section('plugins', '插件', 'plugins', 1),
        section('skills', 'Skills', 'skills', 2),
        section('strata', '170 模型服务', 'strata', 3),
        section('runs', '单次任务', 'runs', 4),
        section('storage', '临时文件', 'storage', 5),
      ],
    },
  ],
};
