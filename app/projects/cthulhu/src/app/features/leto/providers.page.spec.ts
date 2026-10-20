import {ComponentFixture, TestBed, fakeAsync, tick} from '@angular/core/testing';
import {HttpErrorResponse} from '@angular/common/http';
import {of, throwError} from 'rxjs';
import {ProvidersPage} from './providers.page';
import {LetoApiService, ProviderCatalog} from './leto-api.service';

describe('Leto provider editor',()=>{
  let fixture:ComponentFixture<ProvidersPage>;
  let api:jasmine.SpyObj<LetoApiService>;
  let catalog:ProviderCatalog;
  beforeEach(()=>{
    catalog={revision:'initial',applied_revision:'initial',storage:'file',environment:'production',editable:true,callers:['atlas','artemis'],providers:[{
      id:'pool-a',provider:'openrouter',base_url:'https://provider.example/v1',protocol:'openai',authentication:'bearer',
      keys:[{id:'key-a',enabled:true,configured:true,hint:'••••abcd',concurrency:1,rpm:30,tpm:200000,daily_tokens:2000000}],
      models:[{alias:'existing-model',model:'actual-model',callers:['atlas'],required_callers:['atlas'],key_ids:null,
        options:{identity:'response',pdf_direct:false,response_format_api:true,structured_output_mode:'json_object',
          context_window_tokens:32768,maximum_output_tokens:8192,timeout_seconds:300,temperature:0,extra_body:{}}}]}]};
    api=jasmine.createSpyObj('LetoApiService',['providers','saveProviders']);api.providers.and.returnValue(of(catalog));
    api.saveProviders.and.callFake((revision,providers)=>of({...catalog,revision:'saved',applied_revision:'saved',providers:providers.map(pool=>({...pool,keys:pool.keys.map(key=>({...key,secret:undefined,configured:true,hint:'••••next'}))}))}));
    TestBed.configureTestingModule({imports:[ProvidersPage],providers:[{provide:LetoApiService,useValue:api}]});
    fixture=TestBed.createComponent(ProvidersPage);
  });
  afterEach(()=>fixture.destroy());
  function start():ProvidersPage {fixture.detectChanges();tick();fixture.detectChanges();return fixture.componentInstance;}

  it('shows configured key masks and leaves password inputs empty',fakeAsync(()=>{
    start();const el:HTMLElement=fixture.nativeElement;
    expect(el.textContent).toContain('••••abcd');expect(el.textContent).toContain('existing-model');
    expect(el.textContent).toContain('生产环境');
    expect((el.querySelector('input[type=password]') as HTMLInputElement).value).toBe('');
    expect(el.querySelector('iframe,a[target=_blank]')).toBeNull();
  }));
  it('adds multiple keys and models to one provider and clears replacement secrets after save',fakeAsync(()=>{
    const page=start(),pool=page.pools[0];page.addKey(pool);page.addKey(pool);pool.keys[1].secret='replacement-key';pool.keys[2].secret='another-key';
    page.addModel(pool);const model=pool.models[1];model.alias='new-model';model.model='new-actual';page.caller(model,'atlas',true);
    page.save();fixture.detectChanges();tick();
    expect(api.saveProviders).toHaveBeenCalledTimes(1);
    const [revision,providers]=api.saveProviders.calls.mostRecent().args;
    expect(revision).toBe('initial');expect(providers[0].keys.length).toBe(3);expect(providers[0].models[1].key_ids).toBeNull();
    expect(providers[0].keys[1].secret).toBe('replacement-key');
    expect(page.pools[0].keys.every(key=>key.secret==='')).toBeTrue();expect(page.dirty).toBeFalse();
    expect(fixture.nativeElement.textContent).toContain('配置已保存并生效');
  }));
  it('preserves unsaved drafts on busy responses without echoing raw server details',fakeAsync(()=>{
    const page=start();page.pools[0].keys[0].secret='replacement-key';page.changed();
    api.saveProviders.and.returnValue(throwError(()=>new HttpErrorResponse({status:409,error:{code:'RUNTIME_BUSY',detail:'replacement-key'}})));
    page.save();fixture.detectChanges();
    expect(page.dirty).toBeTrue();expect(page.pools[0].keys[0].secret).toBe('replacement-key');
    expect(fixture.nativeElement.textContent).toContain('当前有任务排队或运行');
    expect(fixture.nativeElement.querySelector('[role=alert]').textContent).not.toContain('replacement-key');
  }));
  it('requires confirmation before removing a key or discarding edits',fakeAsync(()=>{
    const page=start(),pool=page.pools[0];page.removeKey(pool,pool.keys[0]);expect(pool.keys.length).toBe(1);
    page.executeConfirm();expect(pool.keys.length).toBe(0);page.load();expect(api.providers).toHaveBeenCalledTimes(1);
    page.executeConfirm();expect(api.providers).toHaveBeenCalledTimes(2);
  }));
  it('retains business aliases and caller bindings and rejects malformed extra JSON',fakeAsync(()=>{
    const page=start(),pool=page.pools[0],model=pool.models[0];
    page.removeModel(pool,model);page.caller(model,'atlas',false);
    expect(pool.models.length).toBe(1);expect(model.callers).toContain('atlas');expect(page.confirm).toBeUndefined();
    page.extraBody.set(model,'not json');page.save();expect(api.saveProviders).not.toHaveBeenCalled();
    expect(page.error).toContain('有效的 JSON 对象');
  }));
  it('allows applying a manually edited file after reloading its pending revision',fakeAsync(()=>{
    catalog.revision='disk-edit';const page=start();expect(page.dirty).toBeTrue();page.save();
    expect(api.saveProviders.calls.mostRecent().args[0]).toBe('disk-edit');
  }));
});
