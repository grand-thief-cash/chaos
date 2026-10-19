"""CPI release facts and causal expectation vintages, independent of risk scores."""
from __future__ import annotations
from copy import deepcopy
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
import hashlib
import json
import math
import re
from zoneinfo import ZoneInfo

UTC=timezone.utc
METRICS={('','月率季调后'):'CPI_HEADLINE_MOM_SA',('核心','月率季调后'):'CPI_CORE_MOM_SA',
         ('','年率未季调'):'CPI_HEADLINE_YOY_NSA',('核心','年率未季调'):'CPI_CORE_YOY_NSA'}
FF_METRICS={'CPI m/m':'CPI_HEADLINE_MOM_SA','Core CPI m/m':'CPI_CORE_MOM_SA',
            'CPI y/y':'CPI_HEADLINE_YOY_NSA','Core CPI y/y':'CPI_CORE_YOY_NSA'}


def utc_time(value):
    result=datetime.fromisoformat(value.replace('Z','+00:00')) if isinstance(value,str) else value
    if result.tzinfo is None or result.utcoffset() is None:raise ValueError('An explicit timezone is required')
    return result.astimezone(UTC)


def percentage(value):
    if value is None or str(value).strip() in ['', '-', '--', '---', '待公布', '未公布']:
        return None
    try:result=float(Decimal(str(value).strip().removesuffix('%')))
    except InvalidOperation as exc:raise ValueError('Unrecognized percentage') from exc
    if not math.isfinite(result):raise ValueError('Non-finite percentage')
    return result


def observation(metric,scheduled_at,received_at,source,actual,consensus,previous,reference_period=None,source_title=''):
    at=utc_time(scheduled_at).isoformat();received=utc_time(received_at).isoformat()
    key=hashlib.sha256((metric+'|'+at).encode()).hexdigest()
    return {'event_key':key,'metric':metric,'unit':'percent','scheduled_at':at,
        'received_at':received,'source':source,'actual':percentage(actual),
        'consensus':percentage(consensus),'previous':percentage(previous),
        'reference_period':reference_period,'source_title':source_title,
        'source_actual_updated_at':None}


def parse_baidu(payload,received_at):
    if payload.get('ResultCode')!=0:raise ValueError('Baidu calendar did not return data')
    result=[]
    for day in (payload.get('Result') or {}).get('calendarInfo',[]):
        for row in day.get('list',[]):
            if row.get('region')!='美国':continue
            match=re.fullmatch(r'美国(1[0-2]|[1-9])月(核心)?CPI(月率季调后|年率未季调)\(%\)',row.get('title',''))
            if not match:continue
            month,core,basis=match.groups();month=int(month)
            at=datetime.fromisoformat(row['date']+'T'+row['time']).replace(tzinfo=ZoneInfo('Asia/Shanghai'))
            ny=at.astimezone(ZoneInfo('America/New_York'))
            year=ny.year-int(month>ny.month)
            result.append(observation(METRICS[(core or '',basis)],at,received_at,'baidu',
                row.get('pubVal'),row.get('indicateVal'),row.get('formerVal'),
                f'{year:04d}-{month:02d}',row['title']))
    return result


def parse_forexfactory(payload,received_at):
    result=[]
    for row in payload:
        if row.get('country')!='USD' or row.get('title') not in FF_METRICS:continue
        # This published export has no actual field or reference month.
        result.append(observation(FF_METRICS[row['title']],row['date'],received_at,'forexfactory',
            None,row.get('forecast'),row.get('previous'),source_title=row['title']))
    return result


def append_vintages(existing,incoming):
    """Deduplicate unchanged polls, retain revisions and reversions immutably."""
    journal=deepcopy(existing);last={}
    for record in journal:last[(record['source'],record['event_key'],record.get('reference_period'))]=record
    for item in sorted(incoming,key=lambda x:utc_time(x['received_at'])):
        item=deepcopy(item);stream=(item['source'],item['event_key'],item.get('reference_period'))
        item['capture_phase']='PRE_RELEASE' if utc_time(item['received_at'])<utc_time(item['scheduled_at']) else 'POST_SCHEDULE'
        content={k:v for k,v in item.items() if k!='received_at'}
        content_hash=hashlib.sha256(json.dumps(content,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        previous=last.get(stream)
        if previous and previous['content_hash']==content_hash:continue
        if previous and utc_time(item['received_at'])<utc_time(previous['first_seen_at']):
            raise ValueError('Out-of-order capture must be reconciled without rewriting history')
        item['content_hash']=content_hash;item['first_seen_at']=item.pop('received_at')
        item['observation_id']=hashlib.sha256((content_hash+'|'+item['first_seen_at']).encode()).hexdigest()
        journal.append(item);last[stream]=item
    return journal


def available_time(record):
    captured=utc_time(record['first_seen_at'])
    ingested=record.get('received_at')
    return max(captured,utc_time(ingested)) if ingested else captured


_DEFAULT_PERIOD=object()


def capture_order(row):
    return (utc_time(row['first_seen_at']),available_time(row),row.get('observation_id',''))


def release_views(journal,as_of):
    """Retain each reference month of a combined publication independently."""
    at=utc_time(as_of);result=[]
    for key in sorted({r['event_key'] for r in journal}):
        rows=[r for r in journal if r['event_key']==key and available_time(r)<=at]
        periods=sorted({r['reference_period'] for r in rows if r.get('reference_period')})
        for period in periods or [None]:
            view=release_view(rows,key,at,reference_period=period)
            if view:result.append(view)
    return result


def release_view(journal,event_key,as_of,*,reference_period=_DEFAULT_PERIOD):
    as_of=utc_time(as_of)
    rows=[x for x in journal if x['event_key']==event_key and available_time(x)<=as_of]
    if not rows:return None
    scheduled=utc_time(rows[0]['scheduled_at'])
    all_actuals=[x for x in rows if x['actual'] is not None and scheduled<=utc_time(x['first_seen_at'])]
    known_periods={x['reference_period'] for x in all_actuals if x.get('reference_period')}
    if reference_period is _DEFAULT_PERIOD:
        reference_period=max(known_periods or {r['reference_period'] for r in rows if r.get('reference_period')},default=None)
    forecasts=[x for x in rows if x.get('reference_period')==reference_period or
               (x.get('reference_period') is None and len(known_periods)<=1)]
    actuals=sorted([x for x in all_actuals if x.get('reference_period')==reference_period],key=capture_order)
    selected=[x for x in rows if x.get('reference_period')==reference_period]
    if not selected:return None
    if actuals:
        first=actuals[0];latest=actuals[-1];source=latest['source']
    else:first=latest=None;source='baidu'
    priors=[x for x in forecasts if x['consensus'] is not None and available_time(x)<scheduled]
    same_source=[x for x in priors if x['source']==source]
    prior=max(same_source or priors,key=capture_order) if priors else None
    public_forecasts=[x for x in forecasts if x['consensus'] is not None]
    public_same=[x for x in public_forecasts if x['source']==source]
    public=max(public_same or public_forecasts,key=capture_order) if public_forecasts else None
    revision_count=0;previous_revision_count=0;last_row=None
    for row in [x for x in actuals if x['source']==source]:
        if last_row is not None:
            if row['actual']!=last_row['actual']:revision_count+=1
            if row['previous']!=last_row['previous']:previous_revision_count+=1
        last_row=row
    delta=float(Decimal(str(latest['actual']))-Decimal(str(prior['consensus']))) if latest and prior else None
    unit=rows[0].get('unit') or ('thousand_persons' if rows[0]['metric']=='NFP_PAYROLL_CHANGE_SA' else 'percent')
    return {'event_key':event_key,'metric':rows[0]['metric'],'unit':unit,'scheduled_at':scheduled.isoformat(),
        'reference_period':reference_period,
        'actual_observation_id':latest.get('observation_id') if latest else None,
        'actual':latest['actual'] if latest else None,'actual_source':source if latest else None,
        'previous':latest['previous'] if latest else max(selected,key=capture_order)['previous'],
        'actual_first_seen_at':first['first_seen_at'] if first else None,
        'actual_available_at':available_time(first).isoformat() if first else None,
        'published_consensus':public['consensus'] if public else None,
        'published_consensus_source':public['source'] if public else None,
        'published_consensus_first_seen_at':public['first_seen_at'] if public else None,
        'pre_release_consensus':prior['consensus'] if prior else None,
        'consensus_observation_id':prior.get('observation_id') if prior else None,
        'consensus_source':prior['source'] if prior else None,
        'consensus_first_seen_at':prior['first_seen_at'] if prior else None,
        'consensus_available_at':available_time(prior).isoformat() if prior else None,
        'surprise_pp':delta if unit=='percent' else None,'surprise_value':delta,
        'surprise_unit':'pp' if unit=='percent' else unit,'actual_revision_count':revision_count,
        'previous_revision_count':previous_revision_count,
        'state':'RELEASED' if latest else 'SCHEDULED','as_of':as_of.isoformat()}
