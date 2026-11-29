import {Component} from '@angular/core';
import {RouterOutlet, Routes} from '@angular/router';
import {HERMES_WORKBENCH_ROUTE} from './hermes-workbench.routes';

@Component({selector:'app-leto-shell',standalone:true,imports:[RouterOutlet],template:'<router-outlet></router-outlet>'})
export class LetoShellComponent {}

export const LETO_ROUTES: Routes = [{
  path:'',component:LetoShellComponent,data:{breadcrumb:'Leto',menuGroup:{title:'Leto',icon:'cloud'}},
  children:[
    {path:'',redirectTo:'runs',pathMatch:'full'},
    {path:'runs',loadComponent:()=>import('./leto.page').then(m=>m.LetoPage),data:{breadcrumb:'运行记录',view:'runs',menu:{label:'运行记录',order:1}}},
    HERMES_WORKBENCH_ROUTE,
    {path:'providers',loadComponent:()=>import('./providers.page').then(m=>m.ProvidersPage),data:{breadcrumb:'Provider 与密钥',menu:{label:'Provider 与密钥',order:2}}},
    {path:'models',loadComponent:()=>import('./leto.page').then(m=>m.LetoPage),data:{breadcrumb:'模型与容量',view:'models',menu:{label:'模型与容量',order:3}}},
    {path:'usage',loadComponent:()=>import('./leto.page').then(m=>m.LetoPage),data:{breadcrumb:'用量统计',view:'usage',menu:{label:'用量统计',order:4}}}
  ]
}];
