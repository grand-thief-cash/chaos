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
  it('filters independent signals and binds cost to one arm',()=>{
    const {view,c,http}=setup();
    c.load();
    http.expectOne(r=>r.url.endsWith('annual')).flush({enabled:true,years:[2026],year:2026,coverage:{OK:2},
      groups:[],warnings:[],credit:{missing:{REVIEW:2},segments:[]},experiments:[
        {symbol:'A',etf:'WATCH',strategy:'PULLBACK',status:'PENDING',remaining:10},
        {symbol:'B',etf:'MET',strategy:'BREAKOUT',status:'MATURE',costs:[{bp:5,net:2},{bp:20,net:1}]}]});
    c.etfOnly=true;c.bp=20;view.detectChanges();
    expect(c.experiments.length).toBe(1);
    expect(view.nativeElement.querySelector('.experiments article').textContent).toContain('1.00%');
    expect(view.nativeElement.querySelector('.matched').textContent).toContain('系统事件审核 2 日');
  });
});
