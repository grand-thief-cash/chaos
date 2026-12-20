import {CommonModule} from '@angular/common';
import {Component, HostListener} from '@angular/core';
import {FormsModule} from '@angular/forms';

const key='chaos.us-research.review.v1';
const labels={PENDING:'待核',TRACKING:'跟踪中',WITHDRAWN:'前提撤回',DISPUTED:'争议',
  SUPPORTED:'得到支持',REJECTED:'被反驳',MIXED:'结果混合',INSUFFICIENT:'证据不足'};
type State=keyof typeof labels;
const draft=()=>({subject:'',source:'',locator:'',version:'',published:'',claim:'',question:'',alternative:'',
  test:'',failure:'',due:''});
type RecordRow=ReturnType<typeof draft> & {id:number; parent:number|null; created:string; state:State;
  changed:string; reason:string; support:string; observed:string; rule:string};

function parse(raw:string|null):RecordRow[] {
  const rows=JSON.parse(raw ?? '[]');
  if(!Array.isArray(rows) || !rows.every((row,i)=>row && row.id===i+1 && Object.prototype.hasOwnProperty.call(labels,row.state) &&
      Object.keys(draft()).every(field=>typeof row[field]==='string') &&
      typeof row.changed==='string' && (row.parent===null || Number.isInteger(row.parent) && row.parent>0 && row.parent<=i))) {
    throw Error('格式错误');
  }
  return rows;
}

function link(text:string) {
  try {
    const u=new URL(text);
    return u.protocol==='https:' && !u.username && !u.password;
  } catch {return false;}
}

@Component({standalone:true,selector:'app-us-review',imports:[CommonModule,FormsModule],
  templateUrl:'./us-review.html',styleUrls:['./us-review.scss']})
export class USReview {
  readonly labels=labels;
  readonly outcomes:State[]=['SUPPORTED','REJECTED','MIXED','INSUFFICIENT'];
  input=draft();
  rows:RecordRow[]=[];
  active:RecordRow[]=[];
  correction?:RecordRow;
  selected?:RecordRow;
  error='';
  feedback='';
  note='';
  support='';
  observed='';
  approved=false;
  blocked=false;
  private original:string|null=null;
  constructor(){ this.load(); }

  @HostListener('window:storage',['$event'])
  changed(event:StorageEvent) {
    if(event.key===key || event.key===null) {
      this.selected=undefined;
      this.correction=undefined;
      this.load();
      this.feedback='其他窗口有更新，请核对后再保存。';
    }
  }
  load() {
    try {
      this.original=localStorage.getItem(key);
      this.rows=parse(this.original);
      const replaced=new Set(this.rows.map(row=>row.parent));
      this.active=this.rows.filter(row=>!replaced.has(row.id)).reverse();
    } catch {
      this.blocked=true;
      this.error='无法安全读取本地记录，已停止写入。';
    }
  }
  due(row:RecordRow) {return row.state==='TRACKING' && Date.parse(row.due)<=Date.now();}
  get overdue() {return this.active.filter(r=>this.due(r)).length;}
  private append(row:RecordRow) {
    if(this.blocked) return false;
    try {
      if(localStorage.getItem(key)!==this.original) {
        this.error='记录已更新，请刷新页面再操作。';return false;
      }
      localStorage.setItem(key,JSON.stringify([...this.rows,row]));
    } catch {this.error='本地保存失败，请检查浏览器存储空间。';return false;}
    this.load();
    this.error='';
    this.feedback='已保存版本 #'+row.id+' · '+labels[row.state];
    this.selected=undefined;
    return true;
  }
  register() {
    const d=draft();
    for(const field of Object.keys(d) as (keyof typeof d)[]) d[field]=this.input[field].trim();
    if(!this.approved || !link(d.source) || Object.values(d).some(value=>!value.trim())) {
      this.error='请填写所有字段，使用 HTTPS 来源并确认记录权限。';return;
    }
    const now=Date.now();
    const due=Date.parse(d.due), published=Date.parse(d.published);
    if(!(published<=now && due>now)) {this.error='原文须已发布，复核期限须在当前时间之后。';return;}
    if(this.active.some(r=>r.source===d.source && r.version===d.version && r.locator===d.locator && r.claim===d.claim)) {
      this.error='已存在相同来源、版本和主张。';return;
    }
    if(this.correction && !this.active.includes(this.correction)) {this.error='请重新选择更正对象。';return;}
    const stamp=new Date(now).toISOString();
    if(this.append({...d,due:new Date(due).toISOString(),published:new Date(published).toISOString(),
      id:this.rows.length+1,parent:this.correction?.id ?? null,created:stamp,changed:stamp,
      rule:'R4.2.0-rc1',state:'PENDING',reason:this.correction?'原文更正，旧假设停止跟踪':'人工登记',
      support:'',observed:''})) this.clear();
  }
  clear(){this.input=draft();this.approved=false;this.correction=undefined;}
  correct(row:RecordRow) {
    this.clear();
    this.input={...draft(),source:row.source,subject:row.subject};
    this.correction=row;this.selected=undefined;
  }
  choose(row:RecordRow) {
    this.selected=row;
    this.support='';this.observed='';this.note='';this.error='';this.feedback='';
  }
  review(state:State) {
    const r=this.selected;
    if(!r || !this.active.includes(r) || r.state==='WITHDRAWN' || state==='PENDING')return;
    const now=Date.now();
    const outcome=this.outcomes.includes(state);
    if(!this.note.trim() || !link(this.support)) {this.error='请提供核对依据和 HTTPS 证据链接。';return;}
    if(state==='TRACKING' && (!['PENDING','DISPUTED'].includes(r.state) || Date.parse(r.due)<=now)) {
      this.error='期限已过或记录已锁定。请登记新版本。';return;
    }
    const observed=Date.parse(this.observed);
    if(outcome && !(this.due(r) && observed>=Date.parse(r.due) && observed<=now)) {
      this.error='只能在到期后评价，并填入到期至现在之间的实际观察截点。';return;
    }
    this.append({...r,id:this.rows.length+1,parent:r.id,state,reason:this.note,support:this.support,
      observed:outcome?new Date(observed).toISOString():'',changed:new Date(now).toISOString()});
  }
  export() {
    const url=URL.createObjectURL(new Blob([JSON.stringify(this.rows,null,2)],{type:'application/json'}));
    const a=document.createElement('a');a.href=url;a.download='us-research-review.json';a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
}
