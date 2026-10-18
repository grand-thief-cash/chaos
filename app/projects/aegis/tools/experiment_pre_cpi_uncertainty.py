#!/usr/bin/env python3
"""R18: preregistered pre-announcement loss-sizing and fixed-rule replication."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import binomtest
from evaluate_us_macro_signals import bh_adjust,load
from experiment_cpi_event_timing import parse_nowcast_archive
from experiment_credit_real_rates import paired_inference
from experiment_intraday_cpi_replay import load_histdata,interpret_clock,price_asof,replay,close_alignment,NY


def prior_uncertainty(events,window=12):
    squared=events[['headline_surprise','core_surprise']].pow(2).mean(axis=1)
    return np.sqrt(squared.rolling(window,min_periods=window).mean().shift(1))


def prior_close_sigma(prices,calendar):
    r=prices.pct_change(fill_method=None)
    sigma=np.sqrt(r.pow(2).ewm(alpha=.06,adjust=False,min_periods=60).mean())
    # Calendar may contain a release on a non-cash day; strictly earlier close.
    loc=sigma.index.searchsorted(calendar,side='left')-1
    return pd.Series([float(sigma.iloc[i]) if i>=0 else np.nan for i in loc],index=calendar)


def window_target(bars,release):
    part=bars.loc[release-pd.Timedelta(minutes=10):release+pd.Timedelta(minutes=90)]
    ref=price_asof(part,release)
    end=release+pd.Timedelta(minutes=90)
    available=part.index+pd.Timedelta(minutes=1)
    future=part[(available>release)&(available<=end)]
    if ref is None or len(future)<85 or price_asof(part,end) is None:
        return None
    return {'minimum_return':min(0.,float(future.close.min()/ref-1)),
            'window_return':float(price_asof(part,end)/ref-1),'reference':ref,'n_minutes':len(future)}


def forecast_year(frame,year):
    train=frame.loc[:str(year-1)]
    test=frame.loc[str(year):str(year)].query('is_cpi').dropna(subset=['uncertainty','sigma'])
    general=train[~train.is_cpi].dropna(subset=['sigma','minimum_return'])
    events=train[train.is_cpi].dropna(subset=['sigma','uncertainty','minimum_return'])
    if len(events)<8 or len(general)<100:
        raise ValueError(('Insufficient initial training observations',year,len(events),len(general)))
    center=max(float(events.uncertainty.median()),1e-9)
    event_ratio=events.uncertainty/center
    q={
        'GENERAL_EWMA':float((general.minimum_return/general.sigma).quantile(.05)),
        'CPI_UNIFORM':float((events.minimum_return/events.sigma).quantile(.05)),
        'CPI_UNCERTAINTY':float((events.minimum_return/(events.sigma*event_ratio)).quantile(.05)),
    }
    predictions=pd.DataFrame(index=test.index)
    for name,value in q.items():
        predictions[name]=value*test.sigma
        if name=='CPI_UNCERTAINTY':predictions[name]*=test.uncertainty/center
    fit={'year':year,'training_end':str(train.index[-1].date()),'train_cpi':len(events),
         'train_control':len(general),'test_cpi':len(test),'training_uncertainty_median':center,
         'quantiles':q}
    return test,predictions,fit


def summarize_replication(records):
    result={}
    for delay in [0,15,30]:
        r=[x for x in records if x['delay']==delay and x['complete']]
        breaches=[x for x in r if x['deep_breach_ny'] is not None]
        notices=[x for x in r if x['notification_ny'] is not None]
        result[str(delay)]={'n_events':len(r),'notifications':len(notices),'deep_events':len(breaches),
            'truly_early_notifications':sum(x['before_deep_breach'] for x in breaches),
            'deep_breach_preceded_or_coincided_with_notice':sum(not x['before_deep_breach'] for x in breaches),
            'event_dates':[x['date'] for x in breaches]}
    return result


def run(old_cache,new_cache,daily,nowcast,registration,output):
    output.mkdir(parents=True,exist_ok=True)
    spec=json.loads(registration.read_text())
    spec['registration_sha256']=hashlib.sha256(registration.read_bytes()).hexdigest()
    spec['nowcast_sha256']=hashlib.sha256(nowcast.read_bytes()).hexdigest()
    spec['input_hashes']={p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in list(old_cache.glob('*_2022.zip'))+list(new_cache.glob('*.zip'))}
    spec['literature_distinction']='Prior forecast RMSE is not the investor-attention measure in Kroner2025; that paper explicitly separates attention from uncertainty.'
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    events,_=parse_nowcast_archive(json.loads(nowcast.read_text()))
    uncertainty=prior_uncertainty(events)
    spx=load(daily,'SP500').combine_first(load(daily,'SPX')).sort_index().loc['2010':]
    official={'SPXUSD':spx,'NSXUSD':load(daily,'NASDAQ100').loc['2010':]}
    results={};family=[];all_predictions=[]
    for symbol in ['SPXUSD','NSXUSD']:
        paths=[old_cache/(symbol+'_2022.zip')]+[new_cache/(symbol+'_'+str(year)+'.zip') for year in [2023,2024,2025]]
        pieces=[];audits={}
        for path in paths:
            bars,audit=load_histdata(path);pieces.append(bars);audits[path.name]=audit
        bars=interpret_clock(pd.concat(pieces).sort_index(),'EU_DST_OFFSET')
        alignment={}
        for year in [2022,2023,2024,2025]:
            aligned=close_alignment(bars.loc[str(year)],official[symbol])
            alignment[str(year)]={k:v for k,v in aligned.items() if k!='close_pairs'}
        days=pd.DatetimeIndex(sorted(set(bars.index.tz_convert(NY).date)))
        sig=prior_close_sigma(official[symbol],days)
        rows=[];excluded=[];replication=[]
        trigger,deep=(.3,1.) if symbol=='SPXUSD' else (.5,1.5)
        for date in days:
            release=pd.Timestamp(str(date.date())+' 08:30',tz=NY).tz_convert('UTC')
            is_cpi=date in events.index
            target=window_target(bars,release)
            if target is None:
                if is_cpi:excluded.append({'date':str(date.date()),'reason':'incomplete pre-release reference or90minute window'})
                continue
            rows.append({'date':date,'is_cpi':is_cpi,'sigma':sig.loc[date],
                         'uncertainty':float(uncertainty.loc[date]) if is_cpi else np.nan,**target})
            if is_cpi and date.year>=2023:
                for delay in [0,15,30]:
                    replication.append({'date':str(date.date()),'delay':delay,**replay(bars,release,trigger,deep,delay)})
        frame=pd.DataFrame(rows).set_index('date').sort_index()
        frame.to_csv(output/(symbol+'_windows.csv'))
        model_rows={m:[] for m in ['GENERAL_EWMA','CPI_UNIFORM','CPI_UNCERTAINTY']};annual=[];fits=[]
        for year in [2023,2024,2025]:
            test,pred,fit=forecast_year(frame,year);fits.append(fit)
            for name in model_rows:
                q=pred[name];actual=test.minimum_return
                loss=(.05-(actual<q).astype(float))*(actual-q)
                annual.append({'year':year,'model':name,'n':len(test),'pinball':float(loss.mean()),
                               'exceedance':float((actual<q).mean())})
                records=[{'date':str(date.date()),'model':name,'actual_minimum':float(y),'quantile05':float(v),
                          'pinball':float(l),'sigma':float(s),'uncertainty':float(u)}
                         for date,y,v,l,s,u in zip(test.index,actual,q,loss,test.sigma,test.uncertainty)]
                model_rows[name].extend(records);all_predictions.extend({'symbol':symbol,**r} for r in records)
        summary={}
        for name,records in model_rows.items():
            f=pd.DataFrame(records);exceed=f.actual_minimum<f.quantile05
            summary[name]={'n':len(f),'pinball':float(f.pinball.mean()),'exceedance_rate':float(exceed.mean()),
                           'coverage_binomial_p':float(binomtest(int(exceed.sum()),len(f),.05).pvalue),
                           'mean_loss_quantile_pct':float(f.quantile05.mean()*100)}
        candidate=np.array([r['pinball'] for r in model_rows['CPI_UNCERTAINTY']])
        comparisons={}
        for baseline in ['GENERAL_EWMA','CPI_UNIFORM']:
            delta=candidate-np.array([r['pinball'] for r in model_rows[baseline]])
            inference=paired_inference(delta,6)
            inference['annual_wins']=sum(x['pinball']<next(y['pinball'] for y in annual if y['year']==x['year'] and y['model']==baseline)
                                         for x in annual if x['model']=='CPI_UNCERTAINTY')
            comparisons[baseline]=inference;family.append((symbol,baseline,inference['one_sided_improvement_p']))
        result={'source_audits':audits,'official_return_alignment':alignment,'excluded_cpi_windows':excluded,
                'summary':summary,'comparisons':comparisons,'annual':annual,'fit_parameters':fits,
                'fixed_rule_replication':summarize_replication(replication),'replication_cases':replication}
        results[symbol]=result
        print(symbol,json.dumps({k:v for k,v in result.items() if k in ['summary','comparisons','fixed_rule_replication','official_return_alignment','excluded_cpi_windows']}),flush=True)
    for (symbol,baseline,_),q in zip(family,bh_adjust([x[2] for x in family])):
        results[symbol]['comparisons'][baseline]['bh_q4']=q
    checks=[]
    for symbol,r in results.items():
        checks.extend(c['block95'][1]<0 and c['bh_q4']<.1 for c in r['comparisons'].values())
        checks.append(r['comparisons']['CPI_UNIFORM']['annual_wins']>=2)
        checks.append(r['summary']['CPI_UNCERTAINTY']['exceedance_rate']<=.10)
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':results,
        'declared_criteria_all_met':bool(all(checks))},indent=2,allow_nan=False))
    pd.DataFrame(all_predictions).to_csv(output/'forecasts.csv',index=False)


def main():
    p=argparse.ArgumentParser()
    for name in ['old-cache','new-cache','daily','nowcast','registration','output']:
        p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args();run(a.old_cache,a.new_cache,a.daily,a.nowcast,a.registration,a.output)


if __name__=='__main__':main()
