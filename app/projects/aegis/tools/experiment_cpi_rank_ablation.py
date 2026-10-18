#!/usr/bin/env python3
"""R29: isolate adaptive alpha and audit matched-exposure budget protection."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from evaluate_us_macro_signals import bh_adjust
from experiment_online_cpi_calibration import aci_bound, event_inference
from experiment_pre_cpi_protection import exposure, sleeve_outcome, summary


def fixed_rank_forecast(frame, start='2020-01-01', end='2025-12-31'):
    frame=frame.sort_index()
    if frame.index.has_duplicates:raise ValueError('Duplicate CPI date')
    out=[]
    for date,row in frame.loc[start:end].iterrows():
        past=frame.loc[frame.index<date]
        if len(past)<8:raise ValueError('Insufficient prior event history')
        q,backstop=aci_bound(-past.minimum_return/past.sigma,float(row.sigma),.05)
        y=float(row.minimum_return)
        out.append({'date':str(date.date()),'model':'FIXED_ALPHA_RANK','quantile05':q,
            'actual_minimum':y,'pinball':(.05-float(y<q))*(y-q),'exceeded':y<q,
            'training_last':str(past.index.max().date()),'training_n':len(past),
            'alpha':.05,'natural_backstop':backstop})
    return pd.DataFrame(out)


def vector_outcome(raw, minimum, weights, cost_bps):
    raw=np.asarray(raw,dtype=float);minimum=np.asarray(minimum,dtype=float)
    weights=np.broadcast_to(np.asarray(weights,dtype=float),raw.shape)
    if np.any((weights<0)|(weights>1)) or cost_bps<0:
        raise ValueError('Invalid unlevered exposure/cost')
    c=cost_bps/10000.
    net=weights*raw-(1-weights)*2*c/(1+c)
    path=np.minimum(weights*minimum-(1-weights)*c,net)
    return {'net_return':net,'path_minimum_return':path,'excess_loss':np.maximum(0.,-path-.01)}


def comparison_stat(frame, index, cost, control):
    part=frame.iloc[index]
    w=part.aci_weight.to_numpy()
    if control=='ORACLE_MEAN':base=np.full(len(part),w.mean())
    elif control=='PRIOR_MEAN':base=part.prior_weight.to_numpy()
    else:raise ValueError('Unknown exposure control')
    candidate=vector_outcome(part.raw_return,part.minimum_return,w,cost)
    baseline=vector_outcome(part.raw_return,part.minimum_return,base,cost)
    return {'excess_delta':float((candidate['excess_loss']-baseline['excess_loss']).mean()),
            'return_delta':float((candidate['net_return']-baseline['net_return']).mean()),
            'candidate_mean_weight':float(w.mean()),'control_mean_weight':float(base.mean())}


def protective_inference(frame, cost, control, block, iterations=1000, seed=18292026):
    n=len(frame)
    if n<block:raise ValueError('Block exceeds event count')
    point=comparison_stat(frame,np.arange(n),cost,control)
    rng=np.random.default_rng(seed);samples=[];returns=[]
    for _ in range(iterations):
        starts=rng.integers(0,n,(n+block-1)//block)
        index=np.concatenate([(s+np.arange(block))%n for s in starts])[:n]
        value=comparison_stat(frame,index,cost,control)
        samples.append(value['excess_delta']);returns.append(value['return_delta'])
    centered=np.asarray(samples)-point['excess_delta']
    return {**point,'block_events':block,'iterations':iterations,
        'excess_delta_block95':[float(x) for x in np.quantile(samples,[.025,.975])],
        'return_delta_block95':[float(x) for x in np.quantile(returns,[.025,.975])],
        'one_sided_lower_excess_p':(1+int(np.sum(centered<=point['excess_delta'])))/(iterations+1),
        'oracle_exposure_reestimated_per_resample':control=='ORACLE_MEAN',
        'scope':'Conditional block resampling of frozen realized forecast paths; no claim of nested model-estimation or unseen-regime uncertainty.'}


def generate_paths(frame, fixed, aci_paths, trades):
    initial=fixed_rank_forecast(frame,'2019-01-01','2019-12-31')
    known=pd.concat([initial,fixed]).sort_values('date')
    data=trades.set_index('date')[['raw_return','minimum_return']].copy()
    aci=aci_paths[aci_paths.model=='ACI_EXPANDING'].set_index('date')
    prior=aci_paths[aci_paths.model=='ACI_EXPANDING_PRIOR_MEAN'].set_index('date')
    fixed=fixed.set_index('date')
    assert data.index.equals(aci.index) and data.index.equals(prior.index)
    data['aci_weight']=aci.weight
    data['prior_weight']=prior.weight
    data['fixed_weight']=exposure(fixed.loc[data.index].quantile05)
    data['fixed_prior_weight']=[float(exposure(known.loc[known.date<d,'quantile05']).mean()) for d in data.index]
    records=[]
    for date,row in data.iterrows():
        weights={'ACI_EXPANDING':row.aci_weight,'ACI_EXPANDING_PRIOR_MEAN':row.prior_weight,
            'ACI_EXPANDING_ORACLE_MEAN':float(data.aci_weight.mean()),
            'FIXED_ALPHA_RANK':row.fixed_weight,'FIXED_ALPHA_RANK_PRIOR_MEAN':row.fixed_prior_weight,
            'FIXED_ALPHA_RANK_ORACLE_MEAN':float(data.fixed_weight.mean()),
            'UNHEDGED':1.,'STATIC_HALF':.5}
        for cost in [0,5,10,25]:
            for model,w in weights.items():
                records.append({'date':date,'model':model,'cost_bps_per_side':cost,
                    **sleeve_outcome(row.raw_return,row.minimum_return,w,cost)})
    return data,pd.DataFrame(records)


def run(r23,r27,registration,output):
    output.mkdir(parents=True,exist_ok=False)
    spec=json.loads(registration.read_text())
    spec['registration_sha256']=hashlib.sha256(registration.read_bytes()).hexdigest()
    paths=[r23/'SPXUSD_windows.csv',r23/'NSXUSD_windows.csv',r23/'event_sleeves.csv',
           r27/'forecasts.csv',r27/'event_sleeves.csv',r27/'specification.json']
    spec['input_hashes']={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    oldf=pd.read_csv(r27/'forecasts.csv');oldp=pd.read_csv(r27/'event_sleeves.csv')
    trades=pd.read_csv(r23/'event_sleeves.csv')
    results={};cal_family=[];protection_family=[];allf=[];allp=[]
    for symbol in ['SPXUSD','NSXUSD']:
        frame=pd.read_csv(r23/(symbol+'_windows.csv'),index_col='date',parse_dates=True)
        fixed=fixed_rank_forecast(frame);aci=oldf[(oldf.symbol==symbol)&(oldf.model=='ACI_EXPANDING')].copy()
        assert fixed.date.tolist()==aci.date.tolist()
        assert np.allclose(fixed.actual_minimum,aci.actual_minimum,rtol=0,atol=1e-14)
        annual=[];cal_summary={}
        for model,f in [('FIXED_ALPHA_RANK',fixed),('ACI_EXPANDING',aci)]:
            cal_summary[model]={'n':len(f),'pinball':float(f.pinball.mean()),
                'breaches':int(f.exceeded.sum()),'mean_bound_pct':float(f.quantile05.mean()*100),
                'backstops':int(f.natural_backstop.sum())}
            for year,v in f.groupby(f.date.str[:4]):
                annual.append({'year':int(year),'model':model,'pinball':float(v.pinball.mean())})
        delta=aci.pinball.to_numpy()-fixed.pinball.to_numpy()
        calibration={str(b):event_inference(delta,b) for b in [3,6,12]}
        cal_family.append((symbol,calibration['6']['one_sided_improvement_p']))
        wins=sum(x['pinball']<next(y['pinball'] for y in annual if y['year']==x['year'] and y['model']=='FIXED_ALPHA_RANK')
                 for x in annual if x['model']=='ACI_EXPANDING')
        source=oldp[(oldp.symbol==symbol)&(oldp.cost_bps_per_side==0)].copy()
        selected=trades[(trades.symbol==symbol)&(trades.model=='UNHEDGED')&(trades.cost_bps_per_side==0)].copy()
        data,p=generate_paths(frame,fixed,source,selected)
        # ACI weights and P&L must remain the already recorded R27 path.
        check=p[(p.model=='ACI_EXPANDING')&(p.cost_bps_per_side==0)].set_index('date')
        original=source[source.model=='ACI_EXPANDING'].set_index('date')
        assert np.allclose(check[['weight','net_return','excess_loss']],original[['weight','net_return','excess_loss']],rtol=0,atol=1e-14)
        protective={};protective_annual=[]
        for cost in [0,5,10,25]:
            protective[str(cost)]={}
            for control in ['PRIOR_MEAN','ORACLE_MEAN']:
                evidence={str(b):protective_inference(data,cost,control,b) for b in [3,6,12]}
                protective[str(cost)][control]=evidence
                if cost==10:protection_family.append((symbol,control,evidence['6']['one_sided_lower_excess_p']))
                for year,part in data.groupby(data.index.str[:4]):
                    protective_annual.append({'year':int(year),'cost':cost,'control':control,
                        **comparison_stat(part,np.arange(len(part)),cost,control)})
        p['symbol']=symbol;allp.append(p);fixed['symbol']=symbol;allf.extend([fixed,aci])
        results[symbol]={'calibration_summary':cal_summary,'calibration_comparison':calibration,
            'calibration_annual':annual,'aci_annual_pinball_wins':wins,
            'protection':protective,'protection_annual':protective_annual,
            'path_summaries':{str(c):{m:summary(v) for m,v in part.groupby('model')}
                              for c,part in p.groupby('cost_bps_per_side')},
            'original_aci_paths_preserved':True}
        print(symbol,json.dumps(cal_summary),flush=True)
    for (symbol,_),q in zip(cal_family,bh_adjust([p for _,p in cal_family])):
        results[symbol]['calibration_comparison']['6']['bh_q2']=q
    for (symbol,control,_),q in zip(protection_family,bh_adjust([p for _,_,p in protection_family])):
        results[symbol]['protection']['10'][control]['6']['bh_q4']=q
    cal_checks=[];protect_checks=[]
    for r in results.values():
        cal_checks.extend([r['calibration_comparison']['6']['bh_q2']<.1,r['aci_annual_pinball_wins']>=4])
        cal_checks.extend(r['calibration_comparison'][str(b)]['block95'][1]<0 for b in [3,6,12])
        for control in ['PRIOR_MEAN','ORACLE_MEAN']:
            protect_checks.append(r['protection']['10'][control]['6']['bh_q4']<.1)
            protect_checks.extend(r['protection']['10'][control][str(b)]['excess_delta_block95'][1]<0 for b in [3,6,12])
            protect_checks.extend(r['protection'][str(c)][control]['6']['excess_delta']<0 for c in [0,5,25])
            # Per-year oracle matching is intentionally re-estimated within year.
            wins=sum(x['excess_delta']<0 for x in r['protection_annual'] if x['cost']==10 and x['control']==control)
            protect_checks.append(wins>=4)
    result={'specification':spec,'assets':results,
        'unique_adaptive_calibration_criteria_met':bool(all(cal_checks)),
        'protective_component_criteria_met':bool(all(protect_checks)),
        'scope':'Exploratory same-history ablation and conditional path bootstrap; original R27 nominal calibration failure remains; no deployment/probability/automatic position action.'}
    (output/'results.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    pd.concat(allf).to_csv(output/'forecasts.csv',index=False)
    pd.concat(allp).to_csv(output/'event_sleeves.csv',index=False)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ['r23','r27','registration','output']:p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args();run(a.r23,a.r27,a.registration,a.output)
