import {CommonModule} from '@angular/common';
import {Component} from '@angular/core';
import {FormsModule} from '@angular/forms';

type Revision={company:string;family:string;published:number;available:number;state:string;basis:string;
  low?:number;high?:number;source:string;locator:string};
const types:Record<string,string>={UP:'上调',DOWN:'下调',FLAT:'中点持平',FIRST:'首次',WITHDRAWN:'撤回',
  ONE_SIDE:'单侧',DISPUTED:'有争议',FAILED:'抓取失败',MISSING:'未披露',INCOMPARABLE:'不可比'};
const nyDay=new Intl.DateTimeFormat('sv-SE',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit'});
const calendar=(stamp:number)=>Date.parse(nyDay.format(stamp)+'T00:00:00Z')/86400000;
const amount=(value:string)=>{
  if(!/^-?\d{1,8}(?:\.\d{1,6})?$/.test(value))throw Error('区间端点须为数字，最多 8 位整数及 6 位小数。');
  return Math.round(Number(value)*1e6);
};
function stamp(raw:string){
  const value=Date.parse(raw);
  if(!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?Z$/.test(raw) || !Number.isFinite(value)
      || new Date(value).toISOString().slice(0,10)!==raw.slice(0,10))throw Error('时间请用 UTC，末尾加 Z。');
  return value;
}
function classify(latest:Revision, previous?:Revision){
  if(latest.state!=='RANGE')return {state:latest.state};
  if(!previous || !['RANGE','FIRST'].includes(previous.state) || previous.low==null ||
     previous.available>latest.published || previous.basis!==latest.basis)
    return {state:'INCOMPARABLE'};
  const prior=previous.low!+previous.high!;
  const change=latest.low!+latest.high!-prior;
  return {state:change>0?'UP':change<0?'DOWN':'FLAT',delta:change/2e6,
    relative:prior>0?100*change/prior:null,priorWidth:(previous.high!-previous.low!)/1e6,
    width:(latest.high!-latest.low!)/1e6};
}

export function guidance(roster:string,raw:string,cutoff:string,scope:string){
  const end=stamp(cutoff);
  if(end>Date.now())throw Error('不能使用未来截点。');
  const members=roster.trim().toUpperCase().split(/[\s,]+/);
  if(new Set(members).size!==members.length || members.length>1000 ||
     members.some(id=>!/^[A-Z0-9._-]{1,30}$/.test(id)))throw Error('请提供不重复的成员编号，最多 1,000 家。');
  if(raw.length>1000000)throw Error('输入过大，请按单一指标拆分。');
  const book=new Map<string,Map<string,Revision>>();
  for(const id of members)book.set(id,new Map());
  for(const line of raw.trim().split(/\r?\n/).filter(x=>x.trim())){
    const fields=line.split('|').map(v=>v.trim());
    const [name,family,release,seen,state,basis,low,high,source,locator]=fields;
    const company=name.toUpperCase();
    const events=book.get(company);
    if(!events || !family || fields.length!==10 || !locator || !/^https:\/\/[^\s]+$/.test(source))
      throw Error('每行需要名单内成员、事件编号、时间、类型、口径、上下界、原文链接和定位，共 10 列。');
    const url=new URL(source);
    if(url.username || url.password || !basis ||
       !['RANGE','WITHDRAWN','FIRST','DISPUTED','INCOMPARABLE','ONE_SIDE','FAILED'].includes(state))
      throw Error('请检查原文链接、口径或披露类型。');
    const row:Revision={company,family,published:stamp(release),available:stamp(seen),state,basis,source,locator};
    if(row.available<row.published)throw Error('可用时间不能早于发布时间。');
    if(row.available>end)continue;
    if(state==='RANGE' || state==='FIRST' && (low || high)){
      row.low=amount(low);row.high=amount(high);
      if(row.high<row.low)throw Error('上界不能小于下界。');
    }
    const prev=events.get(family);
    if(prev && (prev.published!==row.published || prev.available===row.available && JSON.stringify(prev)!==JSON.stringify(row)))
      throw Error('同一事件的首发时间或同版本内容冲突。');
    if(!prev || prev.available<row.available)events.set(family,row);
  }
  const counts:Record<string,number>={};
  for(const key of Object.keys(types))counts[key]=0;
  const details=members.map(company=>{
    const rows=Array.from(book.get(company)!.values()).sort((a,b)=>b.published-a.published);
    const [last,previous]=rows;
    if(!last || calendar(end)-calendar(last.published)>=28){
      counts['MISSING']++;return {company,state:'MISSING',last:undefined,previous:undefined,change:undefined};
    }
    if(previous?.published===last.published)throw Error('同一公司存在并列最新事件，请合并同源证据。');
    const change=classify(last,previous);
    counts[change.state]++;
    return {company,state:change.state,last,previous,change};
  });
  const valid=counts['UP']+counts['DOWN']+counts['FLAT'];
  return {details,counts,valid,total:members.length,coverage:100*valid/members.length,
    diffusion:valid?100*(counts['UP']-counts['DOWN'])/valid:null,
    sufficient:valid*5>=members.length && valid>=(scope==='sector'?5:50)};
}

@Component({standalone:true,selector:'app-us-guidance',imports:[CommonModule,FormsModule],
  templateUrl:'./us-guidance.html',styleUrls:['./us-review.scss']})
export class USGuidance {
  readonly names=types;
  roster='';
  cutoff='';
  scope='market';
  rows='';
  error='';
  result?:ReturnType<typeof guidance>;
  reset(){this.error='';this.result=undefined;}
  calculate(){
    this.reset();
    try {this.result=guidance(this.roster,this.rows,this.cutoff,this.scope);}
    catch(error){this.error=error instanceof Error?error.message:'请检查输入。';}
  }
  demo(){
    if(this.roster || this.rows || this.cutoff)return;
    this.scope='market';
    this.roster='A B C D E F G H I J';
    this.cutoff='2026-11-30T21:30Z';
    const lines:string[]=[];
    for(const [index,id] of this.roster.split(' ').entries()){
      if(id==='I')continue;
      if(index<7)lines.push(id+'|1|2026-08-01T10:00Z|2026-08-01T11:00Z|RANGE|FY26_USD_EPS|1|3|https://example.org/'+id+'|表1');
      const state=index<6?'RANGE':id==='G'?'WITHDRAWN':id==='H'?'FIRST':'FAILED';
      const bounds=index<3?'2|4':index<5?'0|2':index===5?'1|3':'|';
      lines.push(id+'|2|2026-11-20T10:00Z|2026-11-20T11:00Z|'+state+'|FY26_USD_EPS|'+bounds+'|https://example.org/'+id+'|表2');
    }
    this.rows=lines.join('\n');
    this.calculate();
  }
}
