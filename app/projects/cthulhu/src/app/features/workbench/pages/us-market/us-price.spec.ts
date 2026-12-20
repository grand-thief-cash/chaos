import {provideHttpClient} from '@angular/common/http';
import {HttpTestingController,provideHttpClientTesting} from '@angular/common/http/testing';
import {TestBed} from '@angular/core/testing';
import {USPrice} from './us-price';

describe('Archived US editions',()=>{
  function setup(){
    TestBed.configureTestingModule({imports:[USPrice],providers:[provideHttpClient(),provideHttpClientTesting()]});
    const c=TestBed.createComponent(USPrice).componentInstance;
    c.day={session:'2026-12-18',preliminary:'2026-12-18T21:30Z',archive:'2026-12-19T01:30Z'};
    c.at='2026-12-20T01:30Z';
    return {c,http:TestBed.inject(HttpTestingController)};
  }
  it('keeps independent price evidence separate from market eligibility',()=>{
    const {c,http}=setup();
    c.select('latest');
    http.expectOne(r=>r.url.endsWith('report')).flush({history:[],daily_current:false,
      outlook:{sector_count:5},context:{etf:{sec50_previous:8}},opportunities:[
        {symbol:'A',layers:[{price:true,etf:null}],decisions:[]},
        {symbol:'B',layers:[{price:null}],decisions:[]}]});
    expect(c.participationDelta(c.report!)).toBe('行业数减少 3 个');
    expect(c.priceWatch(c.report!)).toEqual(['A']);
  });
  it('pins one revision and refuses an unrelated fallback',()=>{
    const {c,http}=setup();
    c.select('revision',false,'old');
    http.expectOne(r=>r.params.get('fingerprint')==='old').flush({report:{history:[]},sha256:'new'});
    expect(c.failed).toBeTrue();
    c.select('revision',false,'old');
    http.expectOne(r=>r.params.get('fingerprint')==='old').flush({report:{history:[]},sha256:'old',
      revisions:[{sha256:'old',has_note:true}]});
    expect(c.revisions[0].has_note).toBeTrue();
    c.select('latest');
    expect(c.revisions).toEqual([]);
    http.expectOne(r=>!r.params.has('fingerprint')).flush({history:[]});
    http.verify();
  });
  it('shows an outstanding incident even if the daily review is missing',()=>{
    const {c,http}=setup();
    c.select('latest');
    http.expectOne(r=>r.url.endsWith('report')).flush({history:[],context:{system_risk:'CONFIRMED'}});
    expect(c.reviewStatus(c.report!)).toBe('中断仍生效');
    c.select('archive');
    http.expectOne(r=>r.url.endsWith('snapshot')).flush({report:{history:[],context:{system_risk:'CLEAR'}}});
    expect(c.reviewStatus(c.report!)).toBe('待核');
  });
  it('limits research to the sealed revision',()=>{
    const {c,http}=setup();
    c.select('revision');
    http.expectOne(r=>r.url.endsWith('snapshot') && r.params.get('edition')==='revision')
      .flush({report:{history:[]},sha256:'abc',captured:'now',research:{snapshot:'abc',status:'HERMES',audit:{}}});
    expect(c.research?.status).toBe('HERMES');
    c.select('latest');
    expect(c.research).toBeUndefined();
    http.expectOne(r=>r.url.endsWith('report')).flush({history:[]});
    http.verify();
  });
  it('drops a mismatched note without losing the report',()=>{
    const {c,http}=setup();
    c.select('archive');
    http.expectOne(r=>r.url.endsWith('snapshot')).flush({report:{history:[]},sha256:'abc',
      captured:'now',research:{snapshot:'def',status:'HERMES',audit:{}}});
    expect(c.research).toBeUndefined();
    expect(c.captured).toBe('now');
  });
  it('does not silently substitute recomputed history',()=>{
    const {c,http}=setup();
    c.select('archive');
    http.expectOne(r=>r.url.endsWith('snapshot')).flush({}, {status:404,statusText:'missing'});
    expect(c.failed).toBeTrue();
    http.verify();
    c.select('archive',true);
    http.expectOne(r=>r.url.endsWith('report')).flush({history:[]});
    expect(c.captured).toBe('');
  });
  it('uses the saved version and cancels a superseded read',()=>{
    const {c,http}=setup();
    c.select('archive');
    const old=http.expectOne(r=>r.url.endsWith('snapshot'));
    c.select('preliminary');
    expect(old.cancelled).toBeTrue();
    http.expectOne(r=>r.params.get('edition')==='preliminary').flush({captured:'stamp',sha256:'hash',report:{history:[],rules:'old'}});
    expect(c.captured).toBe('stamp');
    expect(c.report?.rules).toBe('old');
  });
});
