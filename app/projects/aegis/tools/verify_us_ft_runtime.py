"""Replay actual retained FT captures through private Go SQL/HTTP and Aegis."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

async def run(root,url,output):
    if not url.startswith('http://127.0.0.1:'):raise ValueError('private loopback server required')
    output.resolve().relative_to((root/'logs').resolve())
    sys.path.insert(0,str(root/'app/projects/aegis'))
    import httpx
    from aegis.api import create_app
    from aegis.domain.macro_release import utc_time
    from aegis.config import AppConfig,DomesticMarketConfig,IndexConfig
    app=create_app(AppConfig(macro_phoenixa_url=url,domestic_market=DomesticMarketConfig(indices=[IndexConfig(exchange='SH',symbol='000300',name='CSI300')])))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://aegis') as client:
        overview=await client.get('/api/v1/risk/us/overview')
        quotes=await client.get('/api/v1/risk/us/series',params={'metric':'US10Y','frequency':'quote','days':7})
        daily=await client.get('/api/v1/risk/us/series',params={'metric':'US10Y','frequency':'daily','days':7})
    body=overview.json();macros={r['code']:r for r in body.get('macro_factors',[])}
    checks={'overview_and_both_series_200':all(r.status_code==200 for r in (overview,quotes,daily))}
    for metric,value,bp in [('US2Y',4.71,-2.1),('US10Y',5.08,-1.7)]:
        item=macros[metric];row=item['latest']
        checks[metric+'_actual_quote_and_published_change']=(row['source']=='ft' and row['frequency']=='quote' and row['value']==value and item['change']=={'value':bp,'unit':'bp','baseline_kind':'published_day_change','baseline':None})
        checks[metric+'_publisher_clock_and_delay']=(utc_time(row['source_at'])==utc_time('2026-10-16T21:05:00Z') and row['declared_delay_minutes']==20 and row['baseline_value'] is None)
    q=quotes.json()['streams'];d=daily.json()['streams']
    checks['quote_and_daily_streams_kept_separate']=len(q)==1 and q[0]['source']=='ft' and q[0]['provider_identity']=='US10YT' and q[0]['points'][0]['value']==5.08 and all(x['source']!='ft' and x['frequency']=='daily' for x in d) and len(d)>0
    checks['old_30y_and_brent_retained']=macros['US30Y']['latest']['value']==5.43 and macros['BRENT']['latest']['provider_identity']=='112.B00Y'
    checks['cpi_and_stock_facts_retained']=len(macros['CPI']['releases'])==4 and body['market_channels'][0]['quote']['value']==7659.44
    checks['no_unverified_dxy_or_forecast']=macros['DXY']['status']=='MISSING' and body['forecast_probabilities'] is None
    result={'passed':all(checks.values()),'checks':checks,'source_clocks':{k:macros[k]['latest']['source_at'] for k in ('US2Y','US10Y')},'mode':'actual retained public FT captures; isolated SQL/Go HTTP/Aegis; no business DB writes'}
    output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))
    return 0 if result['passed'] else 1

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--phoenixa-url',required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();raise SystemExit(asyncio.run(run(a.root.resolve(),a.phoenixa_url,a.output)))
