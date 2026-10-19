"""Verify actual CPI context and a combined jobs publication in private SQL/API."""
import argparse
import asyncio
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from urllib.parse import urlparse


async def run(root,url,fixture_path,output):
    parsed=urlparse(url)
    if parsed.scheme!='http' or parsed.hostname!='127.0.0.1' or not parsed.port:
        raise ValueError('private loopback test server required')
    for path in (fixture_path,output):path.resolve().relative_to((root/'logs').resolve())
    sys.path.insert(0,str(root/'app/projects/aegis'));sys.path.insert(0,str(root/'app/projects/artemis'))
    import httpx
    from artemis.consts import DeptServices
    from artemis.engines.task_engine.download.cpi_release import CPIReleaseRefresh
    from artemis.engines.task_engine.download.employment_release import EmploymentReleaseRefresh
    from aegis.application.us_risk_service import USRiskService
    from aegis.domain.event_candidates import candidates

    fixture=json.loads(fixture_path.read_text())
    if not fixture['passed']:raise ValueError('source capture validation failed')
    class Client:
        def post(self,path,body):return httpx.post(url+path,json=body,timeout=20)
    ctx=SimpleNamespace(stats={},dept_http={DeptServices.PHOENIXA:Client()})
    before=datetime.now(timezone.utc).isoformat()
    inserted=[];retries=[]
    for collector,rows in ((CPIReleaseRefresh(),fixture['cpi']),(EmploymentReleaseRefresh(),fixture['combined_jobs'])):
        collector.sink(ctx,rows);inserted.append(ctx.stats['inserted_count'])
        collector.sink(ctx,rows);retries.append(ctx.stats['inserted_count'])
    params={'start_date':'2025-12-01','limit':5000}
    response=httpx.get(url+'/api/v2/macro-risk/releases',params=params);response.raise_for_status()
    stored=response.json()['data']
    historic=httpx.get(url+'/api/v2/macro-risk/releases',params={**params,'as_of':before});historic.raise_for_status()
    overview=await USRiskService(url).overview()
    cpi=overview['macro_factors'][0]
    pace={r['metric']:r for r in cpi['inflation_pace']}
    pair=[r for r in overview['employment']['history'] if r['scheduled_at'].startswith('2025-12-16')]
    expected={r['reference_period']:r['actual'] for r in fixture['combined_jobs']}
    checks={
        'both_sinks_accept_actual_captures':inserted[0]>0 and inserted[1]==2,
        'both_retries_idempotent':retries==[0,0],
        'combined_months_stored_and_independent':{r['reference_period']:r['actual'] for r in pair}==expected and all(r['actual_revision_count']==0 for r in pair),
        'six_month_inputs_each_preserved':len(pace)==2 and all(len(r['months'])==6 and not r['missing_periods'] for r in pace.values()),
        'recent_pace_independent_decimal_reference':all(round(pace[m]['recent']['annualized_pct'],2)==v for m,v in fixture['recent_pace_expected_rounded'].items()),
        'previous_pace_independent_decimal_reference':all(round(pace[m]['previous']['annualized_pct'],2)==v for m,v in fixture['previous_pace_expected_rounded'].items()),
        'late_captured_months_not_prior_market_knowledge':not any(r['observation_id'] in {m['observation_id'] for p in pace.values() for m in p['months']} for r in historic.json()['data']),
        'monthly_raw_evidence_roundtrip':all(any(r['metric']==i['metric'] and r['reference_period']==i['reference_period'] and r['raw_payload']==i['raw_payload'] for r in stored) for i in fixture['cpi']),
        'history_backfill_does_not_broadcast_old_jobs':not any(r['kind']=='ECON_ACTUAL' for r in candidates([],stored,datetime.now(timezone.utc))),
        'latest_jobs_card_not_replaced_by_old_combined_report':all(r['reference_period']=='2026-09' for r in overview['employment']['releases']),
        'current_cpi_values_stay_visible':cpi['status']=='AVAILABLE' and len(cpi['releases'])==4,
    }
    result={'passed':all(checks.values()),'checks':checks,'fixture_sha256':hashlib.sha256(fixture_path.read_bytes()).hexdigest(),
            'scope':'actual retained/fresh source captures through collector sinks, private Go SQL/HTTP and Aegis service; no business database',
            'pace':list(pace.values()),'combined_jobs':pair}
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'passed':result['passed'],'checks':checks},indent=2))
    return 0 if result['passed'] else 1


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--phoenixa-url',required=True)
    parser.add_argument('--fixture',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    raise SystemExit(asyncio.run(run(args.root.resolve(),args.phoenixa_url,args.fixture.resolve(),args.output.resolve())))
