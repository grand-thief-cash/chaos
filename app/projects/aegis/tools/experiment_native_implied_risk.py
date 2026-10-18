#!/usr/bin/env python3
"""R8: native Nasdaq implied-risk change, lagged and fitted before test."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from evaluate_us_macro_signals import load,delayed
from experiment_cumulative_pressure import states
from experiment_pressure_states import summarize

def hold_states(raw):
    level=(raw.astype(int).rolling(3,min_periods=1).max()>0).astype(int)
    return pd.DataFrame({'raw':raw,'level':level,'opened':(level>0)&(level.shift(1,fill_value=0)==0),
        'upgraded':False,'resolved':(level==0)&(level.shift(1,fill_value=0)>0)})

def run(cache,output):
    output.mkdir(parents=True,exist_ok=True)
    spec={'round':'R8','asset':'NDX','hypothesis':'Native VXN changes may contain tech risk missing from broad-market VIX.',
        'variants':['R7_BASE','PLUS_VIX','PLUS_VXN'],'fit':'2010-2018 only; freeze implied-vol daily points change95th percentile. Quote availability lag1 equity session.',
        'addon':'lagged positive implied-vol change>=training95th percentile AND Nasdaq last5-session return<0; never blocks existing market warning.',
        'state':'three sessions renewed on new signal, same as R7',
        'success':'NDX >=90% coverage, >=70% with1-session lead, <=2 openings/month, and compare VIX control. No claim of predictive probability.'}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    p=load(cache,'NASDAQ100').loc['2010':]
    base=states(p,2.,1.5,True).raw
    variants={'R7_BASE':base};fits={}
    for code in ['VIX','VXN']:
        raw=load(cache,code).diff()
        change=delayed(raw,p.index,1)
        threshold=float(change.loc[:'2018'].quantile(.95))
        addon=(change>=threshold)&(p.pct_change(5,fill_method=None)<0)
        variants['PLUS_'+code]=base|addon
        fits[code]={'threshold_points':threshold,'first':str(raw.index.min().date()),'last':str(raw.index.max().date())}
    result={}
    for name,raw in variants.items():
        s=hold_states(raw).loc['2019':]
        m=summarize(p.loc[s.index],s,4.)
        m['annual']=[{'year':int(year),'openings_per_month':float(r.opened.sum()/(len(r)/21)),'active_days_pct':float((r.level>0).mean()*100)} for year,r in s.groupby(s.index.year)]
        result[name]=m
        print(json.dumps({name:{'coverage':m['detection']['caught_by_breach']/m['detection']['episodes'],
            'lead1':m['at_least_one_session_lead']/m['detection']['episodes'],
            'openings_month':m['new_notifications_per_month'],'active_days_pct':m['active_days_pct'],
            'further_loss_rate':m['further_deep_loss_rate']}},indent=2))
    (output/'results.json').write_text(json.dumps({'specification':spec,'fits':fits,'variants':result},indent=2,allow_nan=False))

def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();run(a.cache,a.output)
if __name__=='__main__':main()
