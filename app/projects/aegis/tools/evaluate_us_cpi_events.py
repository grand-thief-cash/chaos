"""Event-date analysis using publisher actual/consensus, never monthly-reference dates."""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import fisher_exact, spearmanr
from evaluate_us_macro_signals import load, stats, forward_labels

def cpi_study(cache,output):
    output.mkdir(parents=True,exist_ok=True)
    prices=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index()
    ndx=load(cache,'NASDAQ100')
    dayret=prices.pct_change(fill_method=None)*100
    events={};metadata={}
    for name in ['CPI_RELEASE','CORE_CPI_RELEASE']:
        data=json.loads((cache/(name+'_HISTORY.json')).read_text())
        frame=pd.DataFrame(data['rows']).set_index('date')
        frame.index=pd.to_datetime(frame.index)
        frame=frame.apply(pd.to_numeric,errors='coerce').loc['2010':].dropna(subset=['actual','forecast'])
        frame['surprise']=(frame.actual-frame.forecast).round(6)
        frame['change_vs_previous']=(frame.actual-frame.previous).round(6)
        frame['release_day_return']=dayret.reindex(frame.index)
        frame['next_day_return']=(prices.shift(-1)/prices-1).reindex(frame.index)*100
        future=pd.concat([prices.shift(-i)/prices-1 for i in range(1,6)],axis=1)
        minimum=future.min(axis=1).where(future.notna().all(axis=1))
        frame['next5_min_return']=minimum.reindex(frame.index)*100
        frame['nasdaq_day_return']=ndx.pct_change(fill_method=None).reindex(frame.index)*100
        events[name]=frame
        metadata[name]=dict(count=len(frame),start=str(frame.index.min().date()),end=str(frame.index.max().date()),
          excluded_rows_including_pre2010=len(data['rows'])-len(frame),unmatched_equity_dates=[str(d.date()) for d in frame.index[frame.release_day_return.isna()]],forecasts='retrospective publisher consensus, not a captured pre-release vintage')
    splits={'train':('2010','2018'),'validation':('2019','2022'),'test':('2023','2025')}
    results=[]
    for name,frame in events.items():
        candidates={f'surprise_ge_{t:g}':frame.surprise>=t for t in [.1,.2]}
        candidates.update({f'actual_ge_{t:g}':frame.actual>=t for t in [.3,.4,.5]})
        candidates['rise_vs_previous_ge_0.1']=frame.change_vs_previous>=.1
        for rule,signal in candidates.items():
            per={}
            for label,(start,end) in splits.items():
                f=frame.loc[start:end];s=signal.reindex(f.index).astype(float)
                ret=f.release_day_return
                # Same-day includes the 08:30-to-open gap and cannot be booked after seeing actual.
                same=(ret<=-1).astype(float).where(ret.notna())
                next5=(f.next5_min_return<=-3).astype(float).where(f.next5_min_return.notna())
                m=stats(s,same);m['post_release_close_next5']=stats(s,next5)
                m['mean_release_day_pct']=float(ret[s.astype(bool)].mean()) if s.sum() else None
                m['mean_next_day_pct']=float(f.next_day_return[s.astype(bool)].mean()) if s.sum() else None
                per[label]=m
            results.append(dict(series=name,rule=rule,splits=per))
    correlations={name:{label:float(f.loc[start:end][['surprise','release_day_return']].corr().iloc[0,1]) for label,(start,end) in splits.items()} for name,f in events.items()}
    cases=[]
    headline=events['CPI_RELEASE'];core=events['CORE_CPI_RELEASE']
    for d in ['2021-05-12','2022-06-10','2022-09-13','2022-10-13','2022-11-10','2023-02-14','2024-02-13','2024-04-10','2024-07-11']:
        if pd.Timestamp(d) not in headline.index:continue
        h=headline.loc[d];c=core.loc[d]
        cases.append(dict(date=d,headline_actual=h.actual,headline_forecast=h.forecast,core_actual=c.actual,core_forecast=c.forecast,spx_day=h.release_day_return,spx_next_day=h.next_day_return))
    report=dict(metadata=metadata,results=results,correlations=correlations,cases=cases)
    (output/'cpi_results.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    print(json.dumps(report,indent=2))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--cache',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();cpi_study(args.cache,args.output)
