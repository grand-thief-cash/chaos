#!/usr/bin/env python3
"""R20: frozen conditional event-protection study, including exposure controls."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from evaluate_us_macro_signals import bh_adjust
from experiment_credit_real_rates import paired_inference
from experiment_intraday_cpi_replay import load_histdata,interpret_clock,price_asof,NY
from experiment_pre_cpi_uncertainty import forecast_year


def exposure(quantile,budget=.01):
    q=np.asarray(quantile,dtype=float)
    if np.any(~np.isfinite(q)) or np.any(q>=0):
        raise ValueError('Sizing needs a finite negative loss quantile')
    return np.minimum(1.,budget/np.abs(q))


def sleeve_outcome(raw_return,minimum_return,weight,cost_bps,budget=.01):
    if not 0<=weight<=1 or cost_bps<0 or minimum_return>min(0.,raw_return):
        raise ValueError('Invalid unlevered sleeve/path inputs')
    c=cost_bps/10000
    sell_cost=(1-weight)*c
    total_cost=(1-weight)*2*c/(1+c)
    net_return=weight*raw_return-total_cost
    path_min=min(weight*minimum_return-sell_cost,net_return)
    return {'net_return':net_return,'path_minimum_return':path_min,
            'excess_loss':max(0.,-path_min-budget),'weight':weight,
            'roundtrip_cost':total_cost,'positive_jump_forgone':max(raw_return,0.)*(1-weight)}


def executable_window(bars,date):
    entry=pd.Timestamp(str(date.date())+' 08:25',tz=NY).tz_convert('UTC')
    exit_time=pd.Timestamp(str(date.date())+' 10:00',tz=NY).tz_convert('UTC')
    part=bars.loc[entry-pd.Timedelta(minutes=3):exit_time]
    start=price_asof(part,entry);end=price_asof(part,exit_time)
    if start is None or end is None:return None
    available=part.index+pd.Timedelta(minutes=1)
    path=part[(available>entry)&(available<=exit_time)]
    if len(path)<90:return None
    r=float(end/start-1)
    return {'raw_return':r,'minimum_return':min(0.,float(path.close.min()/start-1),r),
            'entry_reference':start,'exit_reference':end,'observed_minutes':len(path)}


def prior_constant_weight(frame,year,budget=.01):
    _,_,fit=forecast_year(frame,year)
    train=frame.loc[:str(year-1)].query('is_cpi').dropna(subset=['sigma','uncertainty'])
    q=fit['quantiles']['CPI_UNCERTAINTY']*train.sigma*train.uncertainty/fit['training_uncertainty_median']
    return float(exposure(q,budget).mean())


def summary(frame):
    n_tail=max(1,int(np.ceil(.2*len(frame))))
    return {'n':len(frame),'mean_net_return':float(frame.net_return.mean()),
        'worst20_mean_net_return':float(frame.net_return.nsmallest(n_tail).mean()),
        'worst_path_return':float(frame.path_minimum_return.min()),
        'mean_excess_loss':float(frame.excess_loss.mean()),'mean_weight':float(frame.weight.mean()),
        'mean_roundtrip_cost':float(frame.roundtrip_cost.mean()),
        'mean_positive_jump_forgone':float(frame.positive_jump_forgone.mean())}


def return_inference(delta):
    """Returns favor increases; preserve delta/CI while naming both test directions."""
    result=paired_inference(delta,6)
    result['one_sided_decrease_p']=result.pop('one_sided_improvement_p')
    result['one_sided_increase_p']=paired_inference(-np.asarray(delta),6)['one_sided_improvement_p']
    return result


def run(r18,old_cache,new_cache,registration,output):
    output.mkdir(parents=True,exist_ok=False)
    spec=json.loads(registration.read_text())
    spec['registration_sha256']=hashlib.sha256(registration.read_bytes()).hexdigest()
    spec['r18_forecasts_sha256']=hashlib.sha256((r18/'forecasts.csv').read_bytes()).hexdigest()
    spec['input_hashes']={p.name:hashlib.sha256(p.read_bytes()).hexdigest()
        for p in list(old_cache.glob('*_2022.zip'))+list(new_cache.glob('*.zip'))}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    forecasts=pd.read_csv(r18/'forecasts.csv',parse_dates=['date'])
    frozen=json.loads((r18/'results.json').read_text())
    results={};records=[];family=[]
    for symbol in ['SPXUSD','NSXUSD']:
        paths=[old_cache/(symbol+'_2022.zip')]+[new_cache/(symbol+'_'+str(y)+'.zip') for y in [2023,2024,2025]]
        bars=interpret_clock(pd.concat([load_histdata(p)[0] for p in paths]).sort_index(),'EU_DST_OFFSET')
        frame=pd.read_csv(r18/(symbol+'_windows.csv'),index_col='date',parse_dates=True)
        f=forecasts[forecasts.symbol==symbol].pivot(index='date',columns='model',values='quantile05').sort_index()
        windows={};excluded=[]
        for date in f.index:
            w=executable_window(bars,date)
            if w is None:excluded.append(str(date.date()))
            else:windows[date]=w
        prior={y:prior_constant_weight(frame,y,spec['budget']) for y in [2023,2024,2025]}
        oracle={y:float(exposure(f.loc[str(y),'CPI_UNCERTAINTY'],spec['budget']).mean()) for y in [2023,2024,2025]}
        rows=[]
        for date,w in windows.items():
            weights={'UNHEDGED':1.,'STATIC_HALF':.5,'PRIOR_MATCHED':prior[date.year],
                     'ORACLE_MATCHED_DIAGNOSTIC':oracle[date.year]}
            weights.update({m:float(exposure([f.loc[date,m]],spec['budget'])[0]) for m in f.columns})
            for c in spec['cost_bps_per_side']:
                for name,weight in weights.items():
                    rows.append({'date':date,'year':date.year,'symbol':symbol,'cost_bps_per_side':c,
                        'model':name,**w,**sleeve_outcome(w['raw_return'],w['minimum_return'],weight,c,spec['budget'])})
        table=pd.DataFrame(rows).sort_values(['cost_bps_per_side','model','date'])
        records.append(table)
        models={str(c):{m:summary(v) for m,v in block.groupby('model')}
                for c,block in table.groupby('cost_bps_per_side')}
        primary=table[table.cost_bps_per_side==spec['primary_cost_bps_per_side']]
        candidate=primary[primary.model=='CPI_UNCERTAINTY'].set_index('date')
        comparisons={}
        for baseline in ['CPI_UNIFORM','PRIOR_MATCHED','STATIC_HALF','ORACLE_MATCHED_DIAGNOSTIC']:
            b=primary[primary.model==baseline].set_index('date').reindex(candidate.index)
            loss=paired_inference(candidate.excess_loss-b.excess_loss,6)
            returns=return_inference(candidate.net_return-b.net_return)
            annual=[]
            for y in [2023,2024,2025]:
                a=candidate.loc[str(y)];other=b.loc[str(y)]
                annual.append({'year':y,'n':len(a),'excess_loss_delta':float((a.excess_loss-other.excess_loss).mean()),
                    'net_return_delta':float((a.net_return-other.net_return).mean())})
            comparisons[baseline]={'excess_loss':loss,'net_return':returns,'annual':annual,
                'lower_excess_loss_years':sum(x['excess_loss_delta']<0 for x in annual),
                'return_noninferiority_pass':returns['block95'][0]>-.001,
                'mean_weight_difference':float((candidate.weight-b.weight).mean())}
            if baseline in ['CPI_UNIFORM','PRIOR_MATCHED']:
                family.append((symbol,baseline,loss['one_sided_improvement_p']))
        results[symbol]={'models':models,'comparisons_at_10bp':comparisons,
            'prior_matched_annual_weights':prior,'oracle_test_mean_weights_diagnostic':oracle,
            'new_entry_window_exclusions':excluded,
            'inherited_incomplete_cpi_windows':frozen['assets'][symbol]['excluded_cpi_windows'],
            'assessment_scope':'Conditional on observed complete event windows; no full portfolio CAGR or real executable ETF fill claim.'}
        print(symbol,json.dumps({'models_at_10bp':models['10'],'comparisons':comparisons}),flush=True)
    for (symbol,baseline,_),q in zip(family,bh_adjust([r[2] for r in family])):
        results[symbol]['comparisons_at_10bp'][baseline]['excess_loss']['bh_q4']=q
    checks=[]
    for symbol,r in results.items():
        for baseline in ['CPI_UNIFORM','PRIOR_MATCHED']:
            c=r['comparisons_at_10bp'][baseline]
            checks.append(c['excess_loss']['block95'][1]<0 and c['excess_loss']['bh_q4']<.1)
            checks.append(c['return_noninferiority_pass'] and c['lower_excess_loss_years']>=2)
        checks.append(abs(r['comparisons_at_10bp']['PRIOR_MATCHED']['mean_weight_difference'])<=.05)
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':results,
        'declared_criteria_all_met':bool(all(checks))},indent=2,allow_nan=False))
    pd.concat(records).to_csv(output/'event_sleeves.csv',index=False)


def main():
    p=argparse.ArgumentParser()
    for name in ['r18','old-cache','new-cache','registration','output']:
        p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args();run(a.r18,a.old_cache,a.new_cache,a.registration,a.output)


if __name__=='__main__':main()
