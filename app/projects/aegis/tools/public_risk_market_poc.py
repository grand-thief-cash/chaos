#!/usr/bin/env python3
"""Small public quote/minute adapters and deterministic source-contract audit."""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import re
import time
import pandas as pd
import requests

CATALOG={
    'usINX':('SPX','index','.INX'),'usNDX':('NDX','index','.NDX'),
    'usSPY':('SPY','etf','SPY.AM'),'usQQQ':('QQQ','etf','QQQ.OQ'),
    'usSOXX':('SOXX','etf','SOXX.OQ'),'usVIX':('VIX','index','.VIX'),
}
NY='America/New_York'


def parse_tencent(text,received_at):
    result={}
    for code,body in re.findall(r'v_([A-Za-z0-9_.]+)="([^"]*)";',text):
        if code not in CATALOG:continue
        fields=body.split('~');symbol,kind,identity=CATALOG[code]
        if len(fields)<36 or fields[2]!=identity:raise ValueError('Tencent quote identity changed: '+code)
        current,previous=float(fields[3]),float(fields[4])
        if not current>0 or not previous>0:continue
        at=pd.Timestamp(fields[30]).tz_localize(NY).tz_convert('UTC')
        result[symbol]={'symbol':symbol,'kind':kind,'provider_identity':identity,'source':'tencent',
            'source_at':at.isoformat(),'received_at':received_at,'value':current,'previous_close':previous,
            'change_pct':(current/previous-1)*100,'provider_change_pct':float(fields[32]),
            'unit':'index_points' if kind=='index' else 'usd_per_share',
            'volume':int(fields[6]),'provider_name':fields[1],
            'turnover_raw':float(fields[37]) if len(fields)>37 and fields[37] else None,
            'currency_raw':fields[35],
            'note':'Source timestamp retained; this snapshot does not establish a live latency SLA.'}
    return result


def parse_em(payload,symbol,received_at):
    data=payload.get('data') or {}
    expected_market={'QQQ':105,'SPY':107}[symbol]
    if data.get('code')!=symbol or data.get('market')!=expected_market:
        raise ValueError('Eastmoney instrument identity changed: '+symbol)
    rows=[]
    for raw in data.get('trends') or []:
        v=raw.split(',')
        at=pd.Timestamp(v[0]).tz_localize('Asia/Shanghai').tz_convert('UTC')
        close=float(v[2]);high=float(v[3]);low=float(v[4]);open_value=float(v[1])
        if not (0<low<=close<=high):raise ValueError('Invalid observed minute close range')
        rows.append({'source_at':at,'available_after':at+pd.Timedelta(minutes=1),'symbol':symbol,'kind':'etf',
            'open':open_value if open_value>0 else None,'high':high,'low':low,'close':close,
            'volume':int(v[5]),'amount':float(v[6]),'auxiliary_price_f58':float(v[7]),
            'source':'eastmoney','received_at':received_at})
    frame=pd.DataFrame(rows).set_index('source_at').sort_index()
    if frame.index.duplicated().any():raise ValueError('Duplicate provider minute')
    meta={'symbol':symbol,'provider_name':data.get('name'),'provider_epoch_utc':pd.Timestamp(data['time'],unit='s',tz='UTC').isoformat(),
          'latest_session_previous_close':float(data['preClose']),'n':len(frame),
          'source_clock':'Asia/Shanghai timestamps; epoch is UTC',
          'latest_price_field':'trends column2 close, NOT column7 auxiliary/VWAP-like field',
          'open_zero':'Provider missing-open placeholder is null; not a zero market price',
          'coverage':'Observed cash-session data; premarket not established by this response'}
    return frame,meta


def session_baselines(frame,quote=None):
    dates=frame.index.tz_convert(NY).date
    last=frame.groupby(dates).close.last()
    previous=last.shift(1)
    # A current snapshot's preClose applies ONLY to its own session.
    if quote:
        quote_day=pd.Timestamp(quote['source_at']).tz_convert(NY).date()
        if quote_day in previous.index:previous.loc[quote_day]=quote['previous_close']
    return pd.Series([previous.loc[d] for d in dates],index=frame.index)


def fetch_small(output):
    output.mkdir(parents=True,exist_ok=False)
    manifest={}
    jobs=[('qq_quotes','https://qt.gtimg.cn/q=usSPY,usQQQ,usSOXX,usINX,usNDX',None)]
    for symbol,secid in [('qqq','105.QQQ'),('spy','107.SPY')]:
        jobs.append(('em_'+symbol,'https://push2his.eastmoney.com/api/qt/stock/trends2/get',{
            'fields1':'f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13',
            'fields2':'f51,f52,f53,f54,f55,f56,f57,f58','iscr':'0','ndays':'5','secid':secid}))
    for key,url,params in jobs:
        entry={'url':url,'params':params}
        for attempt in [1,2]:
            entry['attempts']=attempt
            try:
                r=requests.get(url,params=params,timeout=(10,20))
                entry['status']=r.status_code
                if r.status_code in [401,403,429]:
                    entry['retry_after']=r.headers.get('Retry-After')
                    r.raise_for_status()
                r.raise_for_status()
                entry.update(received_at=datetime.now(timezone.utc).isoformat(),bytes=len(r.content),
                             sha256=hashlib.sha256(r.content).hexdigest())
                (output/(key+'.raw')).write_bytes(r.content)
                entry.pop('error',None);break
            except Exception as e:
                entry['error']=type(e).__name__+': '+str(e)
                if entry.get('status') in [401,403,429]:break
                if attempt==1:time.sleep(.25)
        manifest[key]=entry
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2))


def run(cache,expected_session,output):
    output.mkdir(parents=True,exist_ok=True)
    source_errors={}
    manifest=json.loads((cache/'manifest.json').read_text()) if (cache/'manifest.json').exists() else {}
    def received(key):
        meta=cache/(key+'.metadata.json')
        record=manifest.get(key) or (json.loads(meta.read_text()) if meta.exists() else {})
        return record.get('received_at','unknown in retrospective fixture')
    quotes={}
    for key in ['qq_quotes','qq_extended']:
        path=cache/(key+'.raw')
        if not path.exists():continue
        for number,line in enumerate(path.read_bytes().decode('gb18030').splitlines()):
            try:quotes.update(parse_tencent(line,received(key)))
            except (ValueError,KeyError) as e:source_errors[key+':'+str(number)]=str(e)
    if not quotes:source_errors['tencent']='No usable quote response; no current values fabricated'
    source_status={symbol:{'source_session':pd.Timestamp(q['source_at']).tz_convert(NY).date().isoformat(),
                           'matches_expected_session':pd.Timestamp(q['source_at']).tz_convert(NY).date().isoformat()==expected_session}
                   for symbol,q in quotes.items()}
    reports={};series={}
    for symbol in ['QQQ','SPY']:
        minute_path=cache/('em_'+symbol.lower()+'.raw')
        if not minute_path.exists():
            source_errors[symbol]='Minute fetch unavailable; successful Tencent quote is retained'
            continue
        try:frame,meta=parse_em(json.loads(minute_path.read_text()),symbol,received('em_'+symbol.lower()))
        except (ValueError,KeyError,TypeError) as e:
            source_errors[symbol]=type(e).__name__+': '+str(e);continue
        quote=quotes.get(symbol)
        frame['previous_session_close']=session_baselines(frame,quote)
        frame['day_change_pct']=(frame.close/frame.previous_session_close-1)*100
        days=frame.index.tz_convert(NY).date
        latest=frame[days==days[-1]]
        amounts=float(latest.amount.sum());volumes=int(latest.volume.sum())
        vwap=amounts/volumes if volumes else None
        report={**meta,'first_at_utc':str(frame.index[0]),'last_at_utc':str(frame.index[-1]),
            'last_close':float(frame.close.iloc[-1]),'tencent_last':quote['value'] if quote else None,
            'cross_source_last_difference':float(frame.close.iloc[-1]-quote['value']) if quote else None,
            'summed_session_volume':volumes,'tencent_session_volume':quote['volume'] if quote else None,
            'tencent_amount_divided_by_volume':quote['turnover_raw']/quote['volume'] if quote and quote['volume'] and quote['turnover_raw'] is not None else None,
            'amount_divided_by_volume':vwap,'provider_f58_last':float(frame.auxiliary_price_f58.iloc[-1]),
            'first_session_has_no_preceding_minute_session':bool(frame.previous_session_close.iloc[0]!=frame.previous_session_close.iloc[0]),
            'session_dates':[str(d) for d in sorted(set(days))]}
        reports[symbol]=report;series[symbol]=frame
        frame.to_csv(output/(symbol+'_minutes.csv'))
    paired=pd.concat({s:f.day_change_pct for s,f in series.items()},axis=1).dropna() if series else pd.DataFrame()
    if 'QQQ' in paired and 'SPY' in paired:paired['tech_minus_broad_pp']=paired.QQQ-paired.SPY
    paired.to_csv(output/'relative_pressure.csv')
    results={'expected_last_session':expected_session,'quotes':quotes,'source_status':source_status,
             'minute_sources':reports,
             'source_errors':source_errors,
             'decision':'Tencent snapshots selected as primary candidate after repeat success. Eastmoney recent cash-session history is supplemental and intermittent; retain successful caches, do not make its failure suppress independent quotes. Actual live latency/premarket remains unverified.',
             'raw_hashes':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in cache.glob('*.raw')}}
    (output/'results.json').write_text(json.dumps(results,indent=2,ensure_ascii=False,allow_nan=False))
    print(json.dumps({'source_status':source_status,'minute_sources':reports},indent=2,ensure_ascii=False),flush=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--expected-session',required=True);p.add_argument('--fetch',action='store_true')
    a=p.parse_args()
    if a.fetch:fetch_small(a.cache)
    run(a.cache,a.expected_session,a.output)


if __name__=='__main__':main()
