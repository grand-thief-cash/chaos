import {TestBed, ComponentFixture, fakeAsync, tick} from '@angular/core/testing';
import {provideHttpClient} from '@angular/common/http';
import {HttpTestingController, provideHttpClientTesting} from '@angular/common/http/testing';
import {of, Subject, throwError} from 'rxjs';
import {LetoPage} from './leto.page';
import {LetoApiService, LetoRun} from './leto-api.service';

describe('Leto in Cthulhu', () => {
  let fixture: ComponentFixture<LetoPage>;
  let api: jasmine.SpyObj<LetoApiService>;
  let run: LetoRun;
  beforeEach(() => {
    run = {run_id:'c31cb262-1604-40bf-8400-138a47cc0410', caller:'atlas', operation:'atlas.test', status:'RUNNING',
      client_reference:'business-run', created_at:'2026-10-20T06:00:00Z', error_code:null,
      model_execution:{actual_model:'actual-model'}, usage:{input_tokens:0,output_tokens:0,reserved_tokens:100,usage_unknown:false},
      timing:{queue_ms:0,provider_ms:50,total_ms:null}, attempts:[]};
    api = jasmine.createSpyObj('LetoApiService',['summary','models','callers','runs','run','cancel']);
    api.summary.and.returnValue(of({environment:'production',statuses:[{status:'RUNNING',count:1}],usage_24h:[]}));
    api.models.and.returnValue(of([]));api.callers.and.returnValue(of([{name:'atlas',models:['local'],operation_prefixes:['atlas.'],concurrency:2,queue_limit:50,daily_tokens:1000}]));
    api.runs.and.returnValue(of([run]));api.run.and.returnValue(of(run));api.cancel.and.returnValue(of({status:'CANCELLED'}));
    TestBed.configureTestingModule({imports:[LetoPage],providers:[{provide:LetoApiService,useValue:api}]});
    fixture=TestBed.createComponent(LetoPage);
  });
  afterEach(() => fixture.destroy());
  const start = () => { fixture.detectChanges();tick(0);fixture.detectChanges(); };
  it('opens the native runtime view without a login, iframe or separate page', fakeAsync(() => {
    start();const el:HTMLElement=fixture.nativeElement;
    expect(el.textContent).toContain('actual-model');expect(el.textContent).toContain('生产环境');
    expect(el.querySelector('input[type=password],iframe,a[target=_blank]')).toBeNull();
    expect(el.textContent).toContain('0 / 0');
    tick(15000);expect(api.runs).toHaveBeenCalledTimes(2);fixture.destroy();
  }));
  it('applies caller and business-reference filters and retains rows on failure', fakeAsync(() => {
    start();fixture.componentInstance.filters={caller:'atlas',status:'FAILED',client_reference:'business-run'};
    api.runs.and.returnValue(throwError(()=>new Error('offline')));fixture.componentInstance.refresh();fixture.detectChanges();
    expect(api.runs).toHaveBeenCalledWith({caller:'atlas',status:'FAILED',client_reference:'business-run'});
    expect(fixture.nativeElement.textContent).toContain('已保留上次数据');
    expect(fixture.nativeElement.textContent).toContain('actual-model');fixture.destroy();
  }));
  it('shows unknown usage explicitly and cancels only after confirmation', fakeAsync(() => {
    run.usage={input_tokens:null,output_tokens:null,reserved_tokens:99,usage_unknown:true};start();
    expect(fixture.nativeElement.textContent).toContain('未知');
    const buttons=Array.from(fixture.nativeElement.querySelectorAll('button')) as HTMLButtonElement[];
    buttons.find(b=>b.textContent?.trim()==='取消')!.click();fixture.detectChanges();expect(api.cancel).not.toHaveBeenCalled();
    (fixture.nativeElement.querySelector('.cancel-confirm .danger') as HTMLButtonElement).click();
    expect(api.cancel).toHaveBeenCalledOnceWith(run.run_id);fixture.destroy();
  }));
  it('ignores a detail response after closing it and stops polling when destroyed', fakeAsync(() => {
    start();const detail=new Subject<LetoRun>();api.run.and.returnValue(detail);
    fixture.componentInstance.view(run);fixture.componentInstance.closeDetail();detail.next(run);
    expect(fixture.componentInstance.selected).toBeUndefined();fixture.destroy();
    const calls=api.runs.calls.count();tick(30000);expect(api.runs.calls.count()).toBe(calls);
  }));
});

describe('Leto management transport', () => {
  let http: HttpTestingController;
  let api: LetoApiService;
  beforeEach(()=>{TestBed.configureTestingModule({providers:[provideHttpClient(),provideHttpClientTesting()]});http=TestBed.inject(HttpTestingController);api=TestBed.inject(LetoApiService);});
  afterEach(()=>http.verify());
  it('uses the Cthulhu API prefix without credentials and preserves exact filters', () => {
    api.runs({caller:'atlas',status:'RUNNING',client_reference:' business/run & 1 '}).subscribe();
    const req=http.expectOne(r=>r.url==='/leto-runtime/admin/api/runs');
    expect(req.request.headers.has('Authorization')).toBeFalse();
    expect(req.request.params.get('client_reference')).toBe('business/run & 1');
    expect(req.request.params.get('limit')).toBe('100');req.flush([]);
  });
});
