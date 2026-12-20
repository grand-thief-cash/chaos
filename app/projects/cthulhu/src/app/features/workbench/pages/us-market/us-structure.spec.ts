import {provideHttpClient} from '@angular/common/http';
import {HttpTestingController, provideHttpClientTesting} from '@angular/common/http/testing';
import {TestBed} from '@angular/core/testing';
import {USStructure} from './us-structure';

describe('US structure and replay',()=>{
  function setup() {
    TestBed.configureTestingModule({imports:[USStructure],providers:[provideHttpClient(),provideHttpClientTesting()]});
    const f=TestBed.createComponent(USStructure);
    f.componentInstance.tools=true;
    f.detectChanges();
    return {f,http:TestBed.inject(HttpTestingController),s:f.componentInstance};
  }
  it('requires approval and keeps a file preview separate from recorded data',async()=>{
    const {f,http,s}=setup();
    const file=new File(['demo'],'demo.csv');
    await s.review(file,'demo','local',false);
    expect(s.error).toBeTruthy();
    http.expectNone(r=>r.method==='POST');
    await s.review(file,'demo','local',true);
    const request=http.expectOne(r=>r.method==='POST' && r.url.endsWith('/etf-preview'));
    expect(request.request.body.csv).toBe('demo');
    request.flush({session:'2026-11-27',rows:[],leaders:null,entered:[],exited:[],turnover:{status:'UNKNOWN'}});
    f.detectChanges();
    expect(f.nativeElement.textContent).toContain('文件预览');
    expect(s.observed).toBeUndefined();
    http.verify();
  });
  it('does not invent an experiment when the source has gaps',()=>{
    const {f,http,s}=setup();
    s.replay();
    http.expectOne(r=>r.url.endsWith('/benchmark')).flush({}, {status:503,statusText:'Missing'});
    f.detectChanges();
    expect(f.nativeElement.textContent).toContain('历史不足');
    expect(s.bench).toBeUndefined();
    http.verify();
  });
});
