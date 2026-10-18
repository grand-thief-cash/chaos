#!/usr/bin/env python3
"""R14: known event dates and next-day loss sizing, without knowing CPI results."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import binomtest
from evaluate_us_macro_signals import bh_adjust, load
from experiment_cpi_event_timing import consensus_events, parse_nowcast_archive
from experiment_credit_real_rates import paired_inference


def risk_scale(prices):
    r=prices.pct_change(fill_method=None)
    return r,np.sqrt(r.pow(2).ewm(alpha=.06,adjust=False,min_periods=60).mean()).shift(1).clip(lower=1e-6)


def event_multiplier(residuals,event_flags,prior=60):
    f=pd.DataFrame({'z':residuals,'event':event_flags}).dropna()
    base=float(np.mean(f.z**2))
    event=f.loc[f.event.astype(bool),'z']
    if event.empty:
        return 1.
    # Sixty pseudo-events with the general conditional variance; no test observations.
    variance=(float(np.sum(event**2))+prior*base)/(len(event)+prior)
    return max(1.,float(np.sqrt(variance/max(base,1e-12))))


def run(cache,nowcast,output):
    output.mkdir(parents=True,exist_ok=True)
    spec={'round':'R14','question':'Can an event calendar improve next-day conditional loss sizing before CPI is known?',
          'base':'EWMA94, empirical5th-percentile of standardized training innovations; annual expanding to2018 then2019-2026',
          'event_adjustment':'RMS standardized CPI-day return / RMS all-day return, variance shrinkage60 pseudo-events, multiplier>=1; only prior-year observations',
          'sensitivity_priors':[0,60,120],'primary_prior':60,
          'availability':'forecast at preceding cash close; never use actual/forecast CPI values in multiplier',
          'evaluation':'same daily dates; event-day subset separate; paired20-session all-days and6-event event-days bootstrap1000; BH3 event-day primary comparisons',
          'success':'event-day pinball lower95upper<0 and BHq<.10 in2 assets includingtech, majorityannualwins; report event-tail coverage and interval width; sensitivitycannotreplaceprimary',
          'calendar_limitation':'historical dates reconstructed from release archives, not complete advance calendar vintages; rescheduling not demonstrated point-in-time',
          'hashes':{'nowcast':hashlib.sha256(nowcast.read_bytes()).hexdigest()}}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    model,_=parse_nowcast_archive(json.loads(nowcast.read_text()))
    releases=model.index.union(consensus_events(cache).index).sort_values()
    spx=load(cache,'SP500').combine_first(load(cache,'SPX')).sort_index().loc['2010':]
    results,rows,family={},{},[]
    for asset,p in {'SPX':spx,'NDX':load(cache,'NASDAQ100').loc['2010':],
                    'SOX':load(cache,'NASDAQSOX').loc['2010':]}.items():
        p=p.dropna();r,sigma=risk_scale(p)
        f=pd.DataFrame({'r':r,'sigma':sigma,'event':p.index.isin(releases)}).dropna()
        residuals=f.r/f.sigma
        forecasts=[];annual=[]
        for year in range(2019,2027):
            train=f.loc[:str(year-1)];test=f.loc[str(year):str(year)]
            z=residuals.reindex(train.index);q=float(z.quantile(.05))
            factors={prior:event_multiplier(z,train.event,prior) for prior in [0,60,120]}
            base=q*test.sigma.to_numpy();actual=test.r.to_numpy();event=test.event.to_numpy()
            loss0=(.05-(actual<base))*(actual-base)
            for name,prior in [('EWMA',None),('EVENT_PRIOR0',0),('EVENT_PRIOR60',60),('EVENT_PRIOR120',120)]:
                factor=1. if prior is None else factors[prior]
                adjusted=base*np.where(event,factor,1.)
                loss=(.05-(actual<adjusted))*(actual-adjusted)
                annual.append({'year':year,'model':name,'train_event_days':int(train.event.sum()),
                               'multiplier':factor,'n':len(test),'event_days':int(event.sum()),
                               'event_pinball':float(loss[event].mean()),'all_pinball':float(loss.mean())})
                forecasts.extend({'date':str(d.date()),'model':name,'event':bool(e),'actual':float(a),
                                  'var05':float(v),'loss':float(l),'base_loss':float(b)}
                                 for d,e,a,v,l,b in zip(test.index,event,actual,adjusted,loss,loss0))
        table=pd.DataFrame(forecasts);summary={}
        for name in table.model.unique():
            t=table[table.model==name];groups={}
            for label,sub in [('all',t),('cpi',t[t.event]),('non_cpi',t[~t.event])]:
                e=(sub.actual<sub.var05)
                groups[label]={'n':len(sub),'pinball':float(sub.loss.mean()),
                               'exceedance_rate':float(e.mean()),
                               'coverage_binomial_p':float(binomtest(int(e.sum()),len(sub),.05).pvalue),
                               'mean_loss_quantile_pct':float(sub.var05.mean()*100),
                               'paired_delta':paired_inference(sub.loss-sub.base_loss,6 if label=='cpi' else 20)}
            summary[name]={'groups':groups,'annual_event_wins':sum(
                x['event_pinball'] < next(y['event_pinball'] for y in annual if y['year']==x['year'] and y['model']=='EWMA')
                for x in annual if x['model']==name)}
        family.append((asset,summary['EVENT_PRIOR60']['groups']['cpi']['paired_delta']['one_sided_improvement_p']))
        results[asset]={'summary':summary,'annual':annual}
        rows[asset]=forecasts
        print(asset,json.dumps({n:v for n,v in summary.items() if n in ['EWMA','EVENT_PRIOR60']}),flush=True)
    for (asset,_),q in zip(family,bh_adjust([x[1] for x in family])):
        results[asset]['summary']['EVENT_PRIOR60']['groups']['cpi']['paired_delta']['bh_q3']=q
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':results},indent=2,allow_nan=False))
    (output/'forecasts.json').write_text(json.dumps(rows,allow_nan=False))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--cache',type=Path,required=True)
    parser.add_argument('--nowcast',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    a=parser.parse_args();run(a.cache,a.nowcast,a.output)


if __name__=='__main__':main()
