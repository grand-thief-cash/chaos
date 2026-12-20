import type {Inquiry} from './us-price';
import {ElementRef, ViewChild} from '@angular/core';
import {USGuidance} from './us-guidance';
import {CommonModule} from '@angular/common';
import {Component, HostListener, Input, Output, EventEmitter} from '@angular/core';
import {FormsModule} from '@angular/forms';

type Edition = {status:string; delay_seconds?:number; captured?:string; core?:boolean};
type Study={topic:string;cue:string;locator:string;main:string;rival:string;created:string;
  evidence:string;status:string;model?:string;batch_ms?:number};
type Themes={size:number;counts:{PARSED:number;INVALID:number;EXPIRED:number;FAILED:number};
  rows:{topic:string;target:string;denominator?:number;silent:number;percent:number|null;hits:number;
    cases:{symbol:string;cue:string;refs:string[]}[]}[]};
type Filing = {symbol:string;prior_version?:{change:string;digest:string;accession:string;retrieved:string};research?:Study; status:string; accession?:string; source?:string; index?:string;
  accepted?:string; form?:string; digest?:string; retrieved?:string;
  claims?:{locator:string; unit:string; current:string[]; prior:string[]; delta:string}[]};
type Halts={status:string; checked?:string; published?:string; records?:number; incomplete?:number;
  notices:{code:string;halt_at:string;affected:number}[]};
export type Trial = {enabled:boolean;
  readiness?:{due:number; archived:number; same_day:number; on_minute:number; core:number;
    price:number; etf:number; revisions:number; quantitative:string}; halts?:Halts; sec?:{themes?:Themes;checked:string;backlog?:number;items:Filing[]};
  sessions?:{session:string; narrowing?:{state:State;positive?:number;negative?:number;spx_pct?:number|null;end?:string;elapsed?:number}; preliminary:Edition; archive:Edition; revisions:number}[]};

const key='chaos.us-research.review.v1';
const labels={PENDING:'待核',TRACKING:'跟踪中',WITHDRAWN:'前提撤回',DISPUTED:'争议',
  SUPPORTED:'得到支持',REJECTED:'被反驳',MIXED:'结果混合',INSUFFICIENT:'证据不足'};
type State=keyof typeof labels;
const draft=()=>({subject:'',source:'',locator:'',version:'',published:'',claim:'',question:'',alternative:'',
  test:'',failure:'',due:''});
type PeerView='DELAY'|'STABLE'|'SILENT';
type Peer={view:PeerView; source:string; disclosed:string; locator:string};
const emptyPeers=()=>Array.from({length:3},():Peer=>({view:'SILENT',source:'',disclosed:'',locator:''}));
export function peerOutcome(peers:Peer[],start:number,end:number):State {
  const clear=peers.filter(p=>p.view==='DELAY'||p.view==='STABLE');
  if(peers.length!==3 || clear.length<2 || clear.some(p=>!link(p.source) || !p.locator.trim() ||
     !(Date.parse(p.disclosed)>=start && Date.parse(p.disclosed)<=end)) ||
     new Set(clear.map(p=>{const url=new URL(p.source);return url.origin+url.pathname;})).size!==clear.length)
    return 'INSUFFICIENT';
  if(clear.filter(p=>p.view==='DELAY').length>=2) return 'SUPPORTED';
  if(clear.filter(p=>p.view==='STABLE').length>=2) return 'REJECTED';
  return 'MIXED';
}
type RecordRow=ReturnType<typeof draft> & {id:number; parent:number|null; created:string; state:State;
  peerNames?:string[]; evidence?:Peer[]; changed:string; reason:string; support:string; observed:string; rule:string};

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

@Component({standalone:true,selector:'app-us-review',imports:[CommonModule,FormsModule,USGuidance],
  templateUrl:'./us-review.html',styleUrls:['./us-review.scss']})
export class USReview {
  @Input() trial?:Trial;
  @ViewChild('editor') editor?:ElementRef<HTMLDetailsElement>;
  private studyRule='';
  fromResearch(data:Inquiry){
    const panel=this.editor?.nativeElement;
    if(!panel)return;
    const parent=panel.parentElement?.closest('details');
    if(parent)parent.open=true;
    panel.open=true;
    panel.scrollIntoView({block:'center'});
    this.feedback='';
    if(this.blocked || this.peerMode || this.correction || Object.values(this.input).some(v=>v.trim())){
      this.error='复核表单不可写或已有草稿，未覆盖现有内容。';return;
    }
    this.error='';
    const q=data.question;
    this.studyRule=[data.rules,data.version,q.topic,data.model,data.snapshot].join(' · ');
    this.approved=false;
    this.input={...draft(),subject:data.session+' · '+q.title,source:data.source && link(data.source)?data.source:'',
      locator:q.sources.map(s=>[s.label,s.symbol,s.locator,s.ref].filter(Boolean).join(' ')).join(' / '),version:data.version+' · '+data.snapshot,
      question:q.main,alternative:q.rival,test:q.test,failure:q.invalidation};
    this.feedback='已带入两种待核解释。请核对来源、可用时间和范围，自行填写事实与复核期限。';
  }
  @Input() checking=false;
  @Input() failed=false;
  @Output() checkTrial=new EventEmitter<void>();
  readonly haltState:Record<string,string>={OBSERVED:'本次未见全市场代码',PARTIAL:'部分记录缺项，待核',
    REVIEW_REQUIRED:'发现全市场代码，待核',MISSING:'未取得记录',INVALID:'来源格式或时间异常',
    UNAVAILABLE:'暂时无法获取',ACCESS_LIMIT:'访问受限，已暂停',STALE:'上次采集已过期'};
  readonly codes:Record<string,string>={MWC0:'前日延续',MWC1:'一级熔断',MWC2:'二级熔断',MWC3:'三级熔断',MWCQ:'恢复提示'};
  readonly filingStatus:Record<string,string>={REVIEW_REQUIRED:'附件待核',UNAVAILABLE:'来源不可用',
    ACCESS_LIMIT:'访问受限',INDEX_ONLY:'仅有目录',NOT_POLLED:'未检查'};
  readonly editionStatus:Record<string,string>={INVALID:'校验失败',MISSING:'无留档',PENDING:'未到时间'};
  get archived(){return this.trial?.sessions?.filter(d=>d.archive.status==='SAVED').length ?? 0;}
  get complete(){return this.trial?.sessions?.filter(d=>d.archive.core===true).length ?? 0;}
  edition(e:Edition){
    if(e.status!=='SAVED') return this.editionStatus[e.status] || '未核实';
    return '截止后 '+e.delay_seconds+' 秒 · '+(e.core?'核心齐全':'有缺项');
  }
  themeShare(row:Themes['rows'][number],total:number){
    const n=row.denominator ?? total;
    return n?row.hits+' / '+n+' 家 · '+row.percent+'% · 未检出 '+row.silent+' 家':'无可解析样本';
  }
  readonly signals:Record<string,string>={FINANCING:'融资困难',ORDERS:'订单或需求减弱',CAPEX:'资本开支扩张',MARGIN:'利润率下滑',GUIDANCE:'指引撤回'};
  readonly topics:Record<string,string>={ORDERS:'订单与需求',REVENUE:'营收',CAPEX:'资本开支',GUIDANCE:'管理层指引',MARGIN:'利润率'};
  readonly cues:Record<string,string>={DIFFICULTY:'出现融资困难措辞，需核对原因和范围',NEGATED:'存在否定，不能按肯定事实处理',CONDITIONAL:'附带条件，尚不能确认发生',
    DELAY:'出现延期措辞，需核对范围',WITHDRAWAL:'疑似撤回，须先核对原文',MIXED:'多项或相反表述，待拆分',
    MENTION:'提及该主题',OUTLOOK:'前瞻表述，尚非实际结果',UP:'出现上行措辞，口径待核',DOWN:'出现下行措辞，口径待核'};
  readonly explanations:Record<string,[string,string]>={
    TIMING:['变化是否由交付时点造成','核对积压订单、交付进度与随后两期确认的收入'],
    SUPPLY:['供应约束是否影响履约','核对供应商交期、库存与未交付数量'],
    END_DEMAND:['终端需求是否出现持续变化','比较同期同产品的新订单、取消率和同行披露'],
    VOLUME:['销量变化是否主导收入','比较单位销量、活跃客户和可比业务收入'],
    PRICING:['价格调整是否影响同比表现','核对平均售价、折扣及同口径销量'],
    MIX:['产品或地区构成是否发生变化','比较分部收入占比与各分部毛利率'],
    INPUT_COST:['投入成本变化是否主导结果','对照采购价格、单位成本和毛利率'],
    CAPACITY:['扩产计划是否发生变化','核对项目进度、在建工程和后续资本预算'],
    ASSUMPTIONS:['管理层是否改变了预测假设','核对本期和前期指引中的汇率、成本及业务范围']};
  draftStudy(f:Filing,card:Study,editor:HTMLDetailsElement){
    this.feedback='';
    this.prepare(f,editor);
    if(!this.feedback || this.error)return;
    const main=this.explanations[card.main],other=this.explanations[card.rival];
    this.input.locator=card.locator+' · '+card.evidence;
    this.input.question=main[0]+'？';
    this.input.alternative=other[0]+'？';
    this.input.test='后续两次可比披露中，'+main[1]+'。覆盖不足保留缺证。';
    this.input.failure='若两期均不支持主解释，或原文被更正，重新核对。另需'+other[1]+'。';
    this.feedback='已填入待核问题。请先核实原文的条件、否定和范围，再填写事实、发布时间与复核期限。';
  }
  prepare(f:Filing, editor:HTMLDetailsElement){
    this.error='';
    if(this.correction || Object.values(this.input).some(v=>v.trim())) {
      this.error='草稿尚未保存，请先保存或清空。';return;
    }
    if(!f.source?.startsWith('https://www.sec.gov/Archives/edgar/data/') ||
        f.status!=='REVIEW_REQUIRED' || !f.accession || !f.digest) return;
    this.approved=false;
    this.input={...draft(),subject:f.symbol,source:f.source,version:f.accession+' · '+f.digest,
      locator:f.form+' · Item 2.02 · EX-99 / '+(f.claims?.map(c=>c.locator).join('，') || '')};
    this.feedback='请核对发布日期、行列和事实，补充假设后再登记。';
    editor.open=true;
    editor.scrollIntoView({block:'nearest'});
  }
  readonly labels=labels;
  readonly outcomes:State[]=['SUPPORTED','REJECTED','MIXED','INSUFFICIENT'];
  peerMode=false;
  peerNames=['','',''];
  peers=emptyPeers();
  readonly peerIndex=[0,1,2];
  get verdict():State {
    const r=this.selected;
    return r && this.due(r) ? peerOutcome(this.peers,Date.parse(r.created),Date.parse(r.due)) : 'PENDING';
  }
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
    const peers=this.peerNames.map(v=>v.trim().toUpperCase());
    if(this.peerMode) {
      if(new Set(peers).size!==3 || peers.some(v=>!v || v===d.subject.toUpperCase())){
        this.error='请锁定三家不同的同行。';return;
      }
      const deadline=new Date(Date.now());
      deadline.setDate(deadline.getDate()+60);
      d.due=deadline.toISOString();
    }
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
    if(this.append({...d,peerNames:this.peerMode?peers:undefined,due:new Date(due).toISOString(),published:new Date(published).toISOString(),
      id:this.rows.length+1,parent:this.correction?.id ?? null,created:stamp,changed:stamp,
      rule:this.studyRule || 'R4.2.0-rc1',state:'PENDING',reason:this.correction?'原文更正，旧假设停止跟踪':'人工登记',
      support:'',observed:''})) this.clear();
  }
  clear(){this.studyRule='';this.peerMode=false;this.peerNames=['','',''];this.input=draft();this.approved=false;this.correction=undefined;}
  correct(row:RecordRow) {
    this.clear();
    this.input={...draft(),source:row.source,subject:row.subject};
    this.correction=row;this.selected=undefined;
  }
  choose(row:RecordRow) {
    this.peers=emptyPeers();this.selected=row;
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
    if(outcome && r.peerNames && state!==this.verdict) {
      this.error='结论与锁定的同行复核条件不符。';return;
    }
    this.append({...r,evidence:outcome && r.peerNames?this.peers:r.evidence,id:this.rows.length+1,parent:r.id,state,reason:this.note,support:this.support,
      observed:outcome?new Date(observed).toISOString():'',changed:new Date(now).toISOString()});
  }
  async restore(file:File|undefined) {
    if(!file) return;
    this.error=''; this.feedback='';
    try {
      if(file.size>5000000 || this.blocked || this.rows.length || this.original!==null)
        throw Error();
      const items=parse(await file.text());
      const parents=new Set<number>();
      if (!items.length) throw Error();
      for(const row of items){
        const prior=row.parent ? items[row.parent-1] : undefined;
        if(!link(row.source) || (row.support!=='' && !link(row.support))
            || ![row.reason,row.rule,row.support,row.observed].every(x=>typeof x==='string')
            || ![row.changed,row.created,row.published,row.due].every(x=>typeof x==='string' && Number.isFinite(Date.parse(x)))
            || Date.parse(row.changed)>Date.now() || Date.parse(row.created)>Date.parse(row.changed)
            || Date.parse(row.published)>Date.parse(row.created) || Date.parse(row.due)<=Date.parse(row.created)
            || (row.peerNames && (!Array.isArray(row.peerNames) || row.peerNames.length!==3 ||
                !row.peerNames.every(x=>typeof x==='string') || new Set(row.peerNames).size!==3))
            || (row.evidence && (!Array.isArray(row.evidence) || row.evidence.length!==3 ||
                row.evidence.some(p=>p.view!=='SILENT' && !link(p.source))))) throw Error();
        if(prior) {
          if(parents.has(prior.id) || Date.parse(row.changed)<Date.parse(prior.changed)) throw Error();
          parents.add(prior.id);
        }
        if(row.state!=='PENDING'){
          if(!prior || !row.support || row.created!==prior.created ||
            Object.keys(draft()).some(k=>row[k as keyof ReturnType<typeof draft>]!==prior[k as keyof ReturnType<typeof draft>]) ||
            JSON.stringify(row.peerNames)!==JSON.stringify(prior.peerNames)) throw Error();
          if(this.outcomes.includes(row.state) && (!(Date.parse(row.observed)>=Date.parse(row.due)
              && Date.parse(row.observed)<=Date.parse(row.changed)) ||
              (row.peerNames && (!row.evidence || peerOutcome(row.evidence,Date.parse(row.created),Date.parse(row.due))!==row.state)))) throw Error();
        }
      }
      if(localStorage.getItem(key)!==null) throw Error();
      localStorage.setItem(key,JSON.stringify(items));
      this.load();
      this.feedback='已恢复 '+items.length+' 个版本，请重新核查来源。';
    } catch {
      this.error='恢复失败。请核对文件格式、版本顺序及证据链接，仅可恢复到空白浏览器。';
    }
  }
  onlyChallenges=false;
  get recentReviews(){
    const now=Date.now(),start=now-7*86400000;
    return this.active.filter(r=>{
      const disputed=r.state==='REJECTED'||r.state==='DISPUTED'||r.state==='WITHDRAWN'||r.state==='MIXED';
      const pending=!this.outcomes.includes(r.state) && r.state!=='WITHDRAWN';
      return (!this.onlyChallenges || disputed) && (Date.parse(r.changed)>=start ||
        pending && Date.parse(r.due)<=now);
    }).sort((a,b)=>Date.parse(b.changed)-Date.parse(a.changed));
  }
  get evidenceGroups(){
    const counts=new Map<string,{label:string;total:number;due:number;onTime:number;sources:Set<string>;families:Set<string>}>();
    for(const r of this.active){
      const topic=r.rule.includes(' · questions-')?r.rule.split(' · ')[2]:r.subject;
      const days=Math.ceil((Date.parse(r.due)-Date.parse(r.created))/86400000);
      const name=[r.created.slice(0,7),topic,days+' 天'].join(' · ');
      const group=counts.get(name)??{label:name,total:0,due:0,onTime:0,sources:new Set<string>(),families:new Set<string>()};
      group.total++;
      if(link(r.source)){
        const url=new URL(r.source);
        group.sources.add(url.hostname);
        group.families.add(JSON.stringify([url.origin,url.pathname,r.version,r.locator]));
      }
      if(Date.parse(r.due)<=Date.now() && r.state!=='WITHDRAWN'){
        group.due++;
        if(this.outcomes.includes(r.state) && r.changed.slice(0,10)===r.due.slice(0,10))group.onTime++;
      }
      counts.set(name,group);
    }
    return [...counts.values()].sort((a,b)=>b.label.localeCompare(a.label));
  }
  get monthly(){
    const groups=new Map<string,{month:string;total:number; due:number; reviewed:number; counts:Map<State,number>}>();
    for (const row of this.active){
      const month=row.created.slice(0,7);
      const g=groups.get(month)??{month,total:0,due:0,reviewed:0,counts:new Map<State,number>()};
      g.total++;
      if(Date.parse(row.due)<=Date.now() && row.state!=='WITHDRAWN'){
        g.due++;
        if(this.outcomes.includes(row.state))g.reviewed++;
      }
      g.counts.set(row.state,(g.counts.get(row.state)??0)+1);
      groups.set(month,g);
    }
    return [...groups.values()].sort((a,b)=>b.month.localeCompare(a.month));
  }
  export() {
    const url=URL.createObjectURL(new Blob([JSON.stringify(this.rows,null,2)],{type:'application/json'}));
    const a=document.createElement('a');a.href=url;a.download='us-research-review.json';a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
}
