import {provideHttpClient} from '@angular/common/http';
import {HttpTestingController,provideHttpClientTesting} from '@angular/common/http/testing';
import {TestBed} from '@angular/core/testing';
import {USAnnual} from './us-annual';

describe('Annual US comparisons',()=>{
  function setup(){
    TestBed.configureTestingModule({imports:[USAnnual],providers:[provideHttpClient(),provideHttpClientTesting()]});
    const view=TestBed.createComponent(USAnnual);
    return {view,c:view.componentInstance,http:TestBed.inject(HttpTestingController)};
  }
  it('does not show a prior year while switching and distinguishes no denominator',()=>{
    const {c,http}=setup();
    c.load('2025');
    const prior=http.expectOne(r=>r.params.get('year')==='2025');
    c.load('2026');
    expect(prior.cancelled).toBeTrue();
    http.expectOne(r=>r.params.get('year')==='2026').flush({enabled:false});
    expect(c.score(0,0)).toBe('无样本');
    expect(c.pct(undefined)).toBe('—');
    expect(c.pct(0)).toBe('0.00%');
  });
  it('does not combine cost scenarios in defense',()=>{
    const {c}=setup();
    c.bp=10;
    expect(c.pathCost({kind:'DEFENSE',rules:'a',status:'PENDING',snapshot:'hash',start:'2026-10-09'})).toBeUndefined();
  });
  it('keeps missing risk estimates blank even when raw returns exist',()=>{
    const {view,c,http}=setup();
    c.load();
    http.expectOne(r=>r.url.endsWith('annual')).flush({enabled:true,years:[2026],year:2026,coverage:{},
      groups:[],warnings:[],credit:{missing:{},segments:[]},experiments:[],paths:[
        {kind:'TREND',status:'MATURE',costs:[{bp:5,net:8,risk_excess:1}],risk:{trend:.5,ma:1,annual:10}},
        {kind:'TREND',status:'MATURE',costs:[{bp:5,net:5}]}]});
    view.detectChanges();
    const text=view.nativeElement.querySelector('.additional').textContent;
    expect(text).toContain('事前等风险净差 1.00%');
    expect(text).toContain('等风险净差留空');
  });
  it('filters independent signals and binds cost to one arm',()=>{
    const {view,c,http}=setup();
    c.load();
    http.expectOne(r=>r.url.endsWith('annual')).flush({enabled:true,years:[2026],year:2026,coverage:{OK:2},
      groups:[],warnings:[],credit:{missing:{REVIEW:2},segments:[{studies:[{bp:20,paths:{
        B:{nav:1,difference:0,max_drawdown_pct:0,excluded_days:1,blocks:[{
          before:{5:{start:'2026-01-05',change:3,adverse:-5},20:null},windows:{5:{status:'MATURE',missed:2}}}]}
      }}]}]},experiments:[
        {symbol:'A',etf:'WATCH',strategy:'PULLBACK',status:'PENDING',remaining:10},
        {symbol:'B',etf:'MET',strategy:'BREAKOUT',status:'MATURE',costs:[{bp:5,net:2},{bp:20,net:1}]}]});
    c.etfOnly=true;c.bp=20;view.detectChanges();
    expect(c.experiments.length).toBe(1);
    expect(view.nativeElement.querySelector('.experiments article').textContent).toContain('1.00%');
    const text=view.nativeElement.querySelector('.matched').textContent;
    expect(text).toContain('系统事件审核 2 日');
    expect(text).toContain('至信号收盘');
    expect(text).toContain('同段历史不足');
    expect(text).toContain('假设入场后');
  });
});
