"""Exercise the actual Aegis route against a private Go HTTP/Postgres server."""
import argparse
import asyncio
from datetime import datetime,timezone
import json
from pathlib import Path
import sys


async def run(root,url,output):
    if not url.startswith('http://127.0.0.1:'):
        raise ValueError('verification only connects to private loopback Go server')
    output.resolve().relative_to((root/'logs').resolve())
    sys.path.insert(0,str(root/'app/projects/aegis'))
    import httpx
    from aegis.api import create_app
    from aegis.config import AppConfig,DomesticMarketConfig,IndexConfig
    cfg=AppConfig(macro_phoenixa_url=url,domestic_market=DomesticMarketConfig(indices=[IndexConfig(exchange='SH',symbol='000300',name='CSI300')]))
    app=create_app(cfg)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://aegis') as client:
        response=await client.get('/api/v1/risk/us/overview')
    body=response.json();macro={r['code']:r for r in body.get('macro_factors',[])}
    markets={r['asset']:r for r in body.get('market_channels',[])}
    actuals={r['metric']:r['actual'] for r in macro.get('CPI',{}).get('releases',[])}
    checks={
        'actual_aegis_route_200':response.status_code==200,
        'runtime_get_mode':body.get('mode')=='RUNTIME_OBSERVATIONS' and body.get('input_access_mode')=='READ_ONLY_GET',
        'six_macro_rows':len(macro)==6,
        'current_cpi_facts':actuals=={'CPI_HEADLINE_MOM_SA':.6,'CPI_CORE_MOM_SA':.3,'CPI_HEADLINE_YOY_NSA':3.7,'CPI_CORE_YOY_NSA':2.6},
        'signed_tenor_contracts':all(macro[k]['latest']['value']==v for k,v in [('US2Y',4.74),('US10Y',5.09),('US30Y',5.43)]),
        'daily_yield_bp_changes':all(macro[k]['change']['unit']=='bp' and macro[k]['change']['value']==v for k,v in [('US2Y',-3),('US10Y',-1),('US30Y',0)]),
        'future_not_fabricated':all(r['actual'] is None for r in body.get('upcoming_releases',[])+body.get('pending_releases',[])),
        'late_cpi_consensus_not_prior':all(r['pre_release_consensus'] is None for r in macro.get('CPI',{}).get('releases',[])),
        'brent_future_baseline':macro['BRENT']['latest']['provider_identity']=='112.B00Y' and macro['BRENT']['change']['baseline_kind']=='previous_settlement',
        'dxy_gap_explicit':macro['DXY']['status']=='MISSING' and not body['all_six_macro_current'],
        'stock_prices_and_floor_crossings_kept':markets['SPX']['quote']['value']==7659.44 and markets['SPX']['quote_daily_pressure'] and markets['NDX']['quote_daily_pressure'],
        'etf_never_becomes_cash_index':markets['SOX']['quote']['symbol']=='SOXX' and markets['SOX']['quote']['unit']=='usd_per_share' and markets['SOX']['quote_daily_pressure'] is None,
        'no_forecast_probability':body.get('forecast_probabilities') is None,
        'daily_state_not_invented':body['lifecycle_status']=='NOT_INITIALIZED' and all(r['daily_state'] is None for r in markets.values()),
    }
    if body.get('calendar',{}).get('quote_session')=='2026-10-16':
        checks['current_independent_pressure_scope']=body.get('market_pressure_scope')=='BROAD_INDEX_PRESSURE'
    result={'checks':checks,'passed':all(checks.values()),'overview':body,
            'scope':'retained source replay -> actual Go HTTP/private PostgreSQL -> Aegis ASGI route; no live publisher latency/notification/deployment claim',
            'verified_at':datetime.now(timezone.utc).isoformat()}
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'checks':checks,'passed':result['passed']},ensure_ascii=False,indent=2))
    return 0 if result['passed'] else 1


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--phoenixa-url',required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();raise SystemExit(asyncio.run(run(args.root.resolve(),args.phoenixa_url,args.output)))
