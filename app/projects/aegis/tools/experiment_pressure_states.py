#!/usr/bin/env python3
"""R5: factual pressure states, multi-day declines, hysteresis and workload."""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from evaluate_us_macro_signals import load
from validate_tail_risk import episode_report

PARAMS={'SPX':{'daily':1.,'five':2.,'deep':3.},'NDX':{'daily':1.5,'five':3.,'deep':4.},'SOX':{'daily':3.,'five':6.,'deep':8.}}

def pressure(p,daily,five,multiplier=1.):
    ret1=p.pct_change(fill_method=None)*100
    ret5=p.pct_change(5,fill_method=None)*100
    raw=(ret1<=-daily*multiplier)|(ret5<=-five*multiplier)
    high=(ret1<=-2*daily*multiplier)|(ret5<=-2*five*multiplier)
    quiet=(ret1>-.5*daily*multiplier)&(ret5>-.5*five*multiplier)
    level=[];active=0;quiet_count=0
    for i in range(len(p)):
        if bool(raw.iloc[i]):
            active=max(active,2 if high.iloc[i] else 1);quiet_count=0
        elif active:
            quiet_count=quiet_count+1 if bool(quiet.iloc[i]) else 0
            if quiet_count>=2:active=0;quiet_count=0
        level.append(active)
    state=pd.Series(level,index=p.index,dtype=int)
    opened=(state>0)&(state.shift(1,fill_value=0)==0)
    upgraded=(state==2)&(state.shift(1,fill_value=0)==1)
    resolved=(state==0)&(state.shift(1,fill_value=0)>0)
    return pd.DataFrame({'return1':ret1,'return5':ret5,'raw':raw,'level':state,'opened':opened,'upgraded':upgraded,'resolved':resolved})

def summarize(p,states,deep):
    rep=episode_report(p,states.raw,-deep/100)
    n=rep['episodes'];k=rep['caught_by_breach']
    z=1.96;phat=k/n if n else 0
    centre=(phat+z*z/(2*n))/(1+z*z/n) if n else None
    margin=z*np.sqrt(phat*(1-phat)/n+z*z/(4*n*n))/(1+z*z/n) if n else None
    opens=np.flatnonzero(states.opened.to_numpy());follow=[]
    for i in opens:
        if i+10<len(p):follow.append(float(p.iloc[i+1:i+11].min()/p.iloc[i]-1)<=-deep/100)
    leads=[d['lead_sessions'] for d in rep['details']]
    return {'detection':rep,'coverage_wilson95':[centre-margin,centre+margin] if n else [None,None],
        'at_least_one_session_lead':sum(x is not None and x>=1 for x in leads),
        'opens':int(states.opened.sum()),'upgrades':int(states.upgraded.sum()),'resolves':int(states.resolved.sum()),
        'new_notifications_per_month':float((states.opened.sum()+states.upgraded.sum())/(len(p)/21)),
        'active_days_pct':float((states.level>0).mean()*100),
        'opens_with_complete_future10':len(follow),'opens_followed_by_further_deep_loss_10d':int(sum(follow)),
        'further_deep_loss_rate':sum(follow)/len(follow) if follow else None,
        'interpretation':'A factual pressure warning, not a forecast that every opening is followed by another deep decline.'}

def run(cache,output):
    output.mkdir(parents=True,exist_ok=True)
    spec={'round':'R5','params':PARAMS,'sensitivity_multipliers':[.8,1.,1.2],
        'state':'WATCH if daily loss or five-session loss breaches; HIGH at twice magnitude. Clear after two sessions both windows are better than half their trigger.',
        'notifications':'OPEN, once-only HIGH upgrade, RESOLVE; no repeat notification on unchanged state.',
        'periods':'Main 2019-2026. NDX long history 2000-2026; SOX 2008-2026. Absolute thresholds require no fitting.',
        'evaluation':'Current 20-session peak drawdown event coverage and lead to deeper threshold; independently report subsequent extra10-day losses after notifications.',
        'success':'Default main-period coverage>=90% by deeper breach, >=70% at least1 session lead, <=2 OPEN+UPGRADE/month per asset. Sensitivity coverage>=85%. Long periods and annual workload separately reported, no ex-post best multiplier selection.',
        'input_hashes':{x.name:hashlib.sha256(x.read_bytes()).hexdigest() for x in cache.glob('*.json')}}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    spx=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index().loc['2010':]
    assets={'SPX':spx,'NDX':load(cache,'NASDAQ100'),'SOX':load(cache,'NASDAQSOX')}
    results={}
    for asset,p in assets.items():
        prm=PARAMS[asset];result={}
        for mult in [.8,1.,1.2]:
            states=pressure(p,prm['daily'],prm['five'],mult)
            for label,start in [('main','2019-01-01'),('long','2000-01-01' if asset=='NDX' else '2008-01-01' if asset=='SOX' else '2010-01-01')]:
                idx=p.loc[start:].index
                res=summarize(p.loc[idx],states.loc[idx],prm['deep'])
                res['period']=[str(idx[0].date()),str(idx[-1].date())]
                result[label+'_x'+str(mult)]=res
        states=pressure(p,prm['daily'],prm['five'])
        result['annual']=[]
        for year,s in states.loc['2019':].groupby(states.loc['2019':].index.year):
            result['annual'].append({'year':int(year),'open_upgrade_per_month':float((s.opened.sum()+s.upgraded.sum())/(len(s)/21)),
                                    'active_days_pct':float((s.level>0).mean()*100)})
        result['case_july']=states.loc['2026-07-10':'2026-07-24'].reset_index(names='date').to_dict('records')
        result['case_october']=states.loc['2026-10-05':].reset_index(names='date').to_dict('records')
        for case in ['case_july','case_october']:
            for row in result[case]:row['date']=str(row['date'].date())
        results[asset]=result
        print(json.dumps({'asset':asset,'main':{k:{'coverage':v['detection']['caught_by_breach']/v['detection']['episodes'],
                  'episodes':v['detection']['episodes'],'lead1':v['at_least_one_session_lead']/v['detection']['episodes'],
                  'notifications_month':v['new_notifications_per_month'],'further_deep_loss_rate':v['further_deep_loss_rate']} for k,v in result.items() if k.startswith('main_')}},indent=2),flush=True)
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':results},indent=2,allow_nan=False))

def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();run(a.cache,a.output)
if __name__=='__main__':main()
