import { TestBed } from '@angular/core/testing';
import { USRiskDashboardComponent } from './us-risk-dashboard.component';
import { USRiskApiService } from '../services/us-risk-api.service';
describe('Pressure history chart meaning',()=>{
 it('keeps unknown gaps and shows transitions without inventing numerical scores',()=>{
  TestBed.configureTestingModule({imports:[USRiskDashboardComponent],providers:[{provide:USRiskApiService,useValue:{}}]});
  const fixture=TestBed.createComponent(USRiskDashboardComponent),c=fixture.componentInstance;
  const asset=(degree:number,drawdown_pct:number)=>({level:'HIGH',degree,drawdown_pct,source_session:'2026-11-05',state_id:'x'});
  c.history={as_of:'',days:30,basis:'ACTUAL_AS_OF_CHECKPOINTS',points:[
   {date:'2026-11-02',as_of:'',degree:2,assets:{SPX:asset(2,-2)}},
   {date:'2026-11-03',as_of:'',degree:null,assets:{}},
   {date:'2026-11-04',as_of:'',degree:3,assets:{SPX:asset(3,-8)}},
   {date:'2026-11-05',as_of:'',degree:0,assets:{SPX:asset(0,0)}}]};
  c.chooseMode('level');let series=c.historyChart!.series as any[];
  expect(series[0].data).toEqual([2,null,3,0]);expect(series[0].step).toBe('end');
  expect(series[0].markPoint.data[0].name).toBe('解除');
  c.chooseMode('drawdown');series=c.historyChart!.series as any[];
  expect(series[0].name).toBe('标普');expect(series[0].data).toEqual([2,null,8,0]);
  fixture.destroy();
 });
});
