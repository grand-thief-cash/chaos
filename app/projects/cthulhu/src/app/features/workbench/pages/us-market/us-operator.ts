import {CommonModule} from '@angular/common';
import {Component, OnDestroy} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {environment} from '../../../../../environments/environment';

type Row=Record<string,string|boolean>;
type Ledger={history:Row[];audit:{active:number;pending:number;overdue:number;complete:boolean}};
const event=['source','function','started','known','verified'];
const fields:Record<string,string[]>={
  REGISTER:['operator','function','condition','recovery_source','release_condition'],
  REQUEST:['event_id'], DISPUTE:['event_id'], CORRECT:['event_id'], REJECT:['event_id'], NARROW:['event_id','scope'],
  OPEN:['event_id',...event,'due','unplanned'],RESTORE:['event_id',...event,'other_clear','feed_gap'],
  CHECK:['complete','feed_gap']
};

@Component({standalone:true,selector:'app-us-operator',imports:[CommonModule,FormsModule],
  templateUrl:'./us-operator.html',styles:[`
  details{border-top:1px solid #cfdbea;padding:.7rem 0;overflow-wrap:anywhere}
  summary{font-weight:600;cursor:pointer}input,select,button{font:inherit;box-sizing:border-box;padding:.35rem;max-width:100%}
  label{display:block;margin:.65rem 0}input:not([type=checkbox]){display:block;width:min(100%,36rem)}
  button{margin:.25rem}p{line-height:1.6}pre{white-space:pre-wrap;overflow-wrap:anywhere}
  article{padding:.5rem .8rem;background:#f5f7fb}`]})
export class USOperator implements OnDestroy{
  readonly actions:Record<string,string>={REGISTER:'登记获批规则',REQUEST:'请求补证',DISPUTE:'标记争议',CORRECT:'标记更正',
    NARROW:'缩小候选范围',REJECT:'驳回候选',OPEN:'确认全市场中断',RESTORE:'确认权威恢复',CHECK:'当日逐规则复核'};
  readonly names:Record<string,string>={rule_id:'规则 ID',event_id:'事件 ID',reference:'原始依据定位',reason:'复核理由及反证',
    operator:'主管机构',function:'关键功能',condition:'中断条件',recovery_source:'权威恢复来源',release_condition:'解除条件',
    source:'确认机构',scope:'缩小后的范围',started:'发生或恢复',known:'首次可知',due:'下次复核期限',verified:'已复核来源、范围和持续性',
    unplanned:'确认非计划中断',other_clear:'其他限制均已独立解除',feed_gap:'关键来源存在缺口',complete:'已完整复核当日所有相关事件',
    affected:'适用范围',event_type:'事件类型',reviewer:'复核人',received:'登记时间'};
  action='REQUEST';
  values:Row={};
  token='';
  approved=false;
  busy=false;
  message='';
  ledger?:Ledger;
  local='';
  private controller?:AbortController;
  get controls(){return ['rule_id',...fields[this.action],'reference','reason'];}
  flag(k:string){return ['verified','unplanned','other_clear','feed_gap','complete'].includes(k);}
  stamp(k:string){return ['started','known','due'].includes(k);}
  reset(){this.values={};this.approved=false;this.message='';this.local='';}
  payload():Row{
    const data:Row={action:this.action};
    for(const k of this.controls){
      const input=this.values[k];
      if(this.flag(k)){
        if(typeof input!=='boolean')throw Error('请逐项选择是或否。');
      }else if(typeof input!=='string'||!input.trim()||input.length>500)throw Error('请填写全部字段，每项限 500 字。');
      if(this.stamp(k)&&(!/(Z|[+-]\d\d:\d\d)$/.test(String(input))||!Number.isFinite(Date.parse(String(input)))))
        throw Error('请填写含时区的完整时间。');
      data[k]=typeof input==='string'?input.trim():input;
    }
    if(this.action==='OPEN'||this.action==='RESTORE'){
      data['affected']='MARKET';data['event_type']=this.action==='OPEN'?'OUTAGE':'RESTORED';
    }
    return data;
  }
  preview(){
    try{this.local=JSON.stringify(this.payload(),null,2);this.message='草稿未提交。';}
    catch(e){this.message=(e as Error).message;this.local='';}
  }
  async send(write=false){
    if(this.busy)return;
    try{
      const url=new URL(environment.aegisApiBase+'/api/v1/research/us/operator',location.href);
      if(!window.isSecureContext || (url.protocol!=='https:' && !['localhost','127.0.0.1','[::1]'].includes(url.hostname)))
        throw Error('当前连接不支持提交。请使用可信 HTTPS 或本机回环访问。');
      if(!this.token || (write&&!this.approved))throw Error('请填写私有复核口令并确认提交内容。');
      const payload=write?this.payload():{action:'HISTORY'};
      this.busy=true;this.controller=new AbortController();
      const res=await fetch(url,{method:'POST',redirect:'error',cache:'no-store',credentials:'omit',signal:this.controller.signal,
        headers:{'Content-Type':'application/json','X-Chaos-Review':this.token},body:JSON.stringify(payload)});
      if(!res.ok)throw Error(res.status===403?'未启用私有审核，或身份与来源不匹配。':'记录未通过校验，请核对规则、时序与来源。');
      this.ledger=await res.json();
      if(write)this.reset();
      this.message=write?'记录已追加，请核对最新历史。':'已读取本人记录。';
    }catch(e){this.message=e instanceof TypeError?'连接中断，请先读取历史再重试。':(e as Error).message;}
    finally{this.busy=false;this.token='';this.approved=false;}
  }
  ngOnDestroy(){this.controller?.abort();this.token='';}
}
