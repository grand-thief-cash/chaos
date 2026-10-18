#!/usr/bin/env python3
"""R10 audit: separate old warnings, actual notifications and active risk states."""
import argparse
import json
from pathlib import Path
import pandas as pd
from evaluate_us_macro_signals import load,delayed
from experiment_pressure_states import pressure,PARAMS
from experiment_cumulative_pressure import states
from experiment_native_implied_risk import hold_states
from validate_tail_risk import episode_report

def audit(events,st):
    rows=[]
    for ev in events:
        breach=pd.Timestamp(ev['breach_date']);peak=pd.Timestamp(ev['peak_date'])
        window=st.loc[(st.index>peak)&(st.index<=breach)]
        raw=window.index[window.raw]
        notices=window.index[window.opened|window.upgraded]
        i=st.index.get_loc(breach)
        active=bool(st.level.iloc[i]>0);j=i
        if active:
            while j>0 and st.level.iloc[j-1]>0:j-=1
        rows.append({**ev,'first_postpeak_raw':str(raw[0].date()) if len(raw) else None,
            'first_postpeak_notification':str(notices[0].date()) if len(notices) else None,
            'state_active_at_breach':active,'continuous_state_start':str(st.index[j].date()) if active else None,
            'continuous_lead_sessions':i-j if active else None,
            'had_earlier_but_inactive_at_breach':bool(len(raw)>0 and not active)})
    n=len(rows)
    return {'n':n,'ever_warned_since_peak':sum(x['first_postpeak_raw'] is not None for x in rows),
        'active_at_breach':sum(x['state_active_at_breach'] for x in rows),
        'continuous_lead1':sum(x['continuous_lead_sessions'] is not None and x['continuous_lead_sessions']>=1 for x in rows),
        'expired_before_breach':sum(x['had_earlier_but_inactive_at_breach'] for x in rows),'details':rows}

def run(cache,output):
    output.mkdir(parents=True,exist_ok=True)
    spec={'round':'R10','type':'Evaluation audit, not a new optimized model',
        'issue':'A five-session pre-breach matching window can make a later alert appear better than an earlier alert six sessions before breach. Old raw alerts also do not establish a currently active warning.',
        'outputs':['original5-session result preserved','first postpeak raw warning','actual OPEN/UPGRADE','active-at-breach','uninterrupted active-state lead'],
        'policy':'Do not replace failed criteria or claim a gain merely by widening the matching window. Withdraw unsupported R8 incremental-improvement interpretation.'}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    spx=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index().loc['2010':]
    prices={'SPX':spx,'NDX':load(cache,'NASDAQ100').loc['2010':],'SOX':load(cache,'NASDAQSOX').loc['2010':]}
    vix=load(cache,'VIX');result={};case=None
    for asset,p in prices.items():
        prm=PARAMS[asset]
        r5=pressure(p,prm['daily'],prm['five'])
        r7=states(p,2.,prm['daily'],True)
        variants={'R5':r5,'R7':r7}
        if asset=='NDX':
            change=delayed(vix.diff(),p.index,1)
            th=float(change.loc[:'2018'].quantile(.95))
            addon=(change>=th)&(p.pct_change(5,fill_method=None)<0)
            variants['R8_VIX']=hold_states(r7.raw|addon)
        events=episode_report(p.loc['2019':],r7.raw,-prm['deep']/100)['details']
        result[asset]={name:audit(events,st) for name,st in variants.items()}
        print(json.dumps({asset:{name:{k:v for k,v in row.items() if k!='details'} for name,row in result[asset].items()}},indent=2),flush=True)
        if asset=='NDX':
            case=pd.DataFrame({'close':p,'r7_raw':r7.raw,'r7_open':r7.opened,'r7_active':r7.level,
                'r8_raw':variants['R8_VIX'].raw,'r8_open':variants['R8_VIX'].opened,'r8_active':variants['R8_VIX'].level}).loc['2026-02-25':'2026-03-23']
            case=case.reset_index(names='date').to_dict('records')
            for row in case:row['date']=str(row['date'].date())
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':result,'march_case':case},indent=2,allow_nan=False))

def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();run(a.cache,a.output)
if __name__=='__main__':main()
