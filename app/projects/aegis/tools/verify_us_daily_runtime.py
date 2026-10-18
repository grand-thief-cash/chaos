"""Synthetic daily lifecycle over actual loopback Go HTTP/Postgres and ASGI."""
import argparse
import asyncio
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sys


async def run(root,url,output):
    if not url.startswith('http://127.0.0.1:'):raise ValueError('Private loopback only')
    output.resolve().relative_to((root/'logs').resolve())
    sys.path.insert(0,str(root/'app/projects/aegis'))
    import httpx
    from aegis.application.us_daily_worker import USDailyWorker
    from aegis.api import create_app
    from aegis.config import AppConfig,DomesticMarketConfig,IndexConfig
    from aegis.domain.us_cash_calendar import is_cash_session
    stamp=datetime.now(timezone.utc).isoformat()
    rows=[];day=date(2026,6,1)
    while day<=date(2026,10,16):
        if is_cash_session(day):
            rows.append(dict(metric='SPX',source='fred',provider_identity='SP500',frequency='daily',
                observation_date=day.isoformat(),source_at=None,first_seen_at=stamp,
                value=100+.1*(len(rows)%2),unit='index_points',baseline_value=None,baseline_kind='',baseline_date=None,
                raw_payload={'fixture_type':'synthetic R33 lifecycle, not an actual market close'}))
        day+=timedelta(days=1)
    checks={}
    workers=[]
    async with httpx.AsyncClient(base_url=url,timeout=30) as client:
        async def post_rows(input_rows):
            r=await client.post('/api/v2/us-risk/observations/upsert',json=input_rows);r.raise_for_status();return r.json()
        async def states():
            r=await client.get('/api/v2/us-risk/daily-states/latest');r.raise_for_status();return r.json()['data']
        async def notices():
            r=await client.get('/api/v2/us-risk/notices');r.raise_for_status();return r.json()['data']
        async def tick():
            worker=USDailyWorker(url);workers.append(worker);return await worker.tick()
        await post_rows([r for r in rows if r['observation_date']<='2026-10-08'])
        first=await tick();before=await states()
        checks['bootstrap_reconstructs_finalized_state']=first['channels']['SPX']['session']=='2026-10-08' and len(before)==1 and before[0]['bootstrap'] and not before[0]['payload']['warmup']
        checks['bootstrap_no_retrospective_notice']=not await notices()
        restarted=await tick()
        checks['new_worker_unchanged_tick_no_duplicate']=restarted['channels']['SPX']['new_states']==0 and (await states())[0]['state_id']==before[0]['state_id']
        def row_for(day,value):return {**next(r for r in rows if r['observation_date']==day),'value':value}
        await post_rows([row_for('2026-10-09',98.9)])
        parallel=await asyncio.gather(tick(),tick())
        opened=await notices();current=await states()
        checks['concurrent_ticks_one_open']=len(opened)==1 and opened[0]['transition']=='OPEN' and current[0]['payload']['lifecycle']['level']==1
        await tick()
        checks['restart_does_not_repeat_open']=len(await notices())==1
        before_ingestion=datetime.now(timezone.utc).isoformat()
        await post_rows([row_for('2026-10-12',95.)]);await tick()
        high=(await states())[0];events=await notices()
        checks['acute_high_upgrade_once']=high['payload']['lifecycle']['level']==2 and sorted(e['transition'] for e in events)==['OPEN','UPGRADE']
        await tick();checks['duplicate_high_no_new_notice']=len(await notices())==2
        frozen=await client.get('/api/v2/us-risk/daily-states/latest',params={'as_of':before_ingestion});frozen.raise_for_status()
        checks['asof_uses_real_ingestion_not_source_date']=frozen.json()['data'][0]['source_session']=='2026-10-09'
        await post_rows([row_for('2026-10-13',97.5)]);await tick()
        quiet=(await states())[0]['payload']['lifecycle']
        checks['first_quiet_day_keeps_high_episode']=quiet['quiet_sessions']==1 and quiet['active'] and quiet['level']==2
        await tick();checks['duplicate_tick_does_not_advance_quiet_count']=(await states())[0]['payload']['lifecycle']['quiet_sessions']==1
        await post_rows([row_for('2026-10-14',99.5)]);await tick()
        recovered=(await states())[0]['payload']['lifecycle']
        checks['second_completed_quiet_day_resolves']=not recovered['active'] and any(e['transition']=='RESOLVE' for e in await notices())
        # A gap cannot be counted as quiet; it becomes available after real backfill.
        await post_rows([row_for('2026-10-16',96.5)]);gap=await tick()
        checks['missing_cash_session_preserves_prior_state']='SPX' in gap['errors'] and (await states())[0]['source_session']=='2026-10-14'
        await post_rows([row_for('2026-10-15',99.6)]);filled=await tick()
        checks['real_backfill_resumes_next_session']=not filled['errors'] and (await states())[0]['source_session']=='2026-10-16'
        final=(await states())[0];saved_count=len(await notices())
        revised=row_for('2026-10-15',99.7);revised['first_seen_at']=datetime.now(timezone.utc).isoformat()
        await post_rows([revised]);revision=await tick()
        checks['processed_revision_requires_explicit_replay']='SPX' in revision['errors'] and (await states())[0]['state_id']==final['state_id'] and len(await notices())==saved_count
        cfg=AppConfig(macro_phoenixa_url=url,domestic_market=DomesticMarketConfig(indices=[IndexConfig(exchange='SH',symbol='000300',name='CSI300')]))
        app=create_app(cfg)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://aegis') as consumer:
            response=await consumer.get('/api/v1/risk/us/overview')
        body=response.json();spx=next(r for r in body['market_channels'] if r['asset']=='SPX')
        checks['actual_overview_consumes_persisted_daily_state']=response.status_code==200 and body['lifecycle_status']=='PERSISTED_DAILY_STATE' and spx['daily_state']['state_id']==final['state_id']
        checks['intraday_facts_survive_daily_revision_problem']=spx['quote']['value']==7659.44 and spx['quote_daily_pressure'] and len(body['macro_factors'])==6
        checks['in_product_notice_evidence_retained']=len(body['notices'])==saved_count and all(e['evidence']['last_session']==e['source_session'] for e in body['notices'])
        checks['empty_other_channels_not_faked']=all(r['daily_state'] is None for r in body['market_channels'] if r['asset']!='SPX')
        # Real production lifespan wiring, replacing only the worker's external work.
        lifecycle_app=create_app(cfg.model_copy(update={'us_daily_enabled':True}))
        started=asyncio.Event();stopped=asyncio.Event()
        async def fake_run():
            started.set()
            try:await asyncio.Event().wait()
            finally:stopped.set()
        lifecycle_app.state.us_daily_worker.run=fake_run
        async with lifecycle_app.router.lifespan_context(lifecycle_app):
            await asyncio.wait_for(started.wait(),2)
        checks['worker_lifespan_starts_and_cancels']=started.is_set() and stopped.is_set()
    result={'passed':all(checks.values()),'checks':checks,'overview':body,'final_state':final,
        'scope':'synthetic daily closes clearly labelled, actual Go HTTP/private PostgreSQL/Aegis ASGI; source latency and real notification delivery unmeasured',
        'verified_at':datetime.now(timezone.utc).isoformat()}
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'passed':result['passed'],'checks':checks},indent=2))
    return 0 if result['passed'] else 1


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--phoenixa-url',required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();raise SystemExit(asyncio.run(run(a.root.resolve(),a.phoenixa_url,a.output)))
