#!/usr/bin/env python3
"""Reproducible, file-only macro alert event study; no business database writes.

Inputs are dated observations and a provenance manifest in a JSON cache.
Daily association is reported separately from conservative publication-lag tests.
Threshold candidates/splits are fixed before evaluating the held-out years.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import fisher_exact

SPLITS = {'train': ('2010-01-01','2018-12-31'), 'validation': ('2019-01-01','2022-12-31'),
          'test': ('2023-01-01','2026-10-16')}
GRID = {
 'DGS2': {1:[5,10,15],5:[15,20,35],20:[35,60]},
 'DGS10': {1:[5,10,15],5:[15,20,35],20:[35,60]},
 'DGS30': {1:[5,10,15],5:[15,20,35],20:[35,60]},
 'DCOILBRENTEU': {1:[2,3,5],5:[5,7,12],20:[10,20]},
 'DXY': {1:[0.5,1],5:[1,2,3],20:[3,5]},
}

def load(cache, code):
    p=json.loads((cache/(code+'.json')).read_text())
    s=pd.Series({pd.Timestamp(x['date']):float(x['value']) for x in p['rows']},name=code)
    return s.sort_index()

def period_change(series, days, rate=False):
    # Compute on the source's own observations, before aligning to equity dates.
    return (series.diff(days)*100 if rate else series.pct_change(days,fill_method=None)*100).round(8)

def delayed(series, calendar, sessions):
    # No future/backward fill. At most three calendar days for holiday alignment.
    return series.reindex(calendar, method='ffill', tolerance=pd.Timedelta(days=3)).shift(sessions)

def forward_labels(prices, horizon=5, cutoff=-3):
    future=pd.concat([prices.shift(-i)/prices-1 for i in range(1,horizon+1)],axis=1)
    result=(future.min(axis=1)*100<=cutoff).astype(float)
    result[future.isna().any(axis=1)]=np.nan
    return result

def stats(signal, target):
    valid=signal.notna() & target.notna()
    sig=signal[valid].astype(bool); y=target[valid].astype(bool)
    n=int(sig.sum()); hit=int((sig & y).sum()); total=int(y.sum()); N=int(valid.sum())
    p=hit/n if n else None; base=total/N if N else None
    # Wilson interval is descriptive; block bootstrap below handles temporal clustering.
    if n:
        z=1.96; centre=(p+z*z/(2*n))/(1+z*z/n)
        margin=z*np.sqrt(p*(1-p)/n+z*z/(4*n*n))/(1+z*z/n)
        ci=[centre-margin,centre+margin]
    else: ci=[None,None]
    table=[[hit,n-hit],[total-hit,N-n-total+hit]]
    pv=float(fisher_exact(table,alternative='greater').pvalue) if n and N>n else None
    return dict(valid_days=N,alert_days=n,hits=hit,events=total,precision=p,baseline=base,
                false_alert_days=n-hit,missed_event_days=total-hit,
                non_alert_event_rate=(total-hit)/(N-n) if N>n else None,
                lift=p/base if p is not None and base else None,recall=hit/total if total else None,
                precision_wilson95=ci,fisher_one_sided_p=pv)

def episode_stats(signal,target,gap=5):
    # First alert, then a five-session cooldown; never pick the best day ex post.
    values=signal.to_numpy(dtype=float)
    onset=pd.Series(np.where(np.isnan(values),np.nan,0.),index=signal.index)
    last=-gap-1
    for i in np.flatnonzero(values==1.):
        if i-last>gap:
            onset.iloc[i]=1.; last=i
    return stats(onset,target)

def block_lift_ci(signal,target,seed=70861017,iterations=500,block=20):
    frame=pd.concat([signal,target],axis=1).dropna()
    if len(frame)<block*2: return [None,None]
    a=frame.iloc[:,0].to_numpy().astype(bool); y=frame.iloc[:,1].to_numpy().astype(bool)
    # An all-zero bootstrap of a handful of alerts is not evidence of certainty.
    if int(a.sum())<20 or int((a & y).sum())<5:
        return [None,None]
    rng=np.random.default_rng(seed); lifts=[]; N=len(a)
    for _ in range(iterations):
        starts=rng.integers(0,N,size=(N+block-1)//block)
        idx=np.concatenate([(np.arange(i,i+block)%N) for i in starts])[:N]
        s=a[idx]; v=y[idx]
        if s.sum() and v.mean(): lifts.append(float(v[s].mean()/v.mean()))
    return list(np.quantile(lifts,[.025,.975])) if lifts else [None,None]

def bh_adjust(ps):
    vals=sorted((p,i) for i,p in enumerate(ps) if p is not None)
    out=[None]*len(ps); previous=1.
    for rank in range(len(vals),0,-1):
        p,i=vals[rank-1]; previous=min(previous,p*len(vals)/rank);out[i]=previous
    return out

def evaluate(cache,output):
    output.mkdir(parents=True,exist_ok=True)
    spx=load(cache,'SPX'); fred=load(cache,'SP500')
    overlap=pd.concat([spx,fred],axis=1).dropna()
    max_difference=float((overlap.iloc[:,0]-overlap.iloc[:,1]).abs().max())
    # FRED is the primary benchmark wherever it exists. Preserve and disclose
    # the older internal/Yahoo history and all overlap discrepancies.
    differences=overlap[(overlap.iloc[:,0]-overlap.iloc[:,1]).abs()>.1]
    prices=fred.combine_first(spx).sort_index()
    nasdaq=load(cache,'NASDAQ100').reindex(prices.index)
    raw={k:load(cache,k) for k in GRID}
    # Declaration is persisted before model evaluation, and hashes input files.
    manifest=dict(splits=SPLITS,grid=GRID,primary_target='minimum close return over next 5 US sessions <= -3%',
      publication_lag_sessions={'Treasury':1,'Brent_spot':7,'DXY':1},
      source_overlap_max_abs_difference=max_difference,
      source_overlap_discrepancies=json.loads(differences.reset_index(names='date').to_json(orient='records',date_format='iso')),
      benchmark_source='FRED primary; internal SPX/Yahoo only before 2016-10-17',
      input_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(cache.glob('*.json'))},
      limitations=['Daily series cannot establish minute-level lead or causality.',
        'Historical FRED observations are latest vintage, not a release-time database.',
        '7-session Brent lag is a conservative availability assumption, not recovered publication history.'])
    (output/'specification.json').write_text(json.dumps(manifest,indent=2))
    target=forward_labels(prices); nextday=(prices.shift(-1)/prices-1)*100
    next_target=(nextday<=-1).astype(float);next_target[nextday.isna()]=np.nan
    same=((prices/prices.shift(1)-1)*100<=-1).astype(float);same.iloc[0]=np.nan
    ndtarget=forward_labels(nasdaq,5,-4)
    features={}; contemporaneous={}; candidates=[]
    for code,windows in GRID.items():
        for days,thresholds in windows.items():
            f=period_change(raw[code],days,code.startswith('DGS'))
            aligned=delayed(f,prices.index,0)
            lag=7 if code=='DCOILBRENTEU' else 1
            available=delayed(f,prices.index,lag)
            features[(code,days)]=available
            contemporaneous[(code,days)]=aligned
            for threshold in thresholds:
                key=f'{code}_{days}d_ge_{threshold:g}'
                signal=(available>=threshold).astype(float).where(available.notna())
                association=(aligned>=threshold).astype(float).where(aligned.notna())
                candidates.append((key,signal,association))
    # Correlated tenors count as one rates block in combinations.
    rate=(features[('DGS2',5)]>=20)|(features[('DGS10',5)]>=20)
    oil=features[('DCOILBRENTEU',5)]>=7; dollar=features[('DXY',5)]>=2
    combo_valid=pd.concat([features[('DGS2',5)],features[('DGS10',5)],features[('DCOILBRENTEU',5)],features[('DXY',5)]],axis=1).notna().all(axis=1)
    for key,signal in [('RATES_AND_OIL',rate&oil),('RATES_AND_DXY',rate&dollar),('TWO_OF_THREE',rate.astype(int)+oil.astype(int)+dollar.astype(int)>=2)]:
        candidates.append((key,signal.astype(float).where(combo_valid),None))
    # Existing rules, without pretending that intraday futures = EIA spot.
    oil_current=(features[('DCOILBRENTEU',1)]>=3)|(features[('DCOILBRENTEU',5)]>=7)|(features[('DCOILBRENTEU',20)]>=10)
    rate_current=(features[('DGS10',1)]>=10)|(features[('DGS10',5)]>=20)|(features[('DGS10',20)]>=35)
    valid_current=pd.concat([features[('DCOILBRENTEU',20)],features[('DGS10',20)]],axis=1).notna().all(axis=1)
    candidates.append(('V1_DAILY_OIL_OR_10Y', (oil_current|rate_current).astype(float).where(valid_current),None))
    # A price-only comparator known at the same alert close.
    price_signal=((prices/prices.shift(5)-1)*100<=-2).astype(float).where(prices.shift(5).notna())
    candidates.append(('PRICE_5D_LE_MINUS2',price_signal,None))
    results=[]
    for key,signal,association in candidates:
        splits={}
        for name,(start,end) in SPLITS.items():
            # Purge labels extending beyond a split's boundary.
            price_part=prices.loc[start:end]; y=forward_labels(price_part)
            s=signal.reindex(y.index)
            item=stats(s,y);item['episodes']=episode_stats(s,y)
            item['next_day_loss1']=stats(s,next_target.reindex(y.index).where(y.notna()))
            item['nasdaq5_loss4']=stats(s,ndtarget.reindex(y.index).where(y.notna()))
            if name!='train': item['lift_block95']=block_lift_ci(s,y)
            if association is not None: item['same_day_loss1']=stats(association.reindex(y.index),same.reindex(y.index))
            splits[name]=item
        results.append(dict(rule=key, splits=splits))
    for name in SPLITS:
        q=bh_adjust([r['splits'][name]['fisher_one_sided_p'] for r in results])
        for r,val in zip(results,q): r['splits'][name]['fisher_bh_q']=val
    # Selection uses training only; validation and test do not move thresholds.
    eligible=[r for r in results if r['splits']['train']['episodes']['alert_days']>=20 and not r['rule'].startswith('PRICE')]
    best=max(eligible,key=lambda r:r['splits']['train']['lift'] or 0)
    correlations={}
    for label,window in [('2010_2018',('2010','2018')),('2019_2022',('2019','2022')),('2023_2026',('2023','2026'))]:
        rets=pd.DataFrame({'SPX':prices.pct_change(fill_method=None)*100,'NASDAQ100':nasdaq.pct_change(fill_method=None)*100})
        for code in raw: rets[code]=delayed(period_change(raw[code],1,code.startswith('DGS')),prices.index,0)
        correlations[label]=rets.loc[window[0]:window[1]].corr().round(5).to_dict()
    recent=pd.DataFrame({'SPX':prices,'SPX_return_pct':prices.pct_change(fill_method=None)*100,'NASDAQ100':nasdaq})
    for code in ['DGS2','DGS10','DGS30','DCOILBRENTEU','DXY']:
        recent[code]=raw[code].reindex(recent.index) # no fill in the diagnostic timeline
    result=dict(specification=manifest,selected_on_training=best['rule'],results=results,correlations=correlations,
                recent=json.loads(recent.loc['2026-10-08':].reset_index(names='date').to_json(orient='records',date_format='iso')))
    (output/'results.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    rows=[]
    for r in results:
        for split,m in r['splits'].items():
            rows.append(dict(rule=r['rule'],split=split,**{k:v for k,v in m.items() if not isinstance(v,(dict,list))}))
    # Public summary consists of metrics, not redistributed index history.
    pd.DataFrame(rows).to_json(output/'metrics.json',orient='records',indent=2)
    print('train-selected',best['rule'])
    for r in results:
        if r['rule'] in [best['rule'],'DGS10_1d_ge_10','DGS2_1d_ge_10','DGS30_1d_ge_10','DCOILBRENTEU_1d_ge_3','DXY_1d_ge_1','RATES_AND_OIL','RATES_AND_DXY','TWO_OF_THREE','V1_DAILY_OIL_OR_10Y','PRICE_5D_LE_MINUS2']:
            print(r['rule'],json.dumps(r['splits']))
    print('recent',json.dumps(result['recent']))
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();evaluate(a.cache,a.output)

if __name__=='__main__': main()
