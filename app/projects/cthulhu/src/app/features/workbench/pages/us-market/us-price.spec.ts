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
