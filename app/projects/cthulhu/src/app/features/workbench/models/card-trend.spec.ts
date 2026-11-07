import { cardTrend } from './card-trend';
import { USChartSeries } from './us-risk.model';
describe('Card trend source integrity',()=>{
 const stream=(source:string,values:number[],dates=['2026-11-04','2026-11-05'])=>({source,provider_identity:source,unit:'index_points',points:values.map((value,i)=>({date:dates[i],value,source_at:null,observation_id:String(i),first_seen_at:'',received_at:''}))});
 const chart=(streams:ReturnType<typeof stream>[]):USChartSeries=>({metric:'VIX',frequency:'daily',as_of:'',streams});
 it('keeps a single fresh source and exposes actual dates and values',()=>{
  const x=cardTrend(chart([stream('fred',[90,99]),stream('cboe',[16.61,28.18])]))!;
  expect(x.source).toBe('cboe');expect(x.high).toBe(28.18);expect(x.dots[1].value).toBe(28.18);expect(x.end).toBe('2026-11-05');
 });
 it('handles flat, duplicate and invalid observations without broken geometry',()=>{
  const x=cardTrend(chart([stream('cboe',[20,20,21,NaN],['2026-11-04','2026-11-05','2026-11-05','2026-11-06'])]))!;
  expect(x.dots.length).toBe(2);expect(x.dots[1].value).toBe(21);expect(x.line).not.toContain('NaN');
  expect(cardTrend(chart([stream('cboe',[20,20])]))!.line).not.toContain('NaN');expect(cardTrend(chart([]))).toBeNull();
 });
});
