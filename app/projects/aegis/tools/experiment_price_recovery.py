#!/usr/bin/env python3
"""R11: preserve entries, replace arbitrary expiry with observed price recovery."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from evaluate_us_macro_signals import load,delayed
from experiment_pressure_states import pressure,PARAMS,summarize
from experiment_cumulative_pressure import states
from experiment_native_implied_risk import hold_states
from audit_pressure_state_lifecycle import audit
from validate_tail_risk import episode_report

def recovery_states(p,raw,recovery_fraction=.5):
    raw=raw.reindex(p.index).fillna(False)
    level=[];active=False;anchor=None;low=None;quiet=0
    for i,(d,price) in enumerate(p.items()):
        if not active and raw.loc[d]:
            active=True;anchor=float(p.iloc[max(i-1,0)]);low=float(price);quiet=0
        elif active:
            low=min(low,float(price))
            quiet=0 if raw.loc[d] else quiet+1
            recovered=low+recovery_fraction*max(0.,anchor-low)
            if quiet>=2 and price>=recovered:active=False;quiet=0
        level.append(int(active))
    l=pd.Series(level,index=p.index)
    return pd.DataFrame({'raw':raw,'level':l,'opened':(l>0)&(l.shift(1,fill_value=0)==0),
        'upgraded':False,'resolved':(l==0)&(l.shift(1,fill_value=0)>0)})

def run(cache,output):
    output.mkdir(parents=True,exist_ok=True)
    spec={'round':'R11','hypothesis':'A fixed three-session expiry can resolve an unrecovered pressure episode too early. Keep entry rules unchanged, test price-based recovery.',
        'entry_variants':['R5_FIXED','R8_CUMULATIVE_WITH_VIX'],'exit_variants':{'RECOVER_HALF':.5,'RECOVER_FULL':1.},
        'exit':'Anchor=close preceding OPEN; track subsequent low. Resolve after2 sessions without a new signal and price recovers half/full of anchor-to-low decline.',
        'main':'R5_FIXED or R8 entry + half recovery, full recovery is diagnostic. No new threshold grid.',
        'success':'Lifecycle metrics: active at deeper breach>=90%, uninterrupted >=1-session lead>=70%, <=2 openings/month, <=35% active days. Retain prior matching-window failures, not the old inflated raw-alert lead.'}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    spx=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index().loc['2010':]
    prices={'SPX':spx,'NDX':load(cache,'NASDAQ100').loc['2010':],'SOX':load(cache,'NASDAQSOX').loc['2010':]}
    vix=load(cache,'VIX');out={}
    for asset,p in prices.items():
        prm=PARAMS[asset]
        base=pressure(p,prm['daily'],prm['five']).raw
        hybrid=states(p,2.,prm['daily'],True).raw
        if asset=='NDX':
            ch=delayed(vix.diff(),p.index,1)
            hybrid|=(ch>=ch.loc[:'2018'].quantile(.95))&(p.pct_change(5,fill_method=None)<0)
        events=episode_report(p.loc['2019':],hybrid,-prm['deep']/100)['details']
        variants={}
        for entry,raw in [('R5_FIXED',base),('R8_CUMULATIVE_WITH_VIX',hybrid)]:
            for exit,fraction in [('RECOVER_HALF',.5),('RECOVER_FULL',1.)]:
                state=recovery_states(p,raw,fraction)
                m=summarize(p.loc['2019':],state.loc['2019':],prm['deep'])
                m['lifecycle']=audit(events,state)
                variants[entry+'_'+exit]=m
        out[asset]=variants
        print(json.dumps({'asset':asset,'variants':{k:{'active_coverage':m['lifecycle']['active_at_breach']/m['lifecycle']['n'],
            'continuous_lead1':m['lifecycle']['continuous_lead1']/m['lifecycle']['n'],
            'openings_month':m['new_notifications_per_month'],'active_days_pct':m['active_days_pct']} for k,m in variants.items()}},indent=2),flush=True)
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':out},indent=2,allow_nan=False))

def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();run(a.cache,a.output)
if __name__=='__main__':main()
