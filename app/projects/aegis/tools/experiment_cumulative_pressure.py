#!/usr/bin/env python3
"""R7: causal one-sided cumulative pressure, motivated by sequential detection."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from evaluate_us_macro_signals import load
from experiment_pressure_states import PARAMS,summarize

GRID=[2.,3.,4.,5.]

def states(p,h,fixed_daily,hybrid):
    r=p.pct_change(fill_method=None)
    sigma=np.sqrt(r.pow(2).ewm(alpha=.06,adjust=False,min_periods=60).mean()).shift(1)
    z=r/sigma
    total=0.;hold=0;levels=[];signals=[];stat=[]
    for d in p.index:
        if pd.isna(z.loc[d]):
            levels.append(0);signals.append(False);stat.append(0.);continue
        total=max(0.,total-z.loc[d]-.25)
        raw=total>=h or (hybrid and r.loc[d]*100<=-fixed_daily)
        stat.append(total)
        if raw:hold=3;total=0.
        else:hold=max(0,hold-1)
        levels.append(int(hold>0));signals.append(bool(raw))
    level=pd.Series(levels,index=p.index)
    return pd.DataFrame({'raw':signals,'level':level,'opened':(level>0)&(level.shift(1,fill_value=0)==0),
        'upgraded':False,'resolved':(level==0)&(level.shift(1,fill_value=0)>0),'cusum':stat})

def select(train,asset,hybrid):
    rows=[]
    for h in GRID:
        s=states(train,h,PARAMS[asset]['daily'],hybrid)
        m=summarize(train,s,PARAMS[asset]['deep']);n=m['detection']['episodes']
        rows.append({'h':h,'coverage':m['detection']['caught_by_breach']/n if n else 0,
            'lead1':m['at_least_one_session_lead']/n if n else 0,'notifications_month':m['new_notifications_per_month']})
    pool=[r for r in rows if r['notifications_month']<=2] or rows
    winner=max(pool,key=lambda c:(c['coverage']>=.9 and c['lead1']>=.7,c['lead1'],c['coverage'],-c['notifications_month']))
    return winner,rows

def run(cache,output):
    output.mkdir(parents=True,exist_ok=True)
    spec={'round':'R7','method':'One-sided CUSUM S=max(0,S-z-.25); z=current return / previous EWMA94 sigma. Reset S on signal. Hold state for3 sessions renewed on signal.',
        'h_grid':GRID,'variants':['CUSUM','CUSUM_OR_FIXED_DAILY'],'training':'2010-2018 only, freeze selected h for2019-2026',
        'selection':'Same training budget/ranking as R6; no test-year selection.',
        'source':'https://www.itl.nist.gov/div898/software/dataplot/refman1/auxillar/cusum.htm',
        'note':'Financial dependence violates textbook iid assumptions; evaluate empirically, do not advertise nominal CUSUM ARL as actual false-alarm probability.',
        'success':'Same independent drawdown goals: >=90% detected by breach, >=70% with>=1 session lead, <=2 OPEN/month. Active-day fraction and subsequent-loss precision reported.'}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    spx=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index().loc['2010':]
    prices={'SPX':spx,'NDX':load(cache,'NASDAQ100').loc['2010':],'SOX':load(cache,'NASDAQSOX').loc['2010':]}
    results={}
    for asset,p in prices.items():
        variants={}
        for hybrid in [False,True]:
            name='CUSUM_OR_FIXED_DAILY' if hybrid else 'CUSUM'
            winner,grid=select(p.loc[:'2018'],asset,hybrid)
            s=states(p,winner['h'],PARAMS[asset]['daily'],hybrid).loc['2019':]
            m=summarize(p.loc[s.index],s,PARAMS[asset]['deep'])
            m['selected']=winner;m['training_candidates']=grid
            variants[name]=m
        results[asset]=variants
        print(json.dumps({'asset':asset,'variants':{k:{'h':v['selected']['h'],'coverage':v['detection']['caught_by_breach']/v['detection']['episodes'],
            'lead1':v['at_least_one_session_lead']/v['detection']['episodes'],'notifications_month':v['new_notifications_per_month'],
            'active_days_pct':v['active_days_pct'],'further_loss_rate':v['further_deep_loss_rate']} for k,v in variants.items()}},indent=2),flush=True)
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':results},indent=2,allow_nan=False))

def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();run(a.cache,a.output)
if __name__=='__main__':main()
