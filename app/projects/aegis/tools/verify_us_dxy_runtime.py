"""Replay an observed DXY quote through the actual sink/SQL/API/chart path."""
import argparse
import asyncio
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from urllib.parse import urlsplit


async def run(root,url,fixture_path,output):
    address=urlsplit(url)
    if address.scheme!='http' or address.hostname!='127.0.0.1' or not address.port:
        raise ValueError('dedicated loopback test server required')
    for path in (fixture_path,output):path.resolve().relative_to((root/'logs').resolve())
    sys.path[:0]=[str(root/'app/projects/aegis'),str(root/'app/projects/artemis')]
    import httpx
    from artemis.consts import DeptServices
    from artemis.engines.task_engine.download.us_risk import USRiskRefresh
    from aegis.api import create_app
    from aegis.config import AppConfig,DomesticMarketConfig,IndexConfig
    from aegis.domain.macro_release import utc_time
    from aegis.application.us_event_worker import USFactEventWorker
    fixture=json.loads(fixture_path.read_text())
    assert fixture['passed']
    incoming=fixture['observations'];assert len(incoming)==1 and incoming[0]['metric']=='DXY'
    app=create_app(AppConfig(macro_phoenixa_url=url,domestic_market=DomesticMarketConfig(
        indices=[IndexConfig(exchange='SH',symbol='000300',name='CSI300')])))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://aegis') as client:
        before=(await client.get('/api/v1/risk/us/overview')).json()
    class PhoenixClient:
        def post(self,path,body):return httpx.post(url+path,json=body,timeout=20)
    ctx=SimpleNamespace(stats={},dept_http={DeptServices.PHOENIXA:PhoenixClient()})
    task=USRiskRefresh();task.sink(ctx,incoming);inserted=ctx.stats['inserted_count']
    task.sink(ctx,incoming);repeated=ctx.stats['inserted_count']
    response=httpx.get(url+'/api/v2/us-risk/observations',params={'metric':'DXY','limit':1000},timeout=20)
    response.raise_for_status();saved=response.json()['data']
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://aegis') as client:
        overview=await client.get('/api/v1/risk/us/overview',params={'macro_events':'true'})
        quote=await client.get('/api/v1/risk/us/series',params={'metric':'DXY','frequency':'quote','days':7})
        daily=await client.get('/api/v1/risk/us/series',params={'metric':'DXY','frequency':'daily','days':7})
    body=overview.json();factors={r['code']:r for r in body['macro_factors']};factor=factors['DXY']
    worker=USFactEventWorker(url)
    first_tick=await worker.tick()
    restart_tick=await USFactEventWorker(url).tick()
    notices=httpx.get(url+'/api/v2/us-risk/events',timeout=20);notices.raise_for_status()
    expected=incoming[0];latest=factor['latest']
    change=(expected['value']/expected['baseline_value']-1)*100
    signature=lambda rows:sorted((r['metric'],r['scheduled_at'],r['actual']) for r in rows)
    old={r['code']:r for r in before['macro_factors']}
    fields=('metric','source','provider_identity','frequency','observation_date','unit','value','baseline_value','baseline_kind','raw_payload')
    checks={
        'actual_sink_inserted_one_and_repeat_zero':inserted==1 and repeated==0 and len(saved)==1,
        'source_identity_units_baseline_and_raw_evidence_roundtrip':all(saved[0][k]==expected[k] for k in fields),
        'source_clock_is_publisher_not_receipt':utc_time(latest['source_at'])==utc_time(expected['source_at']) and utc_time(latest['first_seen_at'])==utc_time(expected['first_seen_at']) and utc_time(latest['first_seen_at'])!=utc_time(latest['source_at']),
        'overview_uses_observed_dollar_index':latest['source']==expected['source'] and latest['provider_identity']==expected['provider_identity'] and latest['value']==expected['value'],
        'native_price_change_is_percent':factor['change']['unit']=='percent' and abs(factor['change']['value']-change)<1e-9,
        'macro_magnitude_uses_dollar_bands':factor['movement']['watch_band']==1. and factor['movement']['large_band']==1.5,
        'overview_and_charts_200':all(r.status_code==200 for r in (overview,quote,daily)),
        'actual_quote_chart_point':any(s['provider_identity']==expected['provider_identity'] and s['source']==expected['source'] and any(p['value']==expected['value'] for p in s['points']) for s in quote.json()['streams']),
        'no_manufactured_daily_bars':daily.json()['streams']==[],
        'original_cpi_kept':signature(factors['CPI']['releases'])==signature(old['CPI']['releases']),
        'other_macro_facts_kept':all(factors[k]['latest']['value']==old[k]['latest']['value'] for k in ('US2Y','US10Y','US30Y','BRENT')),
        'no_fabricated_probability':body['forecast_probabilities'] is None,
        'initial_dollar_capture_and_restart_do_not_broadcast_archives':not first_tick['errors'] and not restart_tick['errors'] and not any(r['metric']=='DXY' for r in notices.json()['data']),
    }
    result={'passed':all(checks.values()),'checks':checks,'mode':'actual production HTTP capture; private Artemis sink/Go SQL/Aegis routes; no business DB writes',
            'fixture_sha256':hashlib.sha256(fixture_path.read_bytes()).hexdigest(),'dxy':factor,
            'quote_series':quote.json(),'daily_series':daily.json()}
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'passed':result['passed'],'checks':checks},indent=2))
    return 0 if result['passed'] else 1


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--phoenixa-url',required=True)
    p.add_argument('--fixture',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();raise SystemExit(asyncio.run(run(a.root.resolve(),a.phoenixa_url,a.fixture.resolve(),a.output.resolve())))
