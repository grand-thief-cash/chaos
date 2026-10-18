#!/usr/bin/env python3
"""Independent per-year clock audit before interpreting expanded event results."""
import argparse
import hashlib
import json
from pathlib import Path
import pandas as pd
from evaluate_us_macro_signals import load
from experiment_intraday_cpi_replay import load_histdata,interpret_clock,close_alignment,NY


def run(cache,daily,output):
    output.mkdir(parents=True,exist_ok=False)
    spec={'purpose':'Audit2018clock contradiction using official close returns and independently dated policy announcements, not CPI forecast scores',
        'profiles':['DOCUMENTED_FIXED_EST','NEW_YORK','EU_DST_OFFSET'],
        'selection':'Compare identical official cash dates and adjacent-session returns; preserve tied profiles, use datedFOMCanchors duringUS/EUDSTmismatch to distinguish.',
        'anchors':{'2018-03-21':'14:00','2019-03-20':'14:00','2020-03-23':'08:00','2021-03-17':'14:00'},
        'raw_hashes':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in cache.glob('*.zip')}}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    spx=load(daily,'SP500').combine_first(load(daily,'SPX')).sort_index()
    officials={'SPXUSD':spx,'NSXUSD':load(daily,'NASDAQ100')};results={}
    for symbol,official in officials.items():
        result={}
        for year in range(2018,2022):
            raw,_=load_histdata(cache/(symbol+'_'+str(year)+'.zip'))
            profiles={};tables={}
            for profile in spec['profiles']:
                bars=interpret_clock(raw,profile);aligned=close_alignment(bars,official)
                tables[profile]=pd.DataFrame(aligned['close_pairs']).set_index('date')
                date=next(d for d in spec['anchors'] if d.startswith(str(year)))
                at=pd.Timestamp(date+' '+spec['anchors'][date],tz=NY).tz_convert('UTC')
                r=bars.close.pct_change(fill_method=None)*100
                nearby=r.loc[at-pd.Timedelta(minutes=90):at+pd.Timedelta(minutes=90)].dropna()
                first=r.loc[at:at+pd.Timedelta(minutes=3)].dropna()
                profiles[profile]={'official_return_correlation':aligned['return_correlation'],
                    'event_ny':str(at.tz_convert(NY)),
                    'announcement_first4_bar_absolute_sum_pct':float(first.abs().sum()),
                    'largest5_nearby':[{'bar_ny':str(t.tz_convert(NY)),
                        'minutes_from_announcement':float((t-at).total_seconds()/60),'return_pct':float(nearby.loc[t])}
                        for t in nearby.abs().nlargest(5).index]}
            common=tables[spec['profiles'][0]].index
            for profile in spec['profiles'][1:]:common=common.intersection(tables[profile].index)
            positions=official.index.get_indexer(pd.to_datetime(common))
            adjacent=pd.Series(positions,index=common).diff()==1
            for profile,table in tables.items():
                returns=table.reindex(common).pct_change(fill_method=None)
                error=(returns.provider-returns.official).abs()[adjacent].dropna()*10000
                month=pd.to_datetime(error.index).strftime('%Y-%m')
                profiles[profile]['common_date_mean_absolute_return_error_bp']=float(error.mean())
                profiles[profile]['monthly_error_bp']={m:float(v.mean()) for m,v in error.groupby(month)}
                profiles[profile]['common_adjacent_pairs']=len(error)
            result[str(year)]=profiles
        results[symbol]=result
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':results},indent=2,allow_nan=False))
    print(json.dumps({s:{y:{p:round(v['common_date_mean_absolute_return_error_bp'],3) for p,v in ps.items()}
        for y,ps in years.items()} for s,years in results.items()},indent=2),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ['cache','daily','output']:p.add_argument('--'+n,type=Path,required=True)
    a=p.parse_args();run(a.cache,a.daily,a.output)
