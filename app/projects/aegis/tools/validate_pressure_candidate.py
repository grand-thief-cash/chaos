#!/usr/bin/env python3
"""R9 candidate robustness; no new optimization or test-based selection."""
import argparse
import json
from pathlib import Path
import pandas as pd
from evaluate_us_macro_signals import load,delayed
from experiment_cumulative_pressure import states
from experiment_native_implied_risk import hold_states
from experiment_pressure_states import PARAMS,summarize

def run(cache,r7,r8,output):
    output.mkdir(parents=True,exist_ok=True)
    spec={'round':'R9','candidate':'R7 hybrid SPX/SOX; R8 VIX addon NDX. Prefer already-available VIX because VXN has not established unique value.',
        'perturbations':'fixed-price trigger *0.8/1/1.2 for every asset; NDX implied-change q90/q95/q99 and lag1/2. Report all, no best-case promotion.',
        'main':'multiplier1, NDXq95lag1. Same R5/R7 coverage/lead/workload criteria. Sensitivity coverage floor85% as declared in R5.',
        'checks':'Identify the one added early event; list annual events and leave-one-year-out results. Confidence remains limited by about35-38 episodes.'}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    spx=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index().loc['2010':]
    prices={'SPX':spx,'NDX':load(cache,'NASDAQ100').loc['2010':],'SOX':load(cache,'NASDAQSOX').loc['2010':]}
    vix=load(cache,'VIX');results={}
    old=json.loads((r7/'results.json').read_text())['assets']['NDX']['CUSUM_OR_FIXED_DAILY']['detection']['details']
    new=json.loads((r8/'results.json').read_text())['variants']['PLUS_VIX']['detection']['details']
    old_by={x['breach_date']:x for x in old}
    added=[{'before':old_by[x['breach_date']],'after':x} for x in new if x['lead_sessions'] is not None and x['lead_sessions']>=1 and (old_by[x['breach_date']]['lead_sessions'] is None or old_by[x['breach_date']]['lead_sessions']<1)]
    for asset,p in prices.items():
        params=PARAMS[asset];cases=[];default=None
        for mult in [.8,1.,1.2]:
            baseline=states(p,2.,params['daily']*mult,True).raw
            for q in ([.90,.95,.99] if asset=='NDX' else [None]):
                for lag in ([1,2] if asset=='NDX' else [None]):
                    raw=baseline.copy();threshold=None
                    if asset=='NDX':
                        change=delayed(vix.diff(),p.index,lag)
                        threshold=float(change.loc[:'2018'].quantile(q))
                        raw|=(change>=threshold)&(p.pct_change(5,fill_method=None)<0)
                    st=hold_states(raw).loc['2019':]
                    m=summarize(p.loc[st.index],st,params['deep']);d=m['detection'];n=d['episodes']
                    cases.append({'multiplier':mult,'q':q,'lag':lag,'threshold_points':threshold,'n':n,
                        'coverage':d['caught_by_breach']/n,'lead1':m['at_least_one_session_lead']/n,
                        'notifications_month':m['new_notifications_per_month'],'active_days_pct':m['active_days_pct']})
                    if mult==1 and (asset!='NDX' or (q==.95 and lag==1)):default=m
        events=default['detection']['details'];annual=[];dropyear=[]
        for year in range(2019,2027):
            part=[x for x in events if x['breach_date'].startswith(str(year))]
            rest=[x for x in events if not x['breach_date'].startswith(str(year))]
            for rows,dest in [(part,annual),(rest,dropyear)]:
                n=len(rows)
                dest.append({'year':year,'episodes':n,'coverage':sum(x['lead_sessions'] is not None and x['lead_sessions']>=0 for x in rows)/n if n else None,
                    'lead1':sum(x['lead_sessions'] is not None and x['lead_sessions']>=1 for x in rows)/n if n else None})
        results[asset]={'cases':cases,'default':default,'annual_events':annual,'leave_one_year_out':dropyear}
        print(json.dumps({'asset':asset,'worst_sensitivity_coverage':min(x['coverage'] for x in cases),
            'lead1_range':[min(x['lead1'] for x in cases),max(x['lead1'] for x in cases)],
            'notification_range':[min(x['notifications_month'] for x in cases),max(x['notifications_month'] for x in cases)],
            'leave_one_year_out_lead1_min':min(x['lead1'] for x in dropyear)},indent=2),flush=True)
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':results,'ndx_added_early_events':added},indent=2,allow_nan=False))
    print(json.dumps({'ndx_added_early_events':added},indent=2))

def main():
    p=argparse.ArgumentParser()
    for n in ['cache','r7','r8','output']:p.add_argument('--'+n,type=Path,required=True)
    a=p.parse_args();run(a.cache,a.r7,a.r8,a.output)
if __name__=='__main__':main()
