#!/usr/bin/env python3
"""R4 robustness: block lengths, matched forecast dates and alert episode latency."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from evaluate_us_macro_signals import load

def block_interval(values,block,seed=18102026,iterations=1000):
    a=np.asarray(values);N=len(a);rng=np.random.default_rng(seed);out=[]
    for _ in range(iterations):
        starts=rng.integers(0,N,size=(N+block-1)//block)
        ix=np.concatenate([(i+np.arange(block))%N for i in starts])[:N]
        out.append(float(a[ix].mean()))
    return [float(x) for x in np.quantile(out,[.025,.975])]

def episode_report(p,alerts,cutoff,gap=20,coverage=None):
    dd=p/p.rolling(20).max()-1
    crossed=(dd<=cutoff)&(dd.shift(1)>cutoff)
    candidates=np.flatnonzero(crossed.to_numpy());episodes=[];excluded=[];last=-gap-1
    sig=alerts.reindex(p.index).astype('boolean').fillna(False).to_numpy(dtype=bool)
    alert_starts=[];previous=-6
    for i in np.flatnonzero(sig):
        if i-previous>5:alert_starts.append(i);previous=i
    for i in candidates:
        if i-last<=gap:continue
        last=i
        peak=max(0,i-19)+int(np.argmax(p.iloc[max(0,i-19):i+1].to_numpy()))
        left=max(peak+1,i-5);right=min(i+4,len(p))
        if right<i+4 or (coverage is not None and not coverage.reindex(p.index).astype('boolean').fillna(False).iloc[left:right].all()):
            excluded.append(str(p.index[i].date()));continue
        hits=[j for j in range(left,right) if sig[j]]
        first=hits[0] if hits else None
        episodes.append({'breach_date':str(p.index[i].date()),'peak_date':str(p.index[peak].date()),
                         'first_alert_date':str(p.index[first].date()) if first is not None else None,
                         'lead_sessions':int(i-first) if first is not None else None})
    leads=[e['lead_sessions'] for e in episodes if e['lead_sessions'] is not None]
    months=len(p)/21
    return {'episodes':len(episodes),'caught_by_breach':sum(x is not None and x>=0 for x in [e['lead_sessions'] for e in episodes]),
        'caught_within_three_sessions':len(leads),'median_lead_sessions':float(np.median(leads)) if leads else None,
        'new_alerts_per_month':len(alert_starts)/months,'alert_days_pct':float(sig.mean()*100),'details':episodes,'excluded_incomplete_windows':excluded,
        'meaning':'Labels identify current 20-session peak drawdown crossings; same-day detection is not advance prediction.'}

def run(cache,r1,r3,output):
    output.mkdir(parents=True,exist_ok=True)
    specification={'round':'R4','hypothesis':'R3 EWMA quantile improvement persists at block5/20/60; compare FHS five-day probabilities to R1 price on identical dates; test daily shock detection separately.',
        'alert':'Daily return breaches previous close EWMA conditional5% loss quantile. Fixed absolute daily loss baseline SPX1%, NDX1.5%, SOX3%.',
        'episodes':'20-session drawdown crossing SPX3%, NDX4%, SOX8%, 20-session cooldown. First alert from peak, at most5 sessions before and3 after breach.',
        'success':'Each EWMA quantile loss interval upper<0 for all block lengths; daily alert workload<=2 new per month and >=80% drawdown episodes caught by breach. Retain failures; do not redefine same-day detection as prediction.'}
    (output/'specification.json').write_text(json.dumps(specification,indent=2))
    forecasts=json.loads((r3/'forecasts.json').read_text());old=pd.read_csv(r1/'predictions.csv')
    results={}
    for asset,code,cross,daycut in [('SPX','SP500',-.03,-.01),('NDX','NASDAQ100',-.04,-.015),('SOX','NASDAQSOX',-.08,-.03)]:
        selected={m:pd.DataFrame([r for r in forecasts if r['asset']==asset and r['model']==m]).set_index('date') for m in ['ROLLING252','EWMA94','VIX_CALIBRATED']}
        base=selected['ROLLING252'];robust={};matched={}
        for model in ['EWMA94','VIX_CALIBRATED']:
            f=selected[model];delta=(f.loss-base.loss).to_numpy()
            robust[model]={str(b):block_interval(delta,b) for b in [5,20,60]}
            for cut,target in ([('-2','SPX_2'),('-3','SPX_3')] if asset=='SPX' else [('-4','NDX_4')] if asset=='NDX' else [('-8','SOX_8')]):
                older=old[(old.target==target)&(old.model=='PRICE')].set_index('date')
                idx=f.index.intersection(older.index)
                y=np.array([f.at[d,'y5'][cut] for d in idx]);assert np.array_equal(y,older.loc[idx,'y'].to_numpy())
                pr=np.array([f.at[d,'p5'][cut] for d in idx]);ref=older.loc[idx,'probability'].to_numpy()
                delta=(pr-y)**2-(ref-y)**2
                matched[model+'_'+target]={'n':len(idx),'brier':float(np.mean((pr-y)**2)),'price_brier':float(np.mean((ref-y)**2)),
                    'delta_block95':block_interval(delta,20)}
        p=load(cache,code)
        if asset=='SPX':p=p.combine_first(load(cache,'SPX')).sort_index()
        # Alerts are on the return date; the forecast was known at the preceding close.
        ew=selected['EWMA94']
        origin=pd.to_datetime(ew.index)
        pos=p.index.get_indexer(origin)
        return_dates=p.index[pos+1]
        alarms=pd.Series(ew.actual.to_numpy()<ew.var05.to_numpy(),index=return_dates)
        eval_p=p.loc[return_dates.min():return_dates.max()]
        fixed=eval_p.pct_change(fill_method=None)<=daycut
        # The last five origins of every year were purged from forecasts. Exclude crossings
        # without observations around them equally in both detectors rather than inventing alerts.
        coverage=pd.Series(False,index=eval_p.index);coverage.loc[return_dates]=True
        ew_report=episode_report(eval_p,alarms,cross,coverage=coverage)
        fixed_report=episode_report(eval_p,fixed & coverage,cross,coverage=coverage)
        results[asset]={'quantile_block_sensitivity':robust,'five_day_vs_price':matched,
            'detection':{'EWMA_SHOCK':ew_report,'FIXED_DAILY':fixed_report},
            'forecast_coverage_days':int(coverage.sum()),'price_days':len(eval_p)}
        print(json.dumps({asset:{'robust':robust,'matched':matched,'detection':{k:{q:v[q] for q in ['episodes','caught_by_breach','median_lead_sessions','new_alerts_per_month']} for k,v in results[asset]['detection'].items()}}},indent=2),flush=True)
    (output/'results.json').write_text(json.dumps({'specification':specification,'assets':results},indent=2,allow_nan=False))

def main():
    p=argparse.ArgumentParser()
    for n in ['cache','r1','r3','output']:p.add_argument('--'+n,type=Path,required=True)
    a=p.parse_args();run(a.cache,a.r1,a.r3,a.output)
if __name__=='__main__':main()
