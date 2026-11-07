import { USChartSeries } from './us-risk.model';
export interface CardTrend {line:string;area:string;source:string;start:string;end:string;low:number;high:number;dots:{x:number;y:number;date:string;value:number}[];}
export function cardTrend(data:USChartSeries):CardTrend|null {
  const candidates=data.streams.map(stream=>{
    const byDate=new Map<string,{date:string;value:number}>();
    for(const p of stream.points)if(Number.isFinite(p.value))byDate.set(p.date,{date:p.date,value:p.value});
    return {source:stream.source,points:[...byDate.values()].sort((a,b)=>a.date.localeCompare(b.date))};
  }).filter(s=>s.points.length>=2).sort((a,b)=>b.points[b.points.length-1].date.localeCompare(a.points[a.points.length-1].date)||Number(b.source==='cboe')-Number(a.source==='cboe')||b.points.length-a.points.length);
  if(!candidates.length)return null;
  const stream=candidates[0],p=stream.points,low=Math.min(...p.map(v=>v.value)),high=Math.max(...p.map(v=>v.value));
  const range=high-low,pad=range===0?1:range*.15;
  const dots=p.map((v,i)=>({x:8+i/(p.length-1)*304,y:82-(v.value-low+pad)/(range+pad*2)*68,date:v.date,value:v.value}));
  const line=dots.map(p=>p.x.toFixed(2)+','+p.y.toFixed(2)).join(' ');
  return {line,area:'8,94 '+line+' 312,94',source:stream.source,start:p[0].date,end:p[p.length-1].date,low,high,dots};
}
