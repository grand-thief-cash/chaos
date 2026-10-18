"""Replay actual employment captures through Artemis sink, Go SQL and Aegis."""
import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from urllib.parse import urlparse


async def run(root, url, fixture_path, output):
    parsed = urlparse(url)
    if parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or not parsed.port:
        raise ValueError('private loopback server required')
    for path in (output, fixture_path):
        path.resolve().relative_to((root / 'logs').resolve())
    sys.path.insert(0, str(root / 'app/projects/aegis'))
    sys.path.insert(0, str(root / 'app/projects/artemis'))
    import httpx
    from artemis.consts import DeptServices
    from artemis.engines.task_engine.download.employment_release import EmploymentReleaseRefresh
    from aegis.api import create_app
    from aegis.config import AppConfig, DomesticMarketConfig, IndexConfig
    from aegis.domain.event_candidates import candidates
    from aegis.domain.macro_release import utc_time

    fixture = json.loads(fixture_path.read_text())
    if not fixture['passed']:
        raise ValueError('employment source POC must pass before persistence replay')
    incoming = fixture['captures']
    app = create_app(AppConfig(macro_phoenixa_url=url, domestic_market=DomesticMarketConfig(
        indices=[IndexConfig(exchange='SH', symbol='000300', name='CSI300')])))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://aegis') as client:
        before_response = await client.get('/api/v1/risk/us/overview')
    before_response.raise_for_status()
    before = before_response.json()
    before_ingestion = datetime.now(timezone.utc).isoformat()

    class ReleaseClient:
        def post(self, path, body):
            return httpx.post(url + path, json=body, timeout=20)

    ctx = SimpleNamespace(stats={}, dept_http={DeptServices.PHOENIXA: ReleaseClient()})
    collector = EmploymentReleaseRefresh()
    collector.sink(ctx, incoming)
    inserted = ctx.stats['inserted_count']
    collector.sink(ctx, incoming)
    duplicate_inserted = ctx.stats['inserted_count']
    response = httpx.get(url + '/api/v2/macro-risk/releases', params={'start_date': '2026-09-01', 'limit': 1000})
    response.raise_for_status()
    rows = response.json()['data']
    jobs = [r for r in rows if r['metric'] in {'NFP_PAYROLL_CHANGE_SA', 'UNEMPLOYMENT_RATE_SA'}]
    historic_response = httpx.get(url + '/api/v2/macro-risk/releases', params={
        'start_date': '2026-09-01', 'limit': 1000, 'as_of': before_ingestion})
    historic_response.raise_for_status()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://aegis') as client:
        after_response = await client.get('/api/v1/risk/us/overview')
    after_response.raise_for_status()
    after = after_response.json()
    view = after['employment']
    spec = fixture['specification']

    def cpi_signature(body):
        return sorted((r['metric'], r['scheduled_at'], r['actual'])
                      for r in body['macro_factors'][0]['releases'])

    def fact_signature(row):
        return (row['metric'], row['source'], utc_time(row['scheduled_at']),
                utc_time(row['first_seen_at']), row['unit'], row['actual'], row['consensus'], row['previous'])

    candidate_rows = candidates([], rows, datetime.now(timezone.utc))
    checks = {
        'actual_collector_sink_inserted_four': inserted == len(incoming) == 4,
        'repeat_sink_is_idempotent': duplicate_inserted == 0 and len(jobs) == 4,
        'source_clocks_units_values_roundtrip': sorted(map(fact_signature, jobs)) == sorted(map(fact_signature, incoming)),
        'source_raw_evidence_retained': all(r['raw_payload'] == next(i['raw_payload'] for i in incoming
            if fact_signature(i) == fact_signature(r)) for r in jobs),
        'before_ingestion_jobs_invisible': not any(r['metric'] in {'NFP_PAYROLL_CHANGE_SA', 'UNEMPLOYMENT_RATE_SA'}
                                                 for r in historic_response.json()['data']),
        'aegis_current_employment_available': view['status'] == 'AVAILABLE' and len(view['releases']) == 2,
        'official_actual_values_after_sql_api': {r['metric']: r['actual'] for r in view['releases']} == spec['official_actuals'],
        'late_forecasts_not_surprises': all(r['pre_release_consensus'] is None and r['surprise_value'] is None
                                          for r in view['releases']),
        'upcoming_two_keep_winter_clock': len(view['upcoming']) == 2 and all(
            r['scheduled_at'] == '2026-11-06T13:30:00+00:00' and r['actual'] is None for r in view['upcoming']),
        'cpi_facts_not_hidden_by_jobs': len(cpi_signature(after)) == 4 and cpi_signature(before) == cpi_signature(after),
        'six_original_macro_fields_retained': len(after['macro_factors']) == 6,
        'history_import_no_current_employment_alert': not any(r['kind'].startswith('ECON_') for r in candidate_rows),
    }
    result = {'passed': all(checks.values()), 'checks': checks,
              'mode': 'actual retained employment captures; private Artemis sink/Go SQL/HTTP/Aegis; no business DB writes',
              'fixture_sha256': hashlib.sha256(fixture_path.read_bytes()).hexdigest(),
              'employment': view, 'stored_observation_ids': [r['observation_id'] for r in jobs]}
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'passed': result['passed'], 'checks': checks}, ensure_ascii=False, indent=2))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--phoenixa-url', required=True)
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args.root.resolve(), args.phoenixa_url, args.fixture.resolve(), args.output.resolve())))
