import {CommonModule} from '@angular/common';
import {Component, DestroyRef, OnInit, inject} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {takeUntilDestroyed} from '@angular/core/rxjs-interop';
import {HttpErrorResponse} from '@angular/common/http';
import {finalize} from 'rxjs';
import {LetoApiService, ProviderCatalog, ProviderKey, ProviderModel, ProviderPool} from './leto-api.service';

@Component({selector:'app-leto-providers',standalone:true,imports:[CommonModule,FormsModule],
  templateUrl:'./providers.page.html',styleUrls:['./providers.page.scss']})
export class ProvidersPage implements OnInit {
  private readonly api=inject(LetoApiService);
  private readonly destroy=inject(DestroyRef);
  catalog?: ProviderCatalog;
  pools: ProviderPool[]=[];
  dirty=false;
  loading=false;
  saving=false;
  error='';
  success='';
  confirm?: {label:string;action:()=>void};
  extraBody=new Map<ProviderModel,string>();
  ngOnInit():void {this.load();}
  private accept(catalog:ProviderCatalog):void {
    this.catalog=catalog;this.pools=structuredClone(catalog.providers);this.extraBody.clear();
    for(const pool of this.pools){
      for(const key of pool.keys)key.secret='';
      for(const model of pool.models)this.extraBody.set(model,JSON.stringify(model.options.extra_body??{},null,2));
    }
    this.dirty=catalog.revision!==catalog.applied_revision;
  }
  load():void {
    if(this.dirty){this.confirm={label:'放弃未保存的修改并重新加载？',action:()=>{this.dirty=false;this.load();}};return;}
    this.loading=true;this.error='';this.success='';
    this.api.providers().pipe(takeUntilDestroyed(this.destroy),finalize(()=>this.loading=false))
      .subscribe({next:catalog=>this.accept(catalog),error:()=>this.error='配置加载失败，请稍后重试。'});
  }
  changed():void {this.dirty=true;this.success='';}
  private id(prefix:string):string {return prefix+'-'+Date.now().toString(36)+'-'+Math.random().toString(36).slice(2,9);}
  addProvider():void {
    this.pools.push({id:this.id('provider'),provider:'',base_url:'',protocol:'openai',authentication:'bearer',keys:[],models:[]});this.changed();
  }
  addKey(pool:ProviderPool):void {
    pool.keys.push({id:this.id('key'),secret:'',enabled:true,concurrency:1,rpm:30,tpm:200000,daily_tokens:2000000});this.changed();
  }
  addModel(pool:ProviderPool):void {
    const model:ProviderModel={alias:'',model:'',callers:[],key_ids:null,options:{identity:'response',pdf_direct:false,response_format_api:true,
      structured_output_mode:'json_object',context_window_tokens:32768,maximum_output_tokens:8192,timeout_seconds:300,temperature:0,thinking_mode:null,extra_body:{}}};
    pool.models.push(model);this.extraBody.set(model,'{}');this.changed();
  }
  isProtected(pool:ProviderPool):boolean {return pool.models.some(model=>!!model.required_callers?.length);}
  removeProvider(pool:ProviderPool):void {
    if(this.isProtected(pool))return;
    this.confirm={label:`移除 Provider ${pool.provider || '未命名'} 及其配置？`,action:()=>{this.pools=this.pools.filter(p=>p!==pool);this.changed();}};
  }
  removeKey(pool:ProviderPool,key:ProviderKey):void {
    this.confirm={label:`移除这个 Key（${key.hint || '尚未配置'}）？`,action:()=>{
      pool.keys=pool.keys.filter(k=>k!==key);
      for(const model of pool.models)if(model.key_ids)model.key_ids=model.key_ids.filter(id=>id!==key.id);
      this.changed();}};
  }
  removeModel(pool:ProviderPool,model:ProviderModel):void {
    if(model.required_callers?.length)return;
    this.confirm={label:`移除模型 ${model.alias || '未命名'}？`,action:()=>{pool.models=pool.models.filter(m=>m!==model);this.extraBody.delete(model);this.changed();}};
  }
  executeConfirm():void {const pending=this.confirm;this.confirm=undefined;pending?.action();}
  caller(model:ProviderModel,name:string,enabled:boolean):void {
    if(model.required_callers?.includes(name)&&!enabled)return;
    model.callers=enabled?[...new Set([...model.callers,name])]:model.callers.filter(c=>c!==name);this.changed();
  }
  allKeys(pool:ProviderPool,model:ProviderModel,enabled:boolean):void {model.key_ids=enabled?null:pool.keys.filter(k=>k.enabled).map(k=>k.id);this.changed();}
  modelKey(model:ProviderModel,id:string,enabled:boolean):void {
    model.key_ids=enabled?[...new Set([...(model.key_ids??[]),id])]:(model.key_ids??[]).filter(key=>key!==id);this.changed();
  }
  save():void {
    if(!this.catalog||this.saving)return;
    this.error='';this.success='';
    try {
      for(const pool of this.pools)for(const model of pool.models){
        const value:unknown=JSON.parse(this.extraBody.get(model)||'{}');
        if(!value||typeof value!=='object'||Array.isArray(value))throw new Error();
        model.options.extra_body=value as Record<string,unknown>;
      }
    }catch{this.error='模型的扩展参数必须是有效的 JSON 对象。';return;}
    this.saving=true;
    this.api.saveProviders(this.catalog.revision,this.pools).pipe(takeUntilDestroyed(this.destroy),finalize(()=>this.saving=false))
      .subscribe({next:catalog=>{this.accept(catalog);this.success='配置已保存并生效。';},error:(error:HttpErrorResponse)=>{
        const messages:Record<string,string>={RUNTIME_BUSY:'当前有任务排队或运行，请等待完成后再保存。',CONFIG_CHANGED:'配置已被其他操作修改，请重新加载后再编辑。',
          MODEL_IN_USE:'现有业务引用的模型别名及调用方权限必须保留。',MODEL_HAS_NO_ENABLED_KEY:'每个模型至少需要一个已启用的 Key。',
          PROVIDER_KEY_REQUIRED:'请为已启用的 Key 填写凭证，或为本地服务选择无需 Key。',DUPLICATE_KEY_ID:'Key ID 重复，请检查配置。',
          DUPLICATE_MODEL_ALIAS:'模型别名不能重复。',INVALID_PROVIDER_URL:'请填写不含凭证或查询参数的 HTTP(S) 服务地址。'};
        messages['DUPLICATE_PROVIDER_KEY']='同一个 API Key 不应重复添加，请复用已有 Key 池。';
        this.error=messages[error.error?.code]||'配置未保存，请检查模型、Key 和限额后重试。';
        // Do not copy raw server messages or submitted secrets into notices.
      }});
  }
}
