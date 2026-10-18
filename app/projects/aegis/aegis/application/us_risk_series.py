"""Read-only chart series; source streams and original observation clocks stay distinct."""
from datetime import datetime, timedelta, timezone
import math
import httpx
from aegis.domain.macro_release import utc_time
from aegis.domain.us_cash_calendar import cash_clock, is_cash_session
from datetime import date

METRICS={'SPX','NDX','SOX','SPY','QQQ','SOXX','VIX','US2Y','US10Y','US30Y','BRENT','DXY'}


async def series(service, metric, frequency, days, as_of=None):
    if metric not in METRICS or frequency not in ('daily','quote') or not 1<=days<=3660:
        raise ValueError('Invalid metric, frequency or chart window')
    now=datetime.now(timezone.utc);at=utc_time(as_of) if as_of else now
    if at>now:raise ValueError('as_of cannot be in the future')
    start=(at-timedelta(days=days)).date().isoformat()
    async with httpx.AsyncClient(base_url=service.url,timeout=30,transport=service.transport) as client:
        rows=await service._pages(client,'/api/v2/us-risk/observations',
            {'metric':metric,'frequency':frequency,'start_date':start,'as_of':at.isoformat(),'limit':5000})
    versions={};completed=cash_clock(at)['completed_session']
    for row in rows:
        if row['metric']!=metric or row['frequency']!=frequency:continue
        if row['observation_date']<start or row['observation_date']>at.date().isoformat():continue
        if frequency=='daily' and metric in {'SPX','NDX','SOX','SPY','QQQ','SOXX','VIX'} and (row['observation_date']>completed or not is_cash_session(date.fromisoformat(row['observation_date']))):continue
        if utc_time(row['first_seen_at'])>at or utc_time(row['received_at'])>at:continue
        if frequency=='quote' and (not row.get('source_at') or utc_time(row['source_at'])>at):continue
        if not math.isfinite(float(row['value'])):continue
        key=(row['source'],row['provider_identity'],row['observation_date'],row.get('source_at'))
        old=versions.get(key)
        if old is None or (utc_time(row['first_seen_at']),row['observation_id'])>(utc_time(old['first_seen_at']),old['observation_id']):versions[key]=row
    streams={}
    for row in versions.values():
        key=(row['source'],row['provider_identity'],row['unit'])
        stream=streams.setdefault(key,{'metric':metric,'source':row['source'],'provider_identity':row['provider_identity'],
            'frequency':frequency,'unit':row['unit'],'points':[]})
        stream['points'].append({'date':row['observation_date'],'source_at':row.get('source_at'),
            'value':row['value'],'observation_id':row['observation_id'],
            'first_seen_at':row['first_seen_at'],'received_at':row['received_at']})
    for item in streams.values():item['points'].sort(key=lambda p:(p['date'],utc_time(p['source_at']) if p['source_at'] else utc_time(p['date']+'T00:00:00Z')))
    return {'metric':metric,'frequency':frequency,'as_of':at.isoformat(),'start_date':start,
        'cash_completed_session':completed,'streams':[streams[k] for k in sorted(streams)],'input_access_mode':'READ_ONLY_GET'}
