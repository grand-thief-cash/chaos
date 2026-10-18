#!/usr/bin/env python3
"""Frozen R1: expanding-year market/macro ablations, research files only."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from compare_us_macro_models import fit_predict, metrics
from evaluate_us_macro_signals import load, delayed, period_change, forward_labels, stats, episode_stats

TARGETS = {'SPX_2':('SPX',-2), 'SPX_3':('SPX',-3), 'NDX_4':('NDX',-4), 'SOX_8':('SOX',-8)}
FOLDS = list(range(2019,2027))

def market_data(cache):
    p = load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index()
    p = p.loc['2010-01-01':]
    prices = pd.DataFrame({'SPX':p,'NDX':load(cache,'NASDAQ100').reindex(p.index),'SOX':load(cache,'NASDAQSOX').reindex(p.index)})
    m = pd.DataFrame(index=p.index)
    v = load(cache,'VIX')
    # Daily source timestamps do not prove intraday availability: lag by one cash session.
    m['vix_level'] = delayed(v,p.index,1)
    for k in [1,5]:m[f'vix_change_{k}'] = delayed(v.diff(k),p.index,1)
    for asset in ['NDX','SOX']:
        m[f'{asset}_relative5'] = (prices[asset].pct_change(5,fill_method=None)-p.pct_change(5,fill_method=None))*100
    z = pd.DataFrame(index=p.index)
    for code in ['DGS2','DGS10','DCOILBRENTEU','DXY']:
        s=load(cache,code)
        for k in [1,5]:z[f'{code}_{k}'] = delayed(period_change(s,k,code.startswith('DGS')),p.index,7 if code=='DCOILBRENTEU' else 1)
    return prices,m,z

def own_features(p):
    f=pd.DataFrame(index=p.index)
    for k in [1,5,20]:f[f'return{k}']=p.pct_change(k,fill_method=None)*100
    f['vol20']=p.pct_change(fill_method=None).rolling(20).std()*100
    f['drawdown20']=(p/p.rolling(20).max()-1)*100
    return f

def binary_detector(train,test,market=False):
    cols=['return1','return5','drawdown20']
    # Normalize magnitudes using training only, then calibrate the combined score budget.
    def scores(frame):
        signals=[]
        for col in cols:
            scale=max(float((-train[col]).quantile(.95)),.001)
            signals.append(-frame[col]/scale)
        if market:
            for col in ['vix_level','vix_change_1','vix_change_5']:
                scale=max(float(train[col].quantile(.95)),.001)
                signals.append(frame[col]/scale)
        return pd.concat(signals,axis=1).max(axis=1)
    tr=scores(train);te=scores(test)
    thresholds={str(q):float(tr.quantile(q)) for q in [.95,.99]}
    return te,thresholds

def paired_interval(values,seed=18102026,iterations=500):
    a=np.asarray(values);N=len(a);rng=np.random.default_rng(seed)
    estimates=[]
    for _ in range(iterations):
        starts=rng.integers(0,N,size=(N+19)//20)
        idx=np.concatenate([(s+np.arange(20))%N for s in starts])[:N]
        estimates.append(float(a[idx].mean()))
    return [float(x) for x in np.quantile(estimates,[.025,.975])]

def evaluate(cache,output):
    output.mkdir(parents=True,exist_ok=True)
    specification={'round':'R1','targets':TARGETS,'folds':FOLDS,
        'horizon':5,'features':'own returns 1/5/20, vol20, dd20; VIX level/change lag1 and sector relative5; macro original lag assumptions',
        'models':['BASE_RATE','PRICE','PRICE_MACRO','PRICE_MARKET','PRICE_MARKET_MACRO'],
        'detectors':['PRICE_Q95','MARKET_Q95','PRICE_Q99','MARKET_Q99'],
        'selection':'No parameter search; train score quantile .95. Annual complete cases shared by all models. All historical analysis is exploratory.',
        'input_hashes':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in cache.glob('*.json')},
        'primary_success':'PRICE_MARKET improves Brier vs PRICE with block95 upper<0 in at least two targets including NDX/SOX; majority annual wins; alert workload reported. Otherwise continue research.',
        'negative_result_policy':'Retain every target/model/year and do not relax success after seeing outcomes.'}
    # Write specification before computing any results.
    (output/'specification.json').write_text(json.dumps(specification,indent=2))
    prices,market,macro=market_data(cache)
    all_results={};paths=[]
    for name,(asset,cutoff) in TARGETS.items():
        p=prices[asset].dropna()
        own=own_features(p)
        x=own.join(market).join(macro)
        sets={'BASE_RATE':[],'PRICE':list(own),'PRICE_MACRO':list(own)+list(macro),
            'PRICE_MARKET':list(own)+list(market),'PRICE_MARKET_MACRO':list(x)}
        annual=[];preds={n:[] for n in sets};signals={n:[] for n in sets}
        dets={n:[] for n in specification['detectors']};ys=[];dates=[]
        for year in FOLDS:
            train=x.join(forward_labels(p.loc[:str(year-1)],5,cutoff).rename('y')).loc[:str(year-1)].dropna()
            test=x.join(forward_labels(p.loc[str(year)],5,cutoff).rename('y')).loc[str(year)].dropna()
            if len(train)<500 or len(test)<20 or train.y.nunique()<2:raise ValueError((name,year,len(train),len(test)))
            ys.extend(test.y.tolist());dates.extend([str(d.date()) for d in test.index])
            for model,cols in sets.items():
                if cols:
                    pt,pv=fit_predict(train[cols].to_numpy(),train.y.to_numpy(),test[cols].to_numpy())
                    threshold=float(np.quantile(pt,.95));alarm=pv>=threshold
                else:
                    pv=np.full(len(test),train.y.mean());threshold=None;alarm=np.zeros(len(test),bool)
                pv=np.clip(pv,1e-9,1-1e-9)
                annual.append({'year':year,'model':model,'train_days':len(train),'threshold':threshold,**metrics(test.y.to_numpy(),pv,alarm)})
                preds[model].extend(pv.tolist());signals[model].extend(alarm.astype(float).tolist())
            for use_market in [False,True]:
                score,thresholds=binary_detector(train,test,use_market)
                for q in [.95,.99]:
                    key=('MARKET' if use_market else 'PRICE')+('_Q95' if q==.95 else '_Q99')
                    alarm=(score>=thresholds[str(q)]).astype(float)
                    dets[key].extend(alarm.tolist())
        y=np.array(ys);baseline=np.array(preds['PRICE']);summary={}
        for model,values in preds.items():
            pv=np.array(values);delta=(pv-y)**2-(baseline-y)**2
            summary[model]={'brier':float(np.mean((pv-y)**2)),'delta_vs_price':float(delta.mean()),
                'delta_block95':paired_interval(delta),'annual_wins_vs_price':sum(row['brier']<next(a['brier'] for a in annual if a['year']==row['year'] and a['model']=='PRICE') for row in annual if row['model']==model),
                'alerts':stats(pd.Series(signals[model]),pd.Series(y)),
                'episodes':episode_stats(pd.Series(signals[model]),pd.Series(y))}
            paths.extend({'target':name,'model':model,'date':d,'y':int(yy),'probability':float(pp),'signal':int(ss)} for d,yy,pp,ss in zip(dates,y,pv,signals[model]))
        detection={model:{'alert_days':stats(pd.Series(sig),pd.Series(y)),'episodes':episode_stats(pd.Series(sig),pd.Series(y))} for model,sig in dets.items()}
        all_results[name]={'asset':asset,'cutoff':cutoff,'n':len(y),'event_days':int(y.sum()),'period':[dates[0],dates[-1]],'summary':summary,'annual':annual,'detectors':detection}
        print(json.dumps({'target':name,'n':len(y),'event_days':int(y.sum()),'models':{k:{t:v[t] for t in ['brier','delta_vs_price','delta_block95','annual_wins_vs_price']} for k,v in summary.items()}},indent=2),flush=True)
    result={'specification':specification,'targets':all_results}
    (output/'results.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    pd.DataFrame(paths).to_csv(output/'predictions.csv',index=False)

def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();evaluate(a.cache,a.output)
if __name__=='__main__':main()
