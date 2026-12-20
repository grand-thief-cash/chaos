/** Local, single-reviewer evaluation. Never send the reference set to a model. */
const modes=['RULE','MODEL','REVIEW'] as const;
type Mode=typeof modes[number];
type Claim={key:string;value:string;unit:string;locator:string};
type Prediction={claims:Claim[];wrongMerges:number;criticalErrors:number;cost:number;waitSeconds:number};
type DocumentRow={id:string;source:string;topic:string;category:string;family:string;split:'TRAIN'|'TUNE'|'TEST';
  published:string;retrieved:string|null;available:string|null;failed:boolean;reviewed:string;
  disputed:boolean;rechecked:string|null;gold:Claim[];predictions:Record<Mode,Prediction>};
export const categories=['POLICY','FILING','TABLE','SCAN','NEGATION','CONDITION','REPRINT','MULTIPLE','CORRECTION','NEGATIVE'];
const splits=['TRAIN','TUNE','TEST'];
const stamp=(v:string)=>{
  if(typeof v!=='string'||!/(Z|[+-]\d\d:\d\d)$/.test(v)||!Number.isFinite(Date.parse(v)))throw Error('缺少有效时间或时区');
  return Date.parse(v);
};
const ok=(v:unknown)=>typeof v==='string'&&v.trim().length>0;
const q=(xs:number[],p:number)=>xs.length?[...xs].sort((a,b)=>a-b)[Math.ceil(p*xs.length)-1]:null;
function checkClaim(c:Claim){
  if(!ok(c.key)||![c.value,c.unit,c.locator].every(x=>typeof x==='string'))throw Error('事实字段缺失');
}
function checkPrediction(p:Prediction){
  if(!Array.isArray(p.claims)||![p.wrongMerges,p.criticalErrors].every(n=>Number.isInteger(n)&&n>=0)
    ||![p.cost,p.waitSeconds].every(n=>Number.isFinite(n)&&n>=0))throw Error('预测或成本格式不正确');
  p.claims.forEach(checkClaim);
}
function measure(rows:DocumentRow[],mode:Mode){
  const m={mode,documents:rows.length,received:0,failed:0,available:0,expected:0,claims:0,matched:0,
    joint:0,located:0,duplicate:0,merges:0,critical:0,cost:0,seconds:0};
  const lags:number[]=[];
  for(const row of rows){
    const p=row.predictions[mode];
    if(row.retrieved)m.received++;
    if(row.failed)m.failed++;
    if(row.available){
      m.available++;
      lags.push((stamp(row.available)-stamp(row.published))/1000);
    }
    m.merges+=p.wrongMerges;m.critical+=p.criticalErrors;m.cost+=p.cost;m.seconds+=p.waitSeconds;
    m.expected+=row.gold.length;
    const seen=new Set<string>();
    for(const c of p.claims){
      m.claims++;
      const target=row.gold.find(t=>t.key===c.key);
      if(seen.has(c.key)){m.duplicate++;continue;}
      seen.add(c.key);
      if(!target)continue;
      m.matched++;
      if(target.value===c.value&&target.unit===c.unit)m.joint++;
      if(c.locator===target.locator)m.located++;
    }
  }
  const threshold=m.claims>0&&m.expected>0&&m.joint/m.matched>=.98&&m.matched/m.claims>=.95
    &&m.matched/m.expected>=.90&&m.located===m.claims&&m.critical===0&&m.cost===0;
  return {...m,median:q(lags,.5),p95:q(lags,.95),threshold};
}

export function audit(rows:DocumentRow[]){
  if(!Array.isArray(rows)||!rows.length)throw Error('缺少官方材料清单');
  const ids=new Set<string>(),families=new Map<string,string>(),groups=new Map<string,DocumentRow[]>();
  const times=splits.map(()=>[] as number[]);
  for(const r of rows){
    if(![r.id,r.source,r.topic,r.family].every(ok)||ids.has(r.id)||!categories.includes(r.category)
        ||!splits.includes(r.split)||typeof r.failed!=='boolean'||typeof r.disputed!=='boolean')
      throw Error('标识重复、缺失或分层不正确');
    ids.add(r.id);
    if(families.has(r.family)&&families.get(r.family)!==r.split)throw Error('同一事件家族不能跨集合');
    families.set(r.family,r.split);
    const published=stamp(r.published), reviewed=stamp(r.reviewed);
    if(reviewed<published||reviewed>Date.now()||r.disputed&&(!r.rechecked||stamp(r.rechecked)-reviewed<86400000||stamp(r.rechecked)>Date.now()))
      throw Error('单人争议项须隔日复判');
    if(r.retrieved!==null&&(stamp(r.retrieved)<published||stamp(r.retrieved)>Date.now())
       ||r.available!==null&&(!r.retrieved||r.failed||stamp(r.available)<stamp(r.retrieved)||stamp(r.available)>Date.now()))
      throw Error('材料时序不正确');
    times[splits.indexOf(r.split)].push(published);
    if(!Array.isArray(r.gold)||new Set(r.gold.map((x:Claim)=>x.key)).size!==r.gold.length)throw Error('盲标事实重复');
    r.gold.forEach((c:Claim)=>{checkClaim(c);if(!ok(c.locator))throw Error('盲标缺定位');});
    if(r.category==='NEGATIVE'&&r.gold.length)throw Error('无事件负例不能包含目标事实');
    for(const key of modes){
      const p=r.predictions[key];
      checkPrediction(p);
      if(!r.available&&p.claims.length)throw Error('缺文或失败材料不能计入已抽取事实');
    }
    for(const name of [r.split+' · 全部',r.split+' · '+r.source+' · '+r.topic]){
      const bucket=groups.get(name)??[];bucket.push(r);groups.set(name,bucket);
    }
  }
  let prior=-Infinity;
  for(const timeset of times)if(timeset.length){
    if(Math.min(...timeset)<=prior)throw Error('训练、调参与最终检验的时间必须分开');
    prior=Math.max(...timeset);
  }
  return {count:rows.length,missing:categories.filter(c=>!rows.some(r=>r.category===c)),
    groups:Array.from(groups,([name,items])=>({name,scores:modes.map(mode=>measure(items,mode))}))};
}
