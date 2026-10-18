#!/usr/bin/env python3
"""R21: fixed lagged equal/cap divergence ablation using official price indexes."""
from __future__ import annotations
import argparse
import csv
from datetime import datetime,timezone
import hashlib
import io
import json
from pathlib import Path
import numpy as np
import pandas as pd
from compare_us_macro_models import fit_predict,metrics
from evaluate_us_macro_signals import load,delayed,forward_labels,bh_adjust
from experiment_market_transmission import market_data,own_features,TARGETS,FOLDS
from experiment_credit_real_rates import paired_inference
from fetch_us_macro_history import get,save


def divergence_features(equal,cap,calendar):
    pair=pd.concat({'equal':equal,'cap':cap},axis=1).reindex(calendar)
    ratio=pair.equal/pair.cap
    frame=pd.DataFrame(index=calendar)
    for window in [5,20]:
        # A source gap cannot be hidden by dropping dates then counting observations.
        valid=pair.notna().all(axis=1).rolling(window+1).sum()==window+1
        change=ratio.pct_change(window,fill_method=None).where(valid)*100
        frame['equal_relative'+str(window)]=change.shift(1)
        frame['equal_absolute'+str(window)]=change.abs().shift(1)
    return frame


def fetch_equal(output):
    output.mkdir(parents=True,exist_ok=True)
    code='NASDAQNDXE'
    if (output/(code+'.json')).exists():return
    r=get('https://fred.stlouisfed.org/graph/fredgraph.csv',params={
        'id':code,'cosd':'2010-01-01','coed':'2026-10-16'})
    rows=[{'date':v['observation_date'],'value':float(v[code])}
          for v in csv.DictReader(io.StringIO(r.text)) if v.get(code) not in ('','. ','.',None)]
    if not rows:raise ValueError('No official equal-weight price history')
    save(output,code,'FRED / Nasdaq equal-weight PRICE index',rows,r)


def run(cache,equal_cache,registration,output):
    output.mkdir(parents=True,exist_ok=False)
    spec=json.loads(registration.read_text())
    spec['registration_sha256']=hashlib.sha256(registration.read_bytes()).hexdigest()
    spec['input_hashes']={str(p):hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in list(cache.glob('*.json'))+[equal_cache/'NASDAQNDXE.json']}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    prices,market,_=market_data(cache)
    equal=load(equal_cache,'NASDAQNDXE')
    extra=divergence_features(equal,load(cache,'NASDAQ100'),prices.index)
    source={'equal_weight_rows':len(equal),'equal_first':str(equal.index.min().date()),
            'equal_last':str(equal.index.max().date()),'complete_feature_days':int(extra.notna().all(axis=1).sum()),
            'interpretation':'Weighting/style/sector dispersion proxy, not an actual count of advancing constituents.'}
    extra.to_csv(output/'equal_divergence_features.csv')
    result={};records=[];family=[]
    for target,(asset,cutoff) in TARGETS.items():
        p=prices[asset].dropna()
        base=own_features(p).join(market)
        x=base.join(extra)
        annual=[];losses=[]
        for year in FOLDS:
            train=x.join(forward_labels(p.loc[:str(year-1)],5,cutoff).rename('y')).loc[:str(year-1)].dropna()
            test=x.join(forward_labels(p.loc[str(year)],5,cutoff).rename('y')).loc[str(year)].dropna()
            if len(train)<500 or len(test)<20 or train.y.nunique()!=2:
                raise ValueError(('Insufficient shared fold',target,year,len(train),len(test)))
            predictions={}
            for model,cols in [('PRICE_MARKET',list(base)),('PLUS_EQUAL',list(x))]:
                training,pred=fit_predict(train[cols].to_numpy(),train.y.to_numpy(),test[cols].to_numpy())
                predictions[model]=np.clip(pred,1e-9,1-1e-9)
                signal=pred>=np.quantile(training,.95)
                annual.append({'target':target,'year':year,'model':model,'train_days':len(train),'test_days':len(test),
                    'first_date':str(test.index.min().date()),'last_date':str(test.index.max().date()),
                    **metrics(test.y.to_numpy(),pred,signal)})
                records.extend({'target':target,'model':model,'date':str(d.date()),'y':int(y),'probability':float(v)}
                    for d,y,v in zip(test.index,test.y,pred))
            base_loss=(predictions['PRICE_MARKET']-test.y.to_numpy())**2
            new_loss=(predictions['PLUS_EQUAL']-test.y.to_numpy())**2
            losses.extend(new_loss-base_loss)
        comparison=paired_inference(losses,20)
        comparison['annual_wins']=sum(v['brier']<next(b['brier'] for b in annual
            if b['year']==v['year'] and b['model']=='PRICE_MARKET') for v in annual if v['model']=='PLUS_EQUAL')
        result[target]={'comparison':comparison,'annual':annual,
            'baseline_brier':float(np.average([v['brier'] for v in annual if v['model']=='PRICE_MARKET'],
                weights=[v['test_days'] for v in annual if v['model']=='PRICE_MARKET'])),
            'candidate_brier':float(np.average([v['brier'] for v in annual if v['model']=='PLUS_EQUAL'],
                weights=[v['test_days'] for v in annual if v['model']=='PLUS_EQUAL']))}
        family.append((target,comparison['one_sided_improvement_p']))
        print(target,json.dumps(comparison),flush=True)
    qualifying=[]
    for (target,_),q in zip(family,bh_adjust([v for _,v in family])):
        c=result[target]['comparison'];c['bh_q4']=q
        if c['block95'][1]<0 and q<.10 and c['annual_wins']>=5:qualifying.append(target)
    (output/'results.json').write_text(json.dumps({'specification':spec,'source':source,'targets':result,
        'qualifying_targets':qualifying,'declared_criteria_all_met':len(qualifying)>=2 and
            bool(set(qualifying)&{'NDX_4','SOX_8'})},indent=2,allow_nan=False))
    pd.DataFrame(records).to_csv(output/'predictions.csv',index=False)


def main():
    p=argparse.ArgumentParser()
    for name in ['cache','equal-cache','registration','output']:p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--fetch',action='store_true')
    a=p.parse_args()
    if a.fetch:fetch_equal(a.equal_cache)
    run(a.cache,a.equal_cache,a.registration,a.output)


if __name__=='__main__':main()
