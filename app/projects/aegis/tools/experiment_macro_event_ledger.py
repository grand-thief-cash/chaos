"""Reproducible numerical macro ledger; descriptive outcomes, no model fitting."""
from bisect import bisect_left
from collections import defaultdict
from datetime import date,datetime,timezone
from decimal import Decimal,ROUND_HALF_UP
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np


def number(value):
    if value is None or str(value).strip() in ('','-','--','.'):return None
    value=float(value)
    if not math.isfinite(value):raise ValueError('non-finite macro value')
    return value


def sorted_points(rows,end=None):
    points=[];seen=set()
    for row in rows:
        day=date.fromisoformat(row['date']);value=number(row['value'])
        if day in seen:raise ValueError('duplicate source date')
        seen.add(day)
        if value is not None and (end is None or day<=end):points.append((day,value))
    return sorted(points)


def difference(current,previous):
    return float(Decimal(str(current))-Decimal(str(previous))) if current is not None and previous is not None else None


def relative_context(value,prior,minimum):
    valid=[float(v) for v in prior if v is not None and math.isfinite(v)]
    if value is None or len(valid)<minimum:
        return {'prior_count':len(valid),'prior_q95':None,'prior_q99':None,'prior_percentile':None}
    return {'prior_count':len(valid),'prior_q95':float(np.quantile(valid,.95)),
            'prior_q99':float(np.quantile(valid,.99)),
            'prior_percentile':100*sum(v<=value for v in valid)/len(valid)}


def stock_reactions(points,event_day):
    days=[p[0] for p in points];index=bisect_left(days,event_day)
    result={k:None for k in ('same_day_close_return_pct','next_observed_session_close_return_pct',
                            'next5_observed_sessions_close_return_pct','minimum_close_next5_return_pct')}
    result.update(event_close_available=False,complete_next5=False,previous_observed_close_date=None,
                  next5_observed_end_date=None,elapsed_calendar_days_next5=None)
    if index>=len(points) or points[index][0]!=event_day:return result
    current=points[index][1]
    if current<=0:return result
    result['event_close_available']=True
    if index>0 and points[index-1][1]>0:
        result['previous_observed_close_date']=str(points[index-1][0])
        result['same_day_close_return_pct']=(current/points[index-1][1]-1)*100
    future=points[index+1:index+6]
    if future:result['next_observed_session_close_return_pct']=(future[0][1]/current-1)*100
    if len(future)==5:
        result.update(complete_next5=True,next5_observed_sessions_close_return_pct=(future[-1][1]/current-1)*100,
                      minimum_close_next5_return_pct=(min(p[1] for p in future)/current-1)*100,
                      next5_observed_end_date=str(future[-1][0]),elapsed_calendar_days_next5=(future[-1][0]-event_day).days)
    return result


def macro_changes(points,metric,lag,config,start,end):
    rows=[];prior=[];window='daily' if lag==1 else 'five_observations'
    active_direction=0;active_max=0
    low,high=config[window]
    for index,(day,value) in enumerate(points):
        delta=None;elapsed=None;baseline=None
        if index>=lag:
            previous,baseline=points[index-lag];elapsed=(day-previous).days
            if elapsed<=(7 if lag==1 else 14):
                if config['unit']=='bp':delta=(value-baseline)*100
                elif value>0 and baseline>0:delta=(value/baseline-1)*100
        context=relative_context(abs(delta) if delta is not None else None,prior[-252:],126)
        level=None if delta is None else 2 if abs(delta)+1e-9>=high else 1 if abs(delta)+1e-9>=low else 0
        direction=0 if delta is None or delta==0 else 1 if delta>0 else -1
        transition=None
        if level is None or level==0:active_direction=0;active_max=0
        elif lag==1 or direction!=active_direction:
            transition='OPEN';active_direction=direction;active_max=level
        elif level>active_max:transition='UPGRADE';active_max=level
        single_day_quiet=None
        if lag==5 and index>=5 and 'daily' in config:
            one_day=[]
            for i in range(index-4,index+1):
                before,a=points[i-1];after,b=points[i]
                if (after-before).days>7:break
                if config['unit']=='bp':one_day.append(abs((b-a)*100))
                elif a>0 and b>0:one_day.append(abs((b/a-1)*100))
            if len(one_day)==5:single_day_quiet=all(v+1e-9<config['daily'][0] for v in one_day)
        if start<=day<=end:
            rows.append({'metric':metric,'date':str(day),'window':window,'value':value,'baseline':baseline,
                         'source_observations_in_window':lag,'elapsed_calendar_days':elapsed,'change':delta,'change_unit':config['unit'],
                         'level':level,'watch_band':low,'large_band':high,'context':context,
                         'candidate_transition':transition,'no_single_day_watch_in_window':single_day_quiet})
        prior.append(abs(delta) if delta is not None else None)
    return rows


def month_shift(day,months):
    raw=day.year*12+day.month-1+months
    return date(raw//12,raw%12+1,1)


def core_index_yoy(values,period):
    day=date.fromisoformat(period+'-01');current=values.get(day);previous=values.get(month_shift(day,-12))
    if current is None or previous is None:return None
    if current<=0 or previous<=0:raise ValueError('CPI indices must be positive')
    return float(((Decimal(str(current))/Decimal(str(previous))-1)*100).quantize(Decimal('.1'),rounding=ROUND_HALF_UP))


def three_month_inflation(monthly_rates,period):
    """Recent observed pace, not an inflation forecast or policy target."""
    day=date.fromisoformat(period+'-01')
    months=[str(month_shift(day,offset))[:7] for offset in (-2,-1,0)]
    values=[monthly_rates.get(month) for month in months]
    if any(v is None for v in values):
        return {'months':months,'monthly_values':values,'cumulative_percent':None,'annualized_percent':None,'monthly_mean_percent':None}
    factor=Decimal(1)
    for value in values:
        rate=Decimal(str(value))
        if not rate.is_finite() or rate<=-100:raise ValueError('invalid monthly CPI rate')
        factor*=1+rate/100
    return {'months':months,'monthly_values':values,'cumulative_percent':float((factor-1)*100),
            'annualized_percent':float((factor**4-1)*100),'monthly_mean_percent':float(sum(map(lambda v:Decimal(str(v)),values))/3)}


def release_observations(source_dir,cache,manifest,spec):
    schedules={10:{},50:{}};schedule_coverage=[]
    for item in manifest['calendars']:
        valid={day:at for day,at in item.get('scheduled',{}).items() if date.fromisoformat(day).year==item['year']}
        schedules[item['release_id']].update(valid)
        schedule_coverage.append({'year':item['year'],'release_id':item['release_id'],'matching_year_dates':len(valid),
                                  'returned_other_year_dates':len(item.get('scheduled',{}))-len(valid)})
    result=[];metadata=[];anchors=[]
    for item in manifest['series']:
        path=source_dir/(item['metric']+'.json')
        if not path.exists():continue
        document=json.loads(path.read_text());data=(document.get('payload',{}).get('result') or {}).get('data') or []
        metadata.append({'metric':item['metric'],'source':'eastmoney','input_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
                         'url':document['url'],'captured_at':document['captured_at'],'rows':len(data)})
        for raw in data:
            period=raw['REPORT_DATE'][:7];day=raw['PUBLISH_DATE'][:10]
            rid=10 if item['metric'].startswith('CPI_') else 50
            value,previous=number(raw.get('VALUE')),number(raw.get('PRE_VALUE'))
            row={'metric':item['metric'],'reference_period':period,'date':day,'source':'eastmoney','unit':item['unit'],
                 'value':value,'previous':previous,'difference_from_previous':difference(value,previous),
                 'difference_unit':'thousand_persons' if item['unit']=='thousand_persons' else 'pp',
                 'actual_value_present':value is not None,'scheduled_at':schedules[rid].get(day),
                 'schedule_basis':'fred_published_calendar' if day in schedules[rid] else 'publisher_date_only',
                 'publication_date_precision':'date_only','value_vintage':'current_capture_not_proven_first_release',
                 'captured_at':document['captured_at'],'raw_source_row':raw}
            result.append(row)
            if item['metric']=='CPI_HEADLINE_YOY_NSA':anchors.append(row)
    core_path=cache/'CPILFENS.json';core=json.loads(core_path.read_text())
    core_values=dict(sorted_points(core['rows']))
    for row in anchors:
        period=row['reference_period'];previous_period=str(month_shift(date.fromisoformat(period+'-01'),-1))[:7]
        actual,previous=core_index_yoy(core_values,period),core_index_yoy(core_values,previous_period)
        result.append({**row,'metric':'CPI_CORE_YOY_NSA','source':'fred','value':actual,'previous':previous,
                       'difference_from_previous':difference(actual,previous),
                       'actual_value_present':actual is not None,'raw_source_row':{'series_id':'CPILFENS','reference_period':period,
                       'formula':'(index / index_12_months_ago - 1) * 100; ROUND_HALF_UP(0.1)'},
                       'captured_at':None,'capture_note':'Retained BLS/FRED numeric snapshot; do not infer original publication receipt'})
    metadata.append({'metric':'CPI_CORE_YOY_NSA','source':'fred','input_sha256':hashlib.sha256(core_path.read_bytes()).hexdigest(),'series':'CPILFENS'})
    return result,metadata,schedule_coverage


def add_release_context(rows,spec):
    limit=spec['monthly_context']['prior_observations'];minimum=spec['monthly_context']['minimum_prior_observations']
    grouped=defaultdict(list)
    for row in rows:grouped[row['metric']].append(row)
    for entries in grouped.values():
        entries.sort(key=lambda row:(row['date'],row['reference_period']))
        for row in entries:
            # Same publication day, including a combined report, cannot be
            # used as prior information for another component/month.
            prior=[p for p in entries if p['date']<row['date'] and p['reference_period']<row['reference_period']][-limit:]
            row['value_context']=relative_context(row['value'],[p['value'] for p in prior],minimum)
            row['change_context']=relative_context(abs(row['difference_from_previous']) if row['difference_from_previous'] is not None else None,
                [abs(p['difference_from_previous']) if p['difference_from_previous'] is not None else None for p in prior],minimum)
    return rows


def observations_summary(rows,stocks,spec):
    valid=[r for r in rows if r.get('change') is not None]
    result={'observations':len(rows),'valid_changes':len(valid),'watch_or_large':sum(r['level']>=1 for r in valid),
            'large':sum(r['level']==2 for r in valid),'up':sum(r['level']>=1 and r['change']>0 for r in valid),
            'down':sum(r['level']>=1 and r['change']<0 for r in valid),
            'candidate_open_or_upgrade_events':sum(r.get('candidate_transition') is not None for r in valid),
            'trend_events_without_single_day_watch':sum(r.get('candidate_transition') is not None and r.get('no_single_day_watch_in_window') is True for r in valid)}
    result['stock_associations']={}
    for stock in stocks:
        measured=[r for r in valid if r.get('stocks',{}).get(stock,{}).get('same_day_close_return_pct') is not None]
        selected=[r for r in measured if r['level']>=1]
        result['stock_associations'][stock]={'all_measured_dates':len(measured),'threshold_dates':len(selected),
            'threshold_same_day_large_down':sum(r['stocks'][stock]['same_day_close_return_pct']<=spec['descriptive_large_down_bands_pct'][stock] for r in selected),
            'all_same_day_large_down':sum(r['stocks'][stock]['same_day_close_return_pct']<=spec['descriptive_large_down_bands_pct'][stock] for r in measured),
            'directions':{label:{'dates':len(group:=[r for r in selected if (r['change']>0)==up]),
                         'same_day_large_down':sum(r['stocks'][stock]['same_day_close_return_pct']<=spec['descriptive_large_down_bands_pct'][stock] for r in group)}
                         for label,up in (('UP',True),('DOWN',False))}}
    return result


def absent_release_periods(rows,metrics):
    if not rows:return {metric:[] for metric in metrics}
    first=min(date.fromisoformat(r['reference_period']+'-01') for r in rows)
    last=max(date.fromisoformat(r['reference_period']+'-01') for r in rows)
    periods=[];day=first
    while day<=last:periods.append(str(day)[:7]);day=month_shift(day,1)
    return {metric:[period for period in periods if period not in {r['reference_period'] for r in rows if r['metric']==metric}] for metric in metrics}


def run(cache,inputs,registration,output):
    output.mkdir(parents=True,exist_ok=False)
    spec=json.loads(registration.read_text());start,end=map(date.fromisoformat,(spec['start'],spec['end']))
    stocks={name:sorted_points(json.loads((cache/(series+'.json')).read_text())['rows'],end) for name,series in spec['stock_sources'].items()}
    macro_rows=[];sources=[];summaries={}
    for metric,series in spec['daily_sources'].items():
        path=cache/(series+'.json')
        if not path.exists():sources.append({'metric':metric,'available':False});continue
        body=json.loads(path.read_text());points=sorted_points(body['rows'],end)
        sources.append({'metric':metric,'series':series,'source':body.get('source'),'url':body.get('url'),
                        'first':str(points[0][0]),'last':str(points[-1][0]),'input_sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
        for lag in (1,5):
            rows=macro_changes(points,metric,lag,spec['bands'][metric],start,end)
            for row in rows:row['stocks']={name:stock_reactions(values,date.fromisoformat(row['date'])) for name,values in stocks.items()}
            macro_rows.extend(rows);window='daily' if lag==1 else 'five_observations'
            summaries[metric+':'+window]={'full':observations_summary(rows,stocks,spec),
                'blocks':{b['name']:observations_summary([r for r in rows if b['start']<=r['date']<=b['end']],stocks,spec) for b in spec['blocks']}}
    manifest=json.loads((inputs/'manifest.json').read_text())
    releases,release_sources,schedule_coverage=release_observations(inputs,cache,manifest,spec)
    releases=add_release_context(releases,spec)
    releases=[r for r in releases if spec['start']<=r['date']<=spec['end']]
    for row in releases:row['stocks']={name:stock_reactions(values,date.fromisoformat(row['date'])) for name,values in stocks.items()}
    absent=absent_release_periods(releases,spec['release_metrics'])
    release_summary={}
    for metric in spec['release_metrics']:
        rows=[r for r in releases if r['metric']==metric]
        release_summary[metric]={'rows':len(rows),'actuals':sum(r['actual_value_present'] for r in rows),
                                 'missing':sum(not r['actual_value_present'] for r in rows),
                                 'absent_source_reference_periods':absent[metric],
                                 'dates':sorted({r['date'] for r in rows})}
    for name,rows in [('daily_observations',macro_rows),('release_observations',releases)]:
        (output/(name+'.jsonl')).write_text(''.join(json.dumps(r,ensure_ascii=False,allow_nan=False)+'\n' for r in rows))
    (output/'absent_release_periods.json').write_text(json.dumps({'absent_reference_periods':absent,
        'meaning':'Missing source records, not invented release events. No publication timestamp or stock return is assigned to an absent observation.'},indent=2)+'\n')
    case_days=['2026-10-12','2026-10-13','2026-10-14','2026-10-15','2026-10-16']
    cases={day:{'macro':[r for r in macro_rows if r['date']==day and r['window']=='daily'],
                'releases':[r for r in releases if r['date']==day],
                'stocks':{name:stock_reactions(values,date.fromisoformat(day)) for name,values in stocks.items()}} for day in case_days}
    result={'created_at':datetime.now(timezone.utc).isoformat(),'specification':spec,
            'code_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'registration_sha256':hashlib.sha256(registration.read_bytes()).hexdigest(),
            'sources':sources,'release_sources':release_sources,'schedule_coverage':schedule_coverage,
            'macro_summaries':summaries,'release_summary':release_summary,'recent_case':cases,
            'operating_replay_note':'Additional descriptive open/upgrade counts and single-day-quiet trend coverage after the initial run; unchanged bands, source units and stock cutoffs. No equity-outcome parameter selection.',
            'prediction_model_fitted':False,'historical_first_release_vintage_claimed':False,'production_rules_changed':False}
    (output/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    print(json.dumps({'output':str(output),'daily_rows':len(macro_rows),'release_rows':len(releases),
                      'release_summary':release_summary,'macro_summaries':summaries},ensure_ascii=False))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('cache','inputs','registration','output'):parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args();run(args.cache,args.inputs,args.registration,args.output)
