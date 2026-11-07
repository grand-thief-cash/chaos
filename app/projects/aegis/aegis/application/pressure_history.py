"""Actual as-of checkpoint history; never paint retrospectively imported states into the past."""
import asyncio
from datetime import datetime, timedelta, time, timezone
import time as clock
from zoneinfo import ZoneInfo
import httpx
from aegis.domain.macro_release import utc_time
from aegis.domain.us_cash_calendar import cash_clock,is_cash_session

ASSETS=('SPX','NDX','SOX')
RANK={'NORMAL':0,'RECOVERING':1,'WATCH':2,'HIGH':3,'UNKNOWN':None}

def snapshot(rows, at, session):
    at=utc_time(at);assets={}
    for row in rows:
        if row['asset'] not in ASSETS or row['rule_version']!='R33_DAILY_R26_V1':continue
        if row['source_session']>session or utc_time(row['received_at'])>at or utc_time(row['evaluated_at'])>at:continue
        payload=row['payload']
        if payload.get('warmup'):continue
        life=payload['lifecycle'];asset=row['asset']
        previous=assets.get(asset)
        if previous and previous['source_session']>=row['source_session']:continue
        level='NORMAL' if not life['active'] else 'RECOVERING' if life['phase']=='RECOVERING' else 'HIGH' if life['level']>=2 else 'WATCH'
        drawdown=(float(life['close'])/float(life['anchor'])-1)*100 if life['active'] and life.get('anchor') else 0.
        assets[asset]={'level':level,'degree':RANK[level],'drawdown_pct':drawdown,'source_session':row['source_session'],'state_id':row['state_id'],'severity':life['level'] if life['active'] else 0}
    # Missing channels stay unknown. Existing positive risk evidence remains usable.
    ranks=[x['degree'] for x in assets.values()]
    active=[v for v in assets.values() if v['level']!='NORMAL']
    degree=(1 if all(v['level']=='RECOVERING' for v in active) else 3 if any(v['severity']>=2 for v in active) else 2) if active else 0 if len(assets)==3 else None
    return {'date':session,'as_of':at.isoformat(),'degree':degree,'assets':assets}

async def history(service, days=30, as_of=None):
    now=datetime.now(timezone.utc);at=utc_time(as_of) if as_of else now
    if at>now or not 7<=days<=120:raise ValueError('Invalid history date/window')
    key=days
    async with service._pressure_lock:
        cached=service._pressure_cache.get(key) if as_of is None else None
        if cached and cached[0]>clock.monotonic():return cached[1]
        zone=ZoneInfo('America/New_York');last=cash_clock(at)['quote_session']
        start=at.astimezone(zone).date()-timedelta(days=days)
        dates=[start+timedelta(days=i) for i in range(days+1) if is_cash_session(start+timedelta(days=i)) and (start+timedelta(days=i)).isoformat()<=last]
        semaphore=asyncio.Semaphore(4)
        async with httpx.AsyncClient(base_url=service.url,timeout=20,transport=service.transport) as client:
            async def one(day):
                evaluated=at if day.isoformat()==last else min(at,datetime.combine(day,time(23,59,59),zone).astimezone(timezone.utc))
                try:
                    async with semaphore:
                        rows=await service._pages(client,'/api/v2/us-risk/daily-states/latest',{'as_of':evaluated.isoformat()})
                    return snapshot(rows,evaluated,day.isoformat())
                except (httpx.HTTPError,KeyError,ValueError,RuntimeError):
                    return {'date':day.isoformat(),'as_of':evaluated.isoformat(),'degree':None,'assets':{}}
            points=await asyncio.gather(*(one(day) for day in dates))
        current=await service.signal(at)
        if points:
            points[-1]['degree']=RANK[current['level']]
            points[-1]['current_signal']=current['level']
        result={'as_of':at.isoformat(),'days':days,'basis':'ACTUAL_AS_OF_CHECKPOINTS','points':points}
        if as_of is None:service._pressure_cache[key]=(clock.monotonic()+30,result)
        return result
