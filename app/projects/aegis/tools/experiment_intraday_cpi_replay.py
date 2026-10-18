#!/usr/bin/env python3
"""R15: provider M1 event-time audit and causal pressure replay; file-only."""
from __future__ import annotations
import argparse
from datetime import timedelta,timezone
import hashlib
import io
import json
from pathlib import Path
import zipfile
import numpy as np
import pandas as pd
from evaluate_us_macro_signals import load
from experiment_cpi_event_timing import parse_nowcast_archive

NY='America/New_York'
EST=timezone(timedelta(hours=-5))


def interpret_clock(bars,profile):
    result=bars.copy()
    naive=bars.index.tz_convert(EST).tz_localize(None)
    if profile=='DOCUMENTED_FIXED_EST':return result
    if profile=='NEW_YORK':
        result.index=naive.tz_localize(NY).tz_convert('UTC')
    elif profile=='EU_DST_OFFSET':
        # Vectorized offset calculation; identical to per-timestamp DST mapping.
        london_utc=naive.tz_localize('Europe/London').tz_convert('UTC').tz_localize(None)
        result.index=(naive+pd.Timedelta(hours=5)-(naive-london_utc)).tz_localize('UTC')
    else:raise ValueError(profile)
    return result


def load_histdata(path):
    with zipfile.ZipFile(path) as z:
        files=[n for n in z.namelist() if n.lower().endswith('.csv')]
        if len(files)!=1:raise ValueError('Expected one market CSV per file')
        frame=pd.read_csv(io.BytesIO(z.read(files[0])),sep=';',header=None,
                          names=['source_time','open','high','low','close','volume'])
    naive=pd.to_datetime(frame.pop('source_time'),format='%Y%m%d %H%M%S')
    frame.index=pd.DatetimeIndex(naive).tz_localize(EST).tz_convert('UTC')
    frame=frame.sort_index()
    original_rows=len(frame)
    exact=frame.reset_index().duplicated().to_numpy()
    frame=frame[~exact]
    conflicts=frame.index[frame.index.duplicated(keep=False)].unique()
    conflict_rows=int(frame.index.isin(conflicts).sum())
    # A download can contain overlapping chunks. Identical rows add no data;
    # conflicting values have no revision timestamps, so don't choose a winner.
    frame=frame[~frame.index.isin(conflicts)]
    for col in ['open','high','low','close']:
        frame[col]=pd.to_numeric(frame[col],errors='raise')
    good=(np.isfinite(frame[['open','high','low','close']]).all(axis=1)&(frame.low>0)&
          (frame.high>=frame.low)&frame.open.between(frame.low,frame.high)&frame.close.between(frame.low,frame.high))
    audit={'rows':original_rows,'exact_duplicate_rows':int(exact.sum()),
           'conflicting_minute_rows_excluded':conflict_rows,'conflicting_minutes_utc':[str(t) for t in conflicts],
           'bad_ohlc_rows':int((~good).sum()),'first_utc':str(frame.index[0]),
           'last_utc':str(frame.index[-1]),'timezone_source':'HistData FAQ fixedEST, UTC-05 all year',
           'bar_availability':'conservatively timestamp+1minute; no within-bar high/low used for triggers'}
    return frame[good],audit


def price_asof(bars,time,max_age_minutes=2):
    available=bars.index+pd.Timedelta(minutes=1)
    i=available.searchsorted(time,side='right')-1
    if i<0 or time-available[i]>pd.Timedelta(minutes=max_age_minutes):return None
    return float(bars.close.iloc[i])


def replay(bars,release,trigger_pct,deep_pct,delay_minutes=0):
    bars=bars.loc[release-pd.Timedelta(minutes=10):release+pd.Timedelta(minutes=90)]
    reference=price_asof(bars,release)
    end=release+pd.Timedelta(minutes=90)
    if reference is None:return {'complete':False,'reason':'missing immediately pre-release reference'}
    available=bars.index+pd.Timedelta(minutes=1)
    window=bars[(available>release)&(available<=end)].copy()
    if len(window)<85 or price_asof(bars,end) is None:
        return {'complete':False,'reason':'incomplete release-to90minute observations','minutes':len(window)}
    ret=(window.close/reference-1)*100
    triggered=ret<=-trigger_pct
    first=ret.index[triggered][0] if triggered.any() else None
    breached=ret<=-deep_pct
    breach=ret.index[breached][0]+pd.Timedelta(minutes=1) if breached.any() else None
    source_decision=first+pd.Timedelta(minutes=1) if first is not None else None
    notification=source_decision+pd.Timedelta(minutes=delay_minutes+1) if source_decision is not None else None
    # Source minute must complete, then delay, then evaluation minute. Execution
    # starts only after notification; never use the earlier trigger price.
    action_price=price_asof(bars,notification) if notification is not None else None
    future=window[(window.index+pd.Timedelta(minutes=1)>notification)] if notification is not None else window.iloc[:0]
    result={'complete':True,'reference':reference,'observed_minutes':len(window),
            'source_decision_ny':str(source_decision.tz_convert(NY)) if source_decision is not None else None,
            'notification_ny':str(notification.tz_convert(NY)) if notification is not None else None,
            'deep_breach_ny':str(breach.tz_convert(NY)) if breach is not None else None,
            'lead_minutes':float((breach-notification).total_seconds()/60) if breach is not None and notification is not None else None,
            'before_deep_breach':bool(breach is not None and notification is not None and notification<breach),
            'minimum_return_from_pre_release_pct':float(ret.min()),
            'remaining_min_close_return_after_notification_pct':float((future.close/action_price-1).min()*100) if action_price is not None and len(future) else None}
    for minutes in [5,30,60,90]:
        p=price_asof(bars,release+pd.Timedelta(minutes=minutes))
        result['return_'+str(minutes)+'m_pct']=float((p/reference-1)*100) if p is not None else None
    return result


def close_alignment(bars,official):
    # Source is a separate feed; compare changes, not splice different levels.
    rows=[]
    for day,part in bars.groupby(bars.index.tz_convert(NY).date):
        timestamp=pd.Timestamp(str(day)+' 16:00',tz=NY).tz_convert('UTC')
        p=price_asof(part,timestamp)
        if p is not None and pd.Timestamp(day) in official.index:
            rows.append({'date':str(day),'provider':p,'official':float(official.loc[pd.Timestamp(day)])})
    f=pd.DataFrame(rows).set_index('date')
    returns=f.pct_change(fill_method=None)*100
    # Never bridge a missing provider day when comparing daily returns.
    full=official.index
    valid=[]
    for i in range(1,len(f)):
        a=full.get_indexer([pd.Timestamp(f.index[i-1]),pd.Timestamp(f.index[i])])
        if a[0]>=0 and a[1]==a[0]+1:valid.append(f.index[i])
    r=returns.loc[valid].dropna()
    return {'matched_days':len(f),'adjacent_return_pairs':len(r),
            'return_correlation':float(r.provider.corr(r.official)) if len(r)>2 else None,
            'median_absolute_return_difference_bp':float(((r.provider-r.official).abs()*100).median()) if len(r) else None,
            'p95_absolute_return_difference_bp':float(((r.provider-r.official).abs()*100).quantile(.95)) if len(r) else None,
            'close_pairs':f.reset_index().to_dict('records')}


def run(cache,daily,nowcast,output,clock='DOCUMENTED_FIXED_EST',round_id='R15'):
    output.mkdir(parents=True,exist_ok=True)
    paths=sorted(cache.glob('*.zip'))
    spec={'round':round_id,'purpose':'Validate actual minute history and event timing; not a new directional-probability model.',
          'source':'HistData public M1 bid OHLC; provider SPXUSD/NSXUSD/BCOUSD identities kept separate from official cash indexes/futures',
          'sample':'Small POC: available2022 annual files and2026 July/September/partialOctober; intentional case selection, no representative-performance claim',
          'timezone':'OfficialFAQ fixedEST(UTC-05), no DST; NY release08:30 converted with zoneinfo; audit shock clock independently',
          'clock_profile':clock,'clock_audit':'R15 used documented clock and was contradicted. R17 keeps thresholds and uses independently audited profile; not selected by alert performance.',
          'release':'Cleveland first actual dates; match actual available files. Oct14 must remain missing if archive endsOct9.',
          'trigger':'After08:30, first completed close <=pre-release reference minus.3%SPXUSD/.5%NSXUSD; evaluation adds1minute; fixed before replay, not production threshold.',
          'target':'First90minute deeper move1%SPXUSD/1.5%NSXUSD from same reference, distinct from original5day3/4% target; report both early lead and remaining loss after notification',
          'latency_sensitivity_minutes':[0,15,30],
          'controls':'Every non-CPI day at08:30 in downloaded months; no future surprise or later high/low in triggers',
          'claim':'One chosen POC year and selected months cannot validate a production threshold or realtime delivery; failed/stale sources retained.',
          'hashes':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}}
    (output/'specification.json').write_text(json.dumps(spec,indent=2))
    events,_=parse_nowcast_archive(json.loads(nowcast.read_text()))
    spx=load(daily,'SP500').combine_first(load(daily,'SPX')).sort_index()
    official={'SPXUSD':spx,'NSXUSD':load(daily,'NASDAQ100')}
    results={};all_rows=[]
    for symbol,trigger,deep in [('SPXUSD',.3,1.),('NSXUSD',.5,1.5),('BCOUSD',0.,0.)]:
        pieces=[];audits={}
        for path in paths:
            if path.name.startswith(symbol+'_'):
                part,audit=load_histdata(path);pieces.append(part);audits[path.name]=audit
        if not pieces:continue
        bars=interpret_clock(pd.concat(pieces).sort_index(),clock)
        if bars.index.duplicated().any():raise ValueError('Overlapping input archives need explicit version selection')
        days=sorted(set(bars.index.tz_convert(NY).date))
        data={'archives':audits,'release_cases':{},'timezone_jump_audit':{},'summaries':{}}
        if symbol in official:data['official_return_alignment']=close_alignment(bars,official[symbol])
        for date in events.index:
            if date.date() not in days:continue
            release=pd.Timestamp(str(date.date())+' 08:30',tz=NY).tz_convert('UTC')
            neighborhood=bars.loc[release-pd.Timedelta(minutes=90):release+pd.Timedelta(minutes=90)]
            moves=neighborhood.close.pct_change(fill_method=None)*100
            big=moves.abs().nlargest(3).index
            data['timezone_jump_audit'][str(date.date())]=[{'source_bar_ny':str(t.tz_convert(NY)),
                                                          'return_pct':float(moves.loc[t])} for t in big]
            cases={}
            for delay in [0,15,30]:
                cases[str(delay)]=replay(bars,release,trigger,deep,delay)
            data['release_cases'][str(date.date())]=cases
        if symbol!='BCOUSD':
            for date in days:
                release=pd.Timestamp(str(date)+' 08:30',tz=NY).tz_convert('UTC')
                is_cpi=pd.Timestamp(date) in events.index
                for delay in [0,15,30]:
                    row=replay(bars,release,trigger,deep,delay)
                    all_rows.append({'symbol':symbol,'date':str(date),'is_cpi':is_cpi,'delay':delay,**row})
            for delay in [0,15,30]:
                by_type={}
                for cpi in [True,False]:
                    r=[x for x in all_rows if x['symbol']==symbol and x['delay']==delay and x['is_cpi']==cpi and x['complete']]
                    triggered=[x for x in r if x['notification_ny'] is not None]
                    breaches=[x for x in r if x['deep_breach_ny'] is not None]
                    remaining=[x['remaining_min_close_return_after_notification_pct'] for x in triggered if x['remaining_min_close_return_after_notification_pct'] is not None]
                    by_type['cpi' if cpi else 'control']={'complete_days':len(r),'triggered_days':len(triggered),
                        'deep_move_days':len(breaches),'warned_before_deep_move':sum(x['before_deep_breach'] for x in breaches),
                        'notification_before_breach_rate':sum(x['before_deep_breach'] for x in breaches)/len(breaches) if breaches else None,
                        'triggered_days_with_any_deep_move_in_window':sum(x['deep_breach_ny'] is not None for x in triggered),
                        'deep_first_breach_already_occurred_when_notified':sum(x['deep_breach_ny'] is not None and not x['before_deep_breach'] for x in triggered),
                        'median_remaining_min_return_pct':float(np.median(remaining)) if remaining else None}
                data['summaries'][str(delay)]=by_type
        results[symbol]=data
        print(symbol,json.dumps({'archives':len(audits),'cpi_cases':len(data['release_cases']),
                                 'summaries':data['summaries'],
                                 'alignment':{k:v for k,v in data.get('official_return_alignment',{}).items() if k!='close_pairs'}}),flush=True)
    (output/'results.json').write_text(json.dumps({'specification':spec,'assets':results},indent=2,allow_nan=False))
    pd.DataFrame(all_rows).to_csv(output/'replay_days.csv',index=False)


def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--daily',type=Path,required=True)
    p.add_argument('--nowcast',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--clock',choices=['DOCUMENTED_FIXED_EST','NEW_YORK','EU_DST_OFFSET'],required=True)
    p.add_argument('--round-id',default='R15')
    a=p.parse_args();run(a.cache,a.daily,a.nowcast,a.output,a.clock,a.round_id)


if __name__=='__main__':main()
