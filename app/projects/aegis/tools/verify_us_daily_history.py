"""Retained actual FRED/Cboe daily history through private HTTP/SQL runtime."""
import argparse
import asyncio
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import sys


async def run(root,url,output):
    if not url.startswith('http://127.0.0.1:'):raise ValueError('Private loopback only')
    output.resolve().relative_to((root/'logs').resolve())
    sys.path.insert(0,str(root/'app/projects/aegis'))
    import httpx
    from aegis.application.us_daily_worker import USDailyWorker
    from aegis.application.us_risk_service import USRiskService
    cache=root/'logs/macro-market-research-20261018'
    sources=[('SPX','SP500','fred','SP500'),('NDX','NASDAQ100','fred','NASDAQ100'),('SOX','NASDAQSOX','fred','NASDAQSOX'),('VIX','VIX','cboe','VIX')]
    rows=[];hashes={};counts={}
    for metric,name,source,identity in sources:
        path=cache/(name+'.json');raw=path.read_bytes();data=json.loads(raw)
        hashes[name]=hashlib.sha256(raw).hexdigest();count=0
        for r in data['rows']:
            if r['date']<'2010-01-01':continue
            rows.append(dict(metric=metric,source=source,provider_identity=identity,frequency='daily',
                observation_date=r['date'],source_at=None,first_seen_at=data['retrieved_at'],value=r['value'],unit='index_points',
                baseline_value=None,baseline_kind='',baseline_date=None,source_title=data.get('source') or name,
                raw_payload={'fixture_type':'retained actual daily history','cache_sha256':hashes[name],'original_url':data['url']}))
            count+=1
        counts[metric]=count
    async with httpx.AsyncClient(base_url=url,timeout=60) as client:
        inserted=0
        for i in range(0,len(rows),1000):
            r=await client.post('/api/v2/us-risk/observations/upsert',json=rows[i:i+1000]);r.raise_for_status();inserted+=r.json()['inserted']
        worker=USDailyWorker(url);first=await worker.tick()
        from aegis.application.us_event_worker import USFactEventWorker
        event_archive_check=await USFactEventWorker(url).tick()
        body=await USRiskService(url).overview()
        state_ids={r['asset']:r['daily_state']['state_id'] for r in body['market_channels'] if r['daily_state']}
        second=await USDailyWorker(url).tick()
        body_after=await USRiskService(url).overview()
    from aegis.api import create_app
    from aegis.config import AppConfig,DomesticMarketConfig,IndexConfig
    cfg=AppConfig(macro_phoenixa_url=url,domestic_market=DomesticMarketConfig(indices=[IndexConfig(exchange='SH',symbol='000300',name='CSI300')]))
    app=create_app(cfg)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://aegis') as consumer:
        actual_overview=await consumer.get('/api/v1/risk/us/overview');actual_overview.raise_for_status();body=actual_overview.json()
        charts={}
        for metric,frequency in [('SPX','daily'),('NDX','daily'),('US10Y','daily'),('BRENT','quote'),('DXY','quote')]:
            response=await consumer.get('/api/v1/risk/us/series',params={'metric':metric,'frequency':frequency,'days':30})
            response.raise_for_status();charts[metric]=response.json()
        forbidden=await consumer.get('/api/v1/risk/us/series',params={'metric':'CPI'})
    channels={r['asset']:r for r in body['market_channels']}
    checks={
        'actual_history_event_worker_does_not_broadcast_archives':not event_archive_check['errors'] and event_archive_check['inserted']==0,
        'retained_actual_history_stored':inserted==len(rows),
        'all_three_daily_channels_initialized':not first['errors'] and len(state_ids)==3,
        'no_historical_bootstrap_notices':not body['notices'],
        'restart_no_duplicate_states':not second['errors'] and all(r['new_states']==0 for r in second['channels'].values()),
        'state_ids_stable_after_restart':state_ids=={r['asset']:r['daily_state']['state_id'] for r in body_after['market_channels'] if r['daily_state']},
        'spx_actual_daily_reference':channels['SPX']['daily_state']['session']=='2026-10-16',
        'nasdaq_actual_daily_lag_explicit':channels['NDX']['daily_state']['session']=='2026-10-15' and channels['SOX']['daily_state']['session']=='2026-10-15',
        'cash_quotes_not_promoted_to_final_daily':channels['NDX']['quote']['observation_date']=='2026-10-16' and channels['NDX']['daily_state']['session']!=channels['NDX']['quote']['observation_date'],
        'six_macro_facts_preserved':len(body['macro_factors'])==6,
        'no_forecast_probability':body['forecast_probabilities'] is None,
    }
    checks.update({
        'actual_overview_route_envelope':actual_overview.status_code==200 and body['daily_worker']['enabled'] is False,
        'actual_spx_chart_daily_reference':charts['SPX']['streams'][0]['points'][-1]['date']=='2026-10-16',
        'actual_ndx_chart_does_not_invent_oct16_daily':charts['NDX']['streams'][0]['points'][-1]['date']=='2026-10-15',
        'actual_daily_charts_no_fabricated_midnight_update':all(p['source_at'] is None for metric in ('SPX','NDX','US10Y') for stream in charts[metric]['streams'] for p in stream['points']),
        'actual_brent_quote_identity':charts['BRENT']['streams'][0]['provider_identity']=='112.B00Y' and charts['BRENT']['streams'][0]['points'][-1]['value']==109.95,
        'actual_yield_chart_preserves_source_and_percent':len(charts['US10Y']['streams'])==1 and charts['US10Y']['streams'][0]['provider_identity']=='EMG00001310' and all(stream['unit']=='percent' for stream in charts['US10Y']['streams']),
        'actual_empty_dxy_not_global_failure':charts['DXY']['streams']==[] and channels['SPX']['quote'] is not None and forbidden.status_code==422,
    })
    result={'passed':all(checks.values()),'checks':checks,'history_counts':counts,'stored_observations':inserted,
        'input_hashes':hashes,'charts':charts,'overview':body,'first_tick':first,'restart_tick':second,
        'scope':'actual retained FRED/Cboe history, new server ingestion now; current state bootstrap only, not historical first-availability replay or live source latency',
        'verified_at':datetime.now(timezone.utc).isoformat()}
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:result[k] for k in ('passed','checks','history_counts','stored_observations')},indent=2))
    return 0 if result['passed'] else 1


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--phoenixa-url',required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();raise SystemExit(asyncio.run(run(a.root.resolve(),a.phoenixa_url,a.output)))
