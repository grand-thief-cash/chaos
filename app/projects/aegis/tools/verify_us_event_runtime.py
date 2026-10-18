"""Synthetic CPI schedule with actual HTTP receipt before/after publication."""
import argparse
import asyncio
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import sys


async def run(root,url,output):
    if not url.startswith('http://127.0.0.1:'):raise ValueError('Private loopback only')
    output.resolve().relative_to((root/'logs').resolve())
    sys.path.insert(0,str(root/'app/projects/aegis'))
    import httpx
    from aegis.application.us_event_worker import USFactEventWorker
    from aegis.api import create_app
    from aegis.config import AppConfig,DomesticMarketConfig,IndexConfig
    from aegis.domain.macro_release import utc_time
    planned=(datetime.now(timezone.utc)+timedelta(seconds=4)).replace(microsecond=0)
    checks={};metric='CPI_HEADLINE_MOM_SA'
    async with httpx.AsyncClient(base_url=url,timeout=20) as client:
        async def post_release(source,actual,consensus):
            stamp=datetime.now(timezone.utc).isoformat()
            row=dict(metric=metric,source=source,scheduled_at=planned.isoformat(),first_seen_at=stamp,actual=actual,consensus=consensus,previous=.1,reference_period='2026-09',unit='percent',raw_payload={'fixture_type':'synthetic near-future CPI timing, not a market publication'})
            r=await client.post('/api/v2/macro-risk/releases/upsert',json=[row]);r.raise_for_status()
            r=await client.get('/api/v2/macro-risk/releases',params={'start_date':'2026-10-01','limit':5000});r.raise_for_status()
            return max((v for v in r.json()['data'] if v['source']==source and v['metric']==metric and utc_time(v['scheduled_at'])==planned),key=lambda v:utc_time(v['first_seen_at']))
        async def events():
            r=await client.get('/api/v2/us-risk/events');r.raise_for_status();return r.json()['data']
        prior=await post_release('forexfactory',None,.2)
        worker=USFactEventWorker(url)
        first=await worker.tick();rows=await events()
        checks['prepare_in_future_window_once']=first['inserted']==1 and len(rows)==1 and rows[0]['kind']=='CPI_PREPARE'
        await USFactEventWorker(url).tick();checks['new_worker_prepare_deduplicated']=len(await events())==1
        await asyncio.sleep(max(0,(planned-datetime.now(timezone.utc)).total_seconds()+.03))
        before_ingestion=datetime.now(timezone.utc).isoformat()
        actual=await post_release('baidu',0,None)
        late=await post_release('forexfactory',None,.4)
        bad=dict(kind='CPI_ACTUAL',observation_id=actual['observation_id'],consensus_observation_id=late['observation_id'],evaluated_at=datetime.now(timezone.utc).isoformat(),ruleset_version='R35_EVENT_FACTS_V1')
        rejected=await client.post('/api/v2/us-risk/events',json=[bad])
        checks['postrelease_consensus_cannot_be_relabelled_prior']=rejected.status_code==400 and len(await events())==1
        result=await worker.tick();rows=await events();released=[r for r in rows if r['kind']=='CPI_RELEASE']
        checks['actual_zero_preserved']=result['inserted']==1 and len(released)==1 and released[0]['evidence']['actual']==0
        checks['real_http_prior_archived_before_release']=released[0]['consensus_observation_id']==prior['observation_id'] and released[0]['evidence']['pre_release_consensus']==.2 and released[0]['evidence']['surprise_pp']==-.2
        await USFactEventWorker(url).tick();checks['new_worker_actual_no_repeat']=len(await events())==2
        frozen=await client.get('/api/v2/us-risk/events',params={'as_of':before_ingestion});frozen.raise_for_status()
        checks['asof_does_not_backdate_actual_notice']=len(frozen.json()['data'])==1 and frozen.json()['data'][0]['kind']=='CPI_PREPARE'
        update=await post_release('baidu',.1,None);result=await worker.tick();rows=await events();updates=[r for r in rows if r['kind']=='CPI_UPDATE']
        checks['source_actual_update_distinct_and_preserves_zero_previous']=result['inserted']==1 and len(updates)==1 and updates[0]['evidence']['previous_source_actual']==0 and updates[0]['evidence']['actual']==.1
        await post_release('baidu',.1,.9);await worker.tick();checks['consensus_only_edit_no_actual_notice']=len(await events())==3
        cfg=AppConfig(macro_phoenixa_url=url,domestic_market=DomesticMarketConfig(indices=[IndexConfig(exchange='SH',symbol='000300',name='CSI300')]))
        app=create_app(cfg)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://aegis') as consumer:
            response=await consumer.get('/api/v1/risk/us/overview')
        body=response.json();kinds={n.get('kind','DAILY_CLOSE') for n in body['notices']}
        checks['actual_overview_retains_daily_and_new_event_kinds']=response.status_code==200 and {'DAILY_CLOSE','CPI_PREPARE','CPI_RELEASE','CPI_UPDATE'}<=kinds
        checks['independent_market_facts_preserved']=len(body['market_channels'])==3 and body['market_channels'][0]['quote']['value']==7659.44 and len(body['macro_factors'])==6
        checks['event_worker_defaults_disabled']=body['event_worker']['enabled'] is False
        lifecycle=create_app(cfg.model_copy(update={'us_events_enabled':True}));started=asyncio.Event();stopped=asyncio.Event()
        async def fake_run():
            started.set()
            try:await asyncio.Event().wait()
            finally:stopped.set()
        lifecycle.state.us_event_worker.run=fake_run
        async with lifecycle.router.lifespan_context(lifecycle):await asyncio.wait_for(started.wait(),2)
        checks['event_task_starts_and_cancels']=started.is_set() and stopped.is_set()
    record={'passed':all(checks.values()),'checks':checks,'events':rows,'overview':body,
        'scope':'synthetic CPI schedule/values, actual loopback HTTP receipt before/after planned seconds and actual Go/PostgreSQL/ASGI; not real CPI latency or market effectiveness',
        'verified_at':datetime.now(timezone.utc).isoformat()}
    output.write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n');print(json.dumps({'passed':record['passed'],'checks':checks},indent=2))
    return 0 if record['passed'] else 1


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--phoenixa-url',required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();raise SystemExit(asyncio.run(run(a.root.resolve(),a.phoenixa_url,a.output)))
