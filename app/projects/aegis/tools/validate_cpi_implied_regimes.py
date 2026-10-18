#!/usr/bin/env python3
"""R23: expanded-regime replication and conditional protection diagnostics."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from evaluate_us_macro_signals import load,bh_adjust
from experiment_cpi_event_timing import parse_nowcast_archive
from experiment_intraday_cpi_replay import load_histdata,interpret_clock,close_alignment,NY
from experiment_pre_cpi_uncertainty import prior_close_sigma,window_target
from experiment_short_implied_event_risk import prior_source,fit_event_year
from experiment_pre_cpi_protection import executable_window,exposure,sleeve_outcome,summary
from experiment_credit_real_rates import paired_inference

FOLDS=list(range(2020,2026))
ANCHORS={2018:('2018-03-21','14:00'),2019:('2019-03-20','14:00'),
         2020:('2020-03-03','10:00'),2021:('2021-03-17','14:00')}


def audited_clock(path,clock_map):
    if clock_map is None:return 'EU_DST_OFFSET'
    entry=clock_map['files'][path.name]
    if hashlib.sha256(path.read_bytes()).hexdigest()!=entry['sha256']:
        raise ValueError('Clock audit belongs to different source bytes: '+path.name)
    if entry['profile'] not in ['NEW_YORK','EU_DST_OFFSET','DOCUMENTED_FIXED_EST']:
        raise ValueError('Unknown source clock profile')
    return entry['profile']


def training_mean_weight(frame,year,fit):
    train=frame.query('is_cpi').loc[:str(year-1)].dropna(subset=['EWMA_EVENT','VIX30_EVENT','VIX9D_EVENT','minimum_return'])
    return float(exposure(fit['standardized_quantiles']['VIX30_EVENT']*train.VIX30_EVENT).mean())


def clock_anchor(base,year):
    date,hm=ANCHORS[year];event=pd.Timestamp(date+' '+hm,tz=NY).tz_convert('UTC')
    # Broad source slice only; independently dated FOMC times, no CPI outcomes.
    piece=base.loc[event-pd.Timedelta(hours=4):event+pd.Timedelta(hours=4)]
    result={}
    for profile in ['DOCUMENTED_FIXED_EST','NEW_YORK','EU_DST_OFFSET']:
        interpreted=interpret_clock(piece,profile)
        r=interpreted.close.pct_change(fill_method=None)*100
        near=r.loc[event-pd.Timedelta(minutes=90):event+pd.Timedelta(minutes=90)].dropna()
        result[profile]=[{'bar_ny':str(t.tz_convert(NY)),
            'minutes_from_announcement':float((t-event).total_seconds()/60),'change_pct':float(near.loc[t])}
            for t in near.abs().nlargest(3).index]
    return {'official_event_ny':str(event.tz_convert(NY)),'profiles':result,
            'policy':'FrozenEU mapping is audited, never selected using CPI forecast scores.'}


def create_windows(symbol,paths,official,events,output,clock_map=None):
    pieces=[];audits={};anchors={};alignments={}
    for year,path in paths.items():
        raw,audit=load_histdata(path);audits[str(year)]=audit
        if year in ANCHORS:anchors[str(year)]=clock_anchor(raw,year)
        profile=audited_clock(path,clock_map);audit['audited_applied_clock']=profile
        bars=interpret_clock(raw,profile);pieces.append(bars)
        align=close_alignment(bars,official)
        alignments[str(year)]={k:v for k,v in align.items() if k!='close_pairs'}
    bars=pd.concat(pieces).sort_index()
    sigma=prior_close_sigma(official,events.index)
    rows=[];excluded=[];trades={}
    for date in events.index[(events.index.year>=2018)&(events.index.year<=2025)]:
        at=pd.Timestamp(str(date.date())+' 08:30',tz=NY).tz_convert('UTC')
        target=window_target(bars,at)
        if target is None:
            excluded.append({'date':str(date.date()),'reason':'Incomplete08:30reference or85of90minute target window'})
            continue
        trade=executable_window(bars,date)
        if trade is not None:trades[date]=trade
        rows.append({'date':date,'is_cpi':True,'sigma':sigma.loc[date],**target,
                     'execution_window_available':trade is not None})
    frame=pd.DataFrame(rows).set_index('date').sort_index()
    frame.to_csv(output/(symbol+'_windows.csv'))
    return frame,trades,{'source_audits':audits,'clock_anchors':anchors,'official_close_alignment':alignments,
        'incomplete_event_windows':excluded}


def run(new_cache,old_cache,recent_cache,daily,implied,nowcast,registration,output,clock_map_path=None):
    output.mkdir(parents=True,exist_ok=False)
    spec=json.loads(registration.read_text());spec['registration_sha256']=hashlib.sha256(registration.read_bytes()).hexdigest()
    clock_map=json.loads(clock_map_path.read_text()) if clock_map_path else None
    if clock_map_path:
        spec['clock_amendment']=clock_map
        spec['clock_amendment_sha256']=hashlib.sha256(clock_map_path.read_bytes()).hexdigest()
        spec['effective_clock_policy']='Independent per-file clock audit overrides the withdrawn all-yearsEU assumption; all model/evaluation parameters unchanged.'
    spec['input_hashes']={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in
        list(new_cache.glob('*.zip'))+list(old_cache.glob('*_2022.zip'))+list(recent_cache.glob('*.zip'))+
        [implied/'VIX9D.json',daily/'VIX.json',nowcast]}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    events,_=parse_nowcast_archive(json.loads(nowcast.read_text()))
    spx=load(daily,'SP500').combine_first(load(daily,'SPX')).sort_index().loc['2010':]
    official={'SPXUSD':spx,'NSXUSD':load(daily,'NASDAQ100').loc['2010':]}
    vix=load(daily,'VIX');vix9=load(implied,'VIX9D')
    result={};forecast_records=[];sleeve_records=[];family=[]
    for symbol,p in official.items():
        paths={y:(new_cache if y<2022 else old_cache if y==2022 else recent_cache)/(symbol+'_'+str(y)+'.zip')
               for y in range(2018,2026)}
        frame,trades,audit=create_windows(symbol,paths,p,events,output,clock_map)
        variants={}
        for lag in [1,2]:
            f=frame.copy();a=prior_source(vix,spx.index,f.index,lag);b=prior_source(vix9,spx.index,f.index,lag)
            f['EWMA_EVENT']=f.sigma;f['VIX30_EVENT']=a.value/100/np.sqrt(252);f['VIX9D_EVENT']=b.value/100/np.sqrt(252)
            f['source_date']=b.source_date
            models={name:[] for name in ['EWMA_EVENT','VIX30_EVENT','VIX9D_EVENT']};annual=[];fits=[];action=[]
            for year in FOLDS:
                test,pred,fit=fit_event_year(f,year);fits.append(fit)
                for name,q in pred.items():
                    actual=test.minimum_return;loss=(.05-(actual<q).astype(float))*(actual-q)
                    annual.append({'year':year,'model':name,'n':len(test),'pinball':float(loss.mean()),
                                   'exceedance':float((actual<q).mean())})
                    rows=[{'symbol':symbol,'lag':lag,'date':str(d.date()),'model':name,
                        'source_date':str(test.loc[d,'source_date'].date()),'quantile05':float(q.loc[d]),
                        'actual_minimum':float(actual.loc[d]),'pinball':float(loss.loc[d])} for d in test.index]
                    models[name].extend(rows);forecast_records.extend(rows)
                if lag==1:
                    prior_weight=training_mean_weight(f,year,fit)
                    executable=[d for d in test.index if d in trades]
                    oracle=float(exposure(pred.loc[executable,'VIX30_EVENT']).mean()) if executable else None
                    for date in executable:
                        trade=trades[date]
                        weights={'UNHEDGED':1.,'STATIC_HALF':.5,'PRIOR_MEAN_VIX30':prior_weight,'ORACLE_MEAN_DIAGNOSTIC':oracle}
                        weights.update({m:float(exposure([pred.loc[date,m]])[0]) for m in pred})
                        for cost in [0,5,10,25]:
                            for name,w in weights.items():
                                action.append({'symbol':symbol,'date':str(date.date()),'year':year,'model':name,'cost_bps_per_side':cost,
                                    **trade,**sleeve_outcome(trade['raw_return'],trade['minimum_return'],w,cost)})
            summaries={}
            for name,rows in models.items():
                v=pd.DataFrame(rows);summaries[name]={'n':len(v),'pinball':float(v.pinball.mean()),
                    'exceedance':float((v.actual_minimum<v.quantile05).mean()),'mean_quantile_pct':float(v.quantile05.mean()*100)}
            comparisons={}
            for candidate,baseline in [('VIX30_EVENT','EWMA_EVENT'),('VIX9D_EVENT','EWMA_EVENT'),('VIX9D_EVENT','VIX30_EVENT')]:
                delta=np.array([r['pinball'] for r in models[candidate]])-np.array([r['pinball'] for r in models[baseline]])
                c=paired_inference(delta,6)
                c['block_sensitivity']={str(n):paired_inference(delta,n) for n in [3,12]}
                c['annual_wins']=sum(row['pinball']<next(v['pinball'] for v in annual if v['year']==row['year'] and v['model']==baseline)
                    for row in annual if row['model']==candidate)
                key=candidate+'_vs_'+baseline;comparisons[key]=c
                if lag==1:family.append((symbol,key,c['one_sided_improvement_p']))
            variants[str(lag)]={'summary':summaries,'comparisons':comparisons,'annual':annual,'fits':fits,
                'missing_source_dates':[str(d.date()) for d in f.index[f[['VIX30_EVENT','VIX9D_EVENT']].isna().any(axis=1)]],
                'incomplete_executions':[str(d.date()) for d in f.index[(f.index.year>=2020)&~f.execution_window_available] ]}
            if action:
                t=pd.DataFrame(action);sleeve_records.append(t)
                variants[str(lag)]['protection']={str(cost):{name:summary(v) for name,v in part.groupby('model')}
                    for cost,part in t.groupby('cost_bps_per_side')}
            print(symbol,lag,json.dumps({'summary':summaries,'comparisons':comparisons}),flush=True)
        result[symbol]={'audit':audit,'lags':variants}
    for (symbol,key,_),q in zip(family,bh_adjust([v for _,_,v in family])):
        result[symbol]['lags']['1']['comparisons'][key]['bh_q6']=q
    checks=[]
    for asset in result.values():
        main=asset['lags']['1'];c=main['comparisons']['VIX30_EVENT_vs_EWMA_EVENT']
        checks.extend([c['block95'][1]<0,c['bh_q6']<.1,c['annual_wins']>=4,
            main['summary']['VIX30_EVENT']['exceedance']<=.10,
            asset['lags']['2']['comparisons']['VIX30_EVENT_vs_EWMA_EVENT']['mean_delta']<0])
        checks.extend(c['block_sensitivity'][str(n)]['block95'][1]<0 for n in [3,12])
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':result,
        'declared_criteria_all_met':bool(all(checks))},indent=2,allow_nan=False))
    pd.DataFrame(forecast_records).to_csv(output/'forecasts.csv',index=False)
    if sleeve_records:pd.concat(sleeve_records).to_csv(output/'event_sleeves.csv',index=False)


def main():
    p=argparse.ArgumentParser()
    for name in ['new-cache','old-cache','recent-cache','daily','implied','nowcast','registration','output']:
        p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--clock-map',type=Path)
    a=p.parse_args();run(a.new_cache,a.old_cache,a.recent_cache,a.daily,a.implied,a.nowcast,a.registration,a.output,a.clock_map)


if __name__=='__main__':main()
