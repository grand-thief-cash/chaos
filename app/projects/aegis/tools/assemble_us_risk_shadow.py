#!/usr/bin/env python3
"""R28: compose captured release/price facts without business writes or pushes."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aegis.application.us_risk_overview import compose_overview
from public_risk_market_poc import parse_tencent

CURVE_FIELDS={'US2Y':'EMG00001306','US10Y':'EMG00001310','US30Y':'EMG00001312'}


def curve_rows(payload, received_at):
    rows=[]
    for row in payload['result']['data']:
        for code, field in CURVE_FIELDS.items():
            if row.get(field) is None:continue
            rows.append({'metric':code,'observation_date':row['SOLAR_DATE'][:10],
                'value':float(row[field]),'received_at':received_at,'source':'eastmoney',
                'provider_identity':field,'unit':'percent','frequency':'daily',
                'source_updated_at':None})
    return rows


def run(root, registration, output):
    output.mkdir(parents=True, exist_ok=False)
    as_of=datetime.now(timezone.utc).isoformat();expected='2026-10-16'
    spec=json.loads(registration.read_text())
    spec['registration_sha256']=hashlib.sha256(registration.read_bytes()).hexdigest()
    captures=[]
    def read(relative):
        path=root/relative;captures.append(path);return json.loads(path.read_text())
    daily=root/'logs/macro-mechanisms-research-20261018'
    source=root/'logs/macro-snapshot-fallbacks-20261018'
    meta=read('logs/macro-snapshot-fallbacks-20261018/manifest.json')
    curve=read('logs/macro-snapshot-fallbacks-20261018/treasury_curve.raw')
    macro=curve_rows(curve, meta['treasury_curve']['received_at'])
    brent=read('logs/macro-snapshot-fallbacks-20261018/brent.raw')
    oil=next(x for x in brent['list'] if x['dm']=='B00Y')
    if oil['sc']!=112 or '布伦特' not in oil['name']:raise ValueError('Wrong Brent identity')
    at=datetime.fromtimestamp(oil['utime'], timezone.utc)
    macro.append({'metric':'BRENT','observation_date':at.date().isoformat(),
        'source_at':at.isoformat(),'value':float(oil['p']),
        'previous_settlement':float(oil['zjsj']),'source':'eastmoney',
        'received_at':meta['brent']['received_at'],'provider_identity':'112.B00Y',
        'unit':'usd_per_barrel','frequency':'quote','name':oil['name']})
    # The failed current-DXY requests are not replaced by synthetic broad USD.
    stored_meta=read('logs/macro-stored-dxy-refresh-20261018/manifest.json')
    stored=read('logs/macro-stored-dxy-refresh-20261018/bars.raw')['data']
    stored=stored.get('bars',[]) if isinstance(stored,dict) else stored
    macro += [{'metric':'DXY','observation_date':row['trade_date'][:10],
        'value':float(row['close']),'source':'phoenixa_stored_global_index',
        'received_at':stored_meta['received_at'],'provider_identity':'security_id:13863',
        'unit':'index_points','frequency':'daily'} for row in stored]
    journal=read('logs/macro-market-r25-verified-20261018/journal.json')
    qcache=root/'logs/macro-public-risk-r19-fresh-20261018'
    qmeta=read('logs/macro-public-risk-r19-fresh-20261018/manifest.json')
    qpath=qcache/'qq_quotes.raw';captures.append(qpath)
    quotes=parse_tencent(qpath.read_bytes().decode('gb18030'),qmeta['qq_quotes']['received_at'])
    states=[]
    for asset,series in [('SPX','SP500'),('NDX','NASDAQ100'),('SOX','NASDAQSOX')]:
        path=root/'logs/macro-market-r26-verified-20261018'/(asset+'_states.csv');captures.append(path)
        row=json.loads(pd.read_csv(path).tail(1).to_json(orient='records'))[0]
        history_meta=read('logs/macro-mechanisms-research-20261018/'+series+'.json')
        states.append({k:row[k] for k in ['asset','level','phase','quiet_sessions','close','anchor','low','raw','rule_version']})
        states[-1].update(session=row['date'],received_at=as_of,computed_at=as_of,
                          source_received_at=history_meta.get('retrieved_at'),
                          historical_replay=True)
    errors={'eastmoney_batch_quote':read('logs/macro-extended-quotes-poc-20261018/manifest.json')['rates_dxy'].get('error'),
            'dxy_history':read('logs/macro-dxy-sdk-params-poc-20261018/manifest.json').get('error'),
            'te_dxy':meta['te_dxy'].get('error'),
            'wallstreetcn':read('logs/macro-wallstreetcn-page-poc-20261018/manifest.json').get('error'),
            'tencent_dxy_search':'No mapped symbol; successful equity quotes are retained'}
    view=compose_overview(as_of=as_of,expected_session=expected,release_journal=journal,
        quotes=quotes,daily_states=states,macro_observations=macro,source_errors=errors)
    factors={x['code']:x for x in view['macro_factors']}
    channels={x['asset']:x for x in view['market_channels']}
    checks={'six_macro_rows_present':len(view['macro_factors'])==6,
        'all_four_current_cpi_actuals':len(factors['CPI']['releases'])==4 and all(x['actual'] is not None for x in factors['CPI']['releases']),
        'no_backfilled_past_consensus':all(x['pre_release_consensus'] is None for x in factors['CPI']['releases']),
        'four_upcoming_actuals_absent':len(view['upcoming_releases'])==4 and all(x['actual'] is None for x in view['upcoming_releases']),
        'all_current_quotes_preserved':len([x for x in channels.values() if x['quote']])==3,
        'stock_pressure_independent':view['current_price_pressure_channels']==['SPX','NDX'],
        'ndx_state_date_not_fabricated':channels['NDX']['daily_state']['session']=='2026-10-15' and channels['NDX']['quote']['source_session']=='2026-10-16',
        'etf_not_promoted_to_sox_bar':channels['SOX']['quote']['symbol']=='SOXX' and not channels['SOX']['quote_is_same_cash_index'],
        'rate_delta_bp':factors['US2Y']['change']['unit']=='bp' and factors['US2Y']['change']['value']==-3.,
        'brent_settlement_not_eia_spot':factors['BRENT']['change']['baseline_kind']=='previous_settlement',
        'stale_dxy_not_current':factors['DXY']['status']=='OLDER_OBSERVATION' and not view['current_macro_coverage']['DXY'],
        'no_failed_forecast_promoted':view['forecast_probabilities'] is None}
    spec['input_hashes']={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in captures}
    result={'specification':spec,'checks':checks,'integration_component_criteria_met':all(checks.values()),
        'all_six_macro_current':view['all_six_macro_current'],
        'current_macro_coverage':view['current_macro_coverage'],
        'scope':'Captured-source read-only composition. Publishing/live latency, production worker/persistence and currentDXY remain unresolved; no push or business write.'}
    (output/'overview.json').write_text(json.dumps(view,ensure_ascii=False,indent=2,allow_nan=False))
    (output/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=Path('.'))
    for name in ['registration','output']:p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args();run(a.root,a.registration,a.output)


if __name__=='__main__':main()
