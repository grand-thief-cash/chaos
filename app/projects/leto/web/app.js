'use strict';
let credential='';
const el=id=>document.getElementById(id);
const text=(tag,value)=>{const n=document.createElement(tag);n.textContent=value??'未知';return n;};
async function api(path,method='GET'){
  const r=await fetch('admin/api/'+path,{method,headers:{Authorization:'Bearer '+credential}});
  if(!r.ok)throw new Error(r.status===401||r.status===403?'访问凭证无效或权限不足':'服务请求失败 ('+r.status+')');
  return r.json();
}
function fail(e){el('error').textContent=e.message;}
function cell(row,value){const c=text('td',value);row.append(c);return c;}
async function refresh(){
  el('error').textContent='';
  try{
    const [summary,models,runs]=await Promise.all([api('summary'),api('models'),api('runs?'+new URLSearchParams({...(el('caller').value?{caller:el('caller').value}:{}),...(el('status').value?{status:el('status').value}:{}),...(el('reference').value.trim()?{client_reference:el('reference').value.trim()}:{})}))]);
    el('environment').textContent=summary.environment;
    el('cards').replaceChildren();
    for(const status of ['QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED','EXPIRED']){
      const c=text('div','');c.className='card';c.append(text('strong',summary.statuses.find(s=>s.status===status)?.count??0),text('span',status));el('cards').append(c);
    }
    el('run-rows').replaceChildren();
    for(const run of runs){
      const row=document.createElement('tr');
      const c=cell(row,new Date(run.created_at).toLocaleString());c.append(text('small',run.run_id.slice(0,8)));
      cell(row,run.caller).append(text('small',run.operation));
      const s=cell(row,'');const badge=text('span',run.status);badge.className='badge '+run.status;s.append(badge);
      cell(row,run.model_execution.actual_model??'—');cell(row,run.usage.input_tokens!=null&&run.usage.output_tokens!=null?run.usage.input_tokens+' / '+run.usage.output_tokens:'未知 / 预留 '+run.usage.reserved_tokens);
      const actions=cell(row,'');const view=text('button','详情');view.onclick=async()=>{try{el('detail-json').textContent=JSON.stringify(await api('runs/'+run.run_id),null,2);el('detail').hidden=false;}catch(e){fail(e);}};actions.append(view);
      if(['QUEUED','RUNNING'].includes(run.status)){const cancel=text('button','取消');cancel.onclick=async()=>{if(confirm('取消该运行？已经发送给模型的请求可能继续产生用量。')){try{await api('runs/'+run.run_id+'/cancel','POST');await refresh();}catch(e){fail(e);}}};actions.append(cancel);}
      el('run-rows').append(row);
    }
    if(!runs.length){const r=document.createElement('tr');const c=cell(r,'当前筛选条件下没有运行记录');c.colSpan=6;el('run-rows').append(r);}
    el('model-list').replaceChildren();
    for(const model of models){const m=text('div','');m.className='model';m.append(text('strong',model.name),text('p',model.provider+' · '+model.model+' · '+model.protocol),text('p','模型身份：'+model.identity+' · PDF 直传：'+(model.pdf_direct?'支持':'不支持')));for(const c of model.credentials)m.append(text('code',c.id+' | 并发 '+c.concurrency+' | RPM '+c.rpm+' | TPM '+c.tpm+' | 日 Token 限额 '+c.daily_tokens),document.createElement('br'));el('model-list').append(m);}
    el('usage-rows').replaceChildren();
    for(const item of summary.usage_24h){const row=document.createElement('tr');for(const v of [item.caller,item.actual_model??'未知',item.attempts,item.input_tokens+' / '+item.output_tokens,item.unknown_usage,item.p95_provider_ms==null?'—':Math.round(item.p95_provider_ms)+' ms'])cell(row,v);el('usage-rows').append(row);}
  }catch(e){fail(e);throw e;}
}
el('login-form').onsubmit=async e=>{e.preventDefault();credential=el('token').value;try{await refresh();el('token').value='';el('login').hidden=true;el('dashboard').hidden=false;}catch(e){credential='';}};
el('refresh').onclick=()=>refresh().catch(()=>{});
el('caller').onchange=el('status').onchange=()=>refresh().catch(()=>{});
el('reference').onchange=()=>refresh().catch(()=>{});
el('logout').onclick=()=>{credential='';el('dashboard').hidden=true;el('login').hidden=false;el('detail').hidden=true;el('detail-json').textContent='';el('environment').textContent='';};
for(const button of document.querySelectorAll('[data-view]'))button.onclick=()=>{for(const b of document.querySelectorAll('[data-view]'))b.classList.toggle('active',b===button);for(const id of ['runs','models','usage'])el(id).hidden=id!==button.dataset.view;};
