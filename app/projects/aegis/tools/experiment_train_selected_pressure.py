#!/usr/bin/env python3
"""R6: train-only pressure quantiles; retain failed folds and selection traces."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from evaluate_us_macro_signals import load
from experiment_pressure_states import pressure,summarize,PARAMS

GRID=[.80,.85,.90,.95]

def choose(p,deep):
    train=p.loc['2010':]
    r1=train.pct_change(fill_method=None)*100;r5=train.pct_change(5,fill_method=None)*100
    candidates=[]
    for q in GRID:
        daily=float(-r1.quantile(1-q));five=float(-r5.quantile(1-q))
        if daily<=0 or five<=0:raise ValueError('Adverse quantile is not a loss')
        s=pressure(train,daily,five);m=summarize(train,s,deep)
        n=m['detection']['episodes'];cover=m['detection']['caught_by_breach']/n if n else 0
        lead=m['at_least_one_session_lead']/n if n else 0;freq=m['new_notifications_per_month']
        candidates.append({'q':q,'daily':daily,'five':five,'coverage':cover,'lead1':lead,'notifications_month':freq})
    feasible=[c for c in candidates if c['notifications_month']<=2]
    # Fully declared lexicographic choice uses training episodes only.
    pool=feasible or candidates
    winner=max(pool,key=lambda c:(c['coverage']>=.9 and c['lead1']>=.7,c['lead1'],c['coverage'],-c['notifications_month']))
    return winner,candidates

def simulate_states(p,params_by_date):
    r1=p.pct_change(fill_method=None)*100;r5=p.pct_change(5,fill_method=None)*100
    idx=params_by_date.index
    raw=(r1.reindex(idx)<=-params_by_date.daily)|(r5.reindex(idx)<=-params_by_date.five)
    high=(r1.reindex(idx)<=-2*params_by_date.daily)|(r5.reindex(idx)<=-2*params_by_date.five)
    quiet=(r1.reindex(idx)>-.5*params_by_date.daily)&(r5.reindex(idx)>-.5*params_by_date.five)
    level=[];active=0;count=0
    for d in idx:
        if raw.loc[d]:active=max(active,2 if high.loc[d] else 1);count=0
        elif active:
            count=count+1 if quiet.loc[d] else 0
            if count>=2:active=0;count=0
        level.append(active)
    s=pd.Series(level,index=idx)
    return pd.DataFrame({'raw':raw,'level':s,'opened':(s>0)&(s.shift(1,fill_value=0)==0),
        'upgraded':(s==2)&(s.shift(1,fill_value=0)==1),'resolved':(s==0)&(s.shift(1,fill_value=0)>0)})

def run(cache,output):
    output.mkdir(parents=True,exist_ok=True)
    spec={'round':'R6','training':'2010 to previous year, annual expanding; quantile grid .80/.85/.90/.95 on 1/5-session losses',
        'selection':'Train constraints: <=2 OPEN+UPGRADE/month. Rank complete coverage/lead goals, then lead, coverage, lower workload. Retain all candidates. No test-year labels or prices enter threshold fit.',
        'variants':['FROZEN_2018','ANNUAL_EXPANDING'],'target':'Same R5 20-session peak drawdown crossing definitions',
        'success':'All assets main-period coverage>=90%, at least1-session lead>=70%, <=2 notifications/month. Frozen sensitivity to annual changes reported. This is exploratory historical development, not a pristine holdout.'}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    spx=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index().loc['2010':]
    prices={'SPX':spx,'NDX':load(cache,'NASDAQ100').loc['2010':],'SOX':load(cache,'NASDAQSOX').loc['2010':]}
    results={}
    for asset,p in prices.items():
        idx=p.loc['2019':].index
        fits=[];params=pd.DataFrame(index=idx,columns=['daily','five'],dtype=float)
        for year in range(2019,2027):
            winner,all_candidates=choose(p.loc[:str(year-1)],PARAMS[asset]['deep'])
            params.loc[str(year),:]=[winner['daily'],winner['five']]
            fits.append({'test_year':year,'selected':winner,'candidates':all_candidates})
        frozen=params.copy();frozen.loc[:,:]=[fits[0]['selected']['daily'],fits[0]['selected']['five']]
        variants={}
        for name,x in [('FROZEN_2018',frozen),('ANNUAL_EXPANDING',params)]:
            states=simulate_states(p,x)
            m=summarize(p.loc[idx],states,PARAMS[asset]['deep'])
            m['annual']=[{'year':int(year),'notifications_month':float((s.opened.sum()+s.upgraded.sum())/(len(s)/21)),
                'active_days_pct':float((s.level>0).mean()*100)} for year,s in states.groupby(states.index.year)]
            variants[name]=m
        results[asset]={'fits':fits,'variants':variants}
        print(json.dumps({'asset':asset,'variants':{k:{'coverage':v['detection']['caught_by_breach']/v['detection']['episodes'],
            'lead1':v['at_least_one_session_lead']/v['detection']['episodes'],
            'notifications_month':v['new_notifications_per_month'],'active_days_pct':v['active_days_pct'],
            'further_deep_loss_rate':v['further_deep_loss_rate']} for k,v in variants.items()}},indent=2),flush=True)
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':results},indent=2,allow_nan=False))

def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();run(a.cache,a.output)
if __name__=='__main__':main()
