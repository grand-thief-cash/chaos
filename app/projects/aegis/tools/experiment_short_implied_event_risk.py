#!/usr/bin/env python3
"""R22: frozen short-tenor implied-volatility CPI loss calibration experiment."""
from __future__ import annotations
import argparse
import csv
from datetime import datetime,timezone
import hashlib
import io
import json
from pathlib import Path
from urllib.parse import urljoin
import numpy as np
import pandas as pd
import requests
from bs4 import BeautifulSoup
from evaluate_us_macro_signals import load,bh_adjust
from experiment_credit_real_rates import paired_inference


def prior_source(series,calendar,event_dates,lag):
    if lag not in [1,2]:raise ValueError('Explicit1/2 cash-session source lag required')
    dates=pd.Series(calendar,index=calendar)
    return pd.DataFrame({'value':series.reindex(calendar).shift(lag).reindex(event_dates),
        'source_date':dates.shift(lag).reindex(event_dates)})


def fit_event_year(frame,year):
    columns=['EWMA_EVENT','VIX30_EVENT','VIX9D_EVENT']
    shared=frame.query('is_cpi').dropna(subset=columns+['minimum_return'])
    train=shared.loc[:str(year-1)];test=shared.loc[str(year)]
    if len(train)<8 or test.empty:raise ValueError(('Insufficient shared event history',year,len(train),len(test)))
    predictions={};fits={}
    for name in columns:
        q=float((train.minimum_return/train[name]).quantile(.05))
        predictions[name]=q*test[name];fits[name]=q
    return test,pd.DataFrame(predictions),{'year':year,'training_last':str(train.index.max().date()),
        'train_events':len(train),'test_events':len(test),'standardized_quantiles':fits}


def fetch_history(cache):
    cache.mkdir(parents=True,exist_ok=False)
    url='https://www.cboe.com/tradable-products/vix/vix-historical-data'
    page=requests.get(url,timeout=(10,25));page.raise_for_status()
    soup=BeautifulSoup(page.text,'html.parser')
    links=[urljoin(page.url,a['href']) for a in soup.select('a[href]')
        if 'VIX9D' in a.get_text() and '9-Day' in a.get_text()]
    if len(links)!=1:raise ValueError(('Published VIX9D daily link changed',links))
    csv_url=links[0]
    if 'daily_prices' not in csv_url or not csv_url.endswith('.csv'):raise ValueError('Expected published historical daily CSV')
    r=requests.get(csv_url,timeout=(10,25));r.raise_for_status()
    rows=[{'date':datetime.strptime(v['DATE'],'%m/%d/%Y').date().isoformat(),'value':float(v['CLOSE'])}
          for v in csv.DictReader(io.StringIO(r.text))]
    if not rows or any(not np.isfinite(v['value']) or v['value']<=0 for v in rows):
        raise ValueError('Invalid daily volatility history')
    (cache/'VIX9D.raw.csv').write_bytes(r.content)
    (cache/'historical_page.html').write_text(page.text)
    data={'series':'VIX9D','source':'Cboe published historical daily-close CSV','url':r.url,
          'retrieved_at':datetime.now(timezone.utc).isoformat(),'sha256':hashlib.sha256(r.content).hexdigest(),
          'rows':rows,'link_page':page.url}
    (cache/'VIX9D.json').write_text(json.dumps(data,indent=2))
    print(json.dumps({k:v for k,v in data.items() if k!='rows'}),flush=True)


def run(r18,daily,implied,registration,output):
    output.mkdir(parents=True,exist_ok=False)
    spec=json.loads(registration.read_text())
    spec['registration_sha256']=hashlib.sha256(registration.read_bytes()).hexdigest()
    spec['input_hashes']={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in
        [r18/'SPXUSD_windows.csv',r18/'NSXUSD_windows.csv',daily/'VIX.json',implied/'VIX9D.json']}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    spx=load(daily,'SP500').combine_first(load(daily,'SPX')).sort_index().loc['2010':]
    calendar=spx.index;vix=load(daily,'VIX');vix9=load(implied,'VIX9D')
    all_results={};records=[];family=[]
    original=json.loads((r18/'results.json').read_text())
    for symbol in ['SPXUSD','NSXUSD']:
        asset={}
        for lag in [1,2]:
            frame=pd.read_csv(r18/(symbol+'_windows.csv'),index_col='date',parse_dates=True)
            a=prior_source(vix,calendar,frame.index,lag);b=prior_source(vix9,calendar,frame.index,lag)
            frame['EWMA_EVENT']=frame.sigma
            frame['VIX30_EVENT']=a.value/100/np.sqrt(252)
            frame['VIX9D_EVENT']=b.value/100/np.sqrt(252)
            frame['source_observation_date']=b.source_date
            summaries={};annual=[];fits=[];model_rows={name:[] for name in ['EWMA_EVENT','VIX30_EVENT','VIX9D_EVENT']}
            for year in [2023,2024,2025]:
                test,pred,fit=fit_event_year(frame,year);fits.append(fit)
                for name,q in pred.items():
                    actual=test.minimum_return
                    loss=(.05-(actual<q).astype(float))*(actual-q)
                    annual.append({'year':year,'model':name,'n':len(test),'pinball':float(loss.mean()),
                        'exceedance':float((actual<q).mean())})
                    rows=[{'symbol':symbol,'lag':lag,'model':name,'date':str(d.date()),
                        'source_observation_date':str(test.loc[d,'source_observation_date'].date()),
                        'actual_minimum':float(actual.loc[d]),'quantile05':float(q.loc[d]),'pinball':float(loss.loc[d])}
                        for d in test.index]
                    model_rows[name].extend(rows);records.extend(rows)
            for name,rows in model_rows.items():
                f=pd.DataFrame(rows)
                summaries[name]={'n':len(f),'pinball':float(f.pinball.mean()),
                    'exceedance':float((f.actual_minimum<f.quantile05).mean()),
                    'mean_quantile_pct':float(f.quantile05.mean()*100)}
            comparisons={}
            for baseline in ['EWMA_EVENT','VIX30_EVENT']:
                delta=np.array([x['pinball'] for x in model_rows['VIX9D_EVENT']])-np.array([x['pinball'] for x in model_rows[baseline]])
                c=paired_inference(delta,6)
                c['annual_wins']=sum(row['pinball']<next(v['pinball'] for v in annual
                    if v['year']==row['year'] and v['model']==baseline) for row in annual if row['model']=='VIX9D_EVENT')
                comparisons[baseline]=c
                if lag==1:family.append((symbol,baseline,c['one_sided_improvement_p']))
            asset[str(lag)]={'summary':summaries,'comparisons':comparisons,'annual':annual,'fits':fits,
                'missing_source_event_dates':[str(d.date()) for d in frame.index[(frame.is_cpi)&
                    (frame.index.year>=2023)&frame[['VIX30_EVENT','VIX9D_EVENT']].isna().any(axis=1)]],
                'inherited_missing_windows':original['assets'][symbol]['excluded_cpi_windows']}
            print(symbol,lag,json.dumps({'summary':summaries,'comparisons':comparisons}),flush=True)
        all_results[symbol]=asset
    for (symbol,baseline,_),q in zip(family,bh_adjust([x[2] for x in family])):
        all_results[symbol]['1']['comparisons'][baseline]['bh_q4']=q
    checks=[]
    for asset in all_results.values():
        for c in asset['1']['comparisons'].values():checks.append(c['block95'][1]<0 and c['bh_q4']<.1)
        checks.append(asset['1']['comparisons']['EWMA_EVENT']['annual_wins']>=2)
        checks.append(asset['1']['summary']['VIX9D_EVENT']['exceedance']<=.10)
        checks.append(asset['2']['comparisons']['EWMA_EVENT']['mean_delta']<0)
    source=json.loads((implied/'VIX9D.json').read_text());rows=source.pop('rows')
    source.update(first_date=rows[0]['date'],last_date=rows[-1]['date'],n=len(rows))
    (output/'results.json').write_text(json.dumps({'specification':spec,'source':source,'assets':all_results,
        'declared_criteria_all_met':bool(all(checks))},indent=2,allow_nan=False))
    pd.DataFrame(records).to_csv(output/'forecasts.csv',index=False)


def main():
    p=argparse.ArgumentParser()
    for n in ['r18','daily','implied','registration','output']:p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--fetch',action='store_true');a=p.parse_args()
    if a.fetch:fetch_history(a.implied)
    run(a.r18,a.daily,a.implied,a.registration,a.output)


if __name__=='__main__':main()
