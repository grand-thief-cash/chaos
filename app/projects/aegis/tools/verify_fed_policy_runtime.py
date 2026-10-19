"""Actual official capture through Artemis sink, private SQL/HTTP and Aegis."""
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
        raise ValueError('Private loopback test server required')
    for path in (fixture_path, output):
        path.resolve().relative_to((root / 'logs').resolve())
    sys.path.insert(0, str(root / 'app/projects/aegis'))
    sys.path.insert(0, str(root / 'app/projects/artemis'))
    import httpx
    from artemis.consts import DeptServices
    from artemis.engines.task_engine.download.fed_policy import FOMCReleaseRefresh
    from aegis.api import create_app
    from aegis.config import AppConfig, DomesticMarketConfig, IndexConfig
    from aegis.application.us_risk_service import USRiskService
    from aegis.application.us_event_worker import USFactEventWorker
    from aegis.domain.event_candidates import candidates

    fixture = json.loads(fixture_path.read_text())
    if not fixture['passed'] or len(fixture['rows']) != 2:
        raise ValueError('Validated actual policy capture required')
    rows = fixture['rows']
    source_fact = rows[0]['raw_payload']['source_row']
    before = datetime.now(timezone.utc).isoformat()
    original = await USRiskService(url).overview()
    class Client:
        def post(self, path, body):
            return httpx.post(url + path, json=body, timeout=20)
    context = SimpleNamespace(stats={}, dept_http={DeptServices.PHOENIXA: Client()})
    task = FOMCReleaseRefresh()
    task.sink(context, rows)
    inserted = context.stats['inserted_count']
    task.sink(context, rows)
    repeated = context.stats['inserted_count']
    response = httpx.get(url + '/api/v2/macro-risk/releases', params={'start_date': '2026-01-01', 'limit': 5000})
    response.raise_for_status()
    stored = response.json()['data']
    actual = [row for row in stored if row['metric'].startswith('FED_POLICY_')]
    historical = httpx.get(url + '/api/v2/macro-risk/releases', params={'start_date': '2026-01-01', 'limit': 5000, 'as_of': before})
    historical.raise_for_status()
    app = create_app(AppConfig(macro_phoenixa_url=url, domestic_market=DomesticMarketConfig(
        indices=[IndexConfig(exchange='SH', symbol='000300', name='CSI300')])))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://fixture') as client:
        api = await client.get('/api/v1/risk/us/overview', params={'macro_events': 'true', 'policy_events': 'true'})
        api.raise_for_status()
        overview = api.json()
    restarted = []
    for _ in range(2):
        restarted.append(await USFactEventWorker(url).tick())
    notices = httpx.get(url + '/api/v2/us-risk/events', params={'limit': 100})
    notices.raise_for_status()
    policy = overview['policy']['latest']
    def facts(value):
        # The view is rendered at a new instant. Publication, capture and SQL
        # receipt clocks are facts; the rendering clock alone may advance.
        if isinstance(value, dict):
            return {key: facts(item) for key, item in value.items() if key != 'as_of'}
        if isinstance(value, list):
            return [facts(item) for item in value]
        return value
    checks = {
        'actual_pair_sink_inserted_two_and_repeat_zero': inserted == 2 and repeated == 0,
        'both_stored_with_official_source_and_percent_units': len(actual) == 2 and all(r['source'] == 'federalreserve' and r['unit'] == 'percent' for r in actual),
        'raw_evidence_and_capture_clocks_roundtrip': all(any(s['metric'] == row['metric'] and s['raw_payload'] == row['raw_payload'] and datetime.fromisoformat(s['first_seen_at']) == datetime.fromisoformat(row['first_seen_at']) for s in actual) for row in rows),
        'source_publication_clock_separate_from_receipt': all(datetime.fromisoformat(r['source_actual_updated_at']) == datetime.fromisoformat(source_fact['announced_at']) and datetime.fromisoformat(r['received_at']) > datetime.fromisoformat(r['source_actual_updated_at']) for r in actual),
        'before_ingestion_view_has_no_policy': not any(r['metric'].startswith('FED_POLICY_') for r in historical.json()['data']),
        'aegis_route_displays_one_complete_range': overview['policy']['status'] == 'AVAILABLE' and policy['target_lower_percent'] == source_fact['target_lower_percent'] and policy['target_upper_percent'] == source_fact['target_upper_percent'],
        'official_adjustment_and_source_link_retained': policy['announced_change_bp'] == source_fact['announced_change_bp'] and policy['statement_url'] == source_fact['provider_url'],
        'archive_import_has_no_policy_candidate': not any(c['kind'] == 'POLICY_ACTUAL' for c in candidates([], stored, datetime.now(timezone.utc))),
        'initial_and_restarted_workers_do_not_broadcast_archives': all(not r['errors'] for r in restarted) and not any(n['kind'].startswith('POLICY_') for n in notices.json()['data']),
        'existing_cpi_jobs_and_market_facts_retained': all(facts(overview[key]) == facts(original[key]) for key in ('macro_factors', 'employment', 'market_channels')),
    }
    result = {'passed': all(checks.values()), 'checks': checks, 'policy': overview['policy'],
              'fixture_sha256': hashlib.sha256(fixture_path.read_bytes()).hexdigest(),
              'scope': 'Actual captured official statement through Artemis sink, private Go SQL/HTTP and real Aegis route; lifecycle clocks tested separately with labelled synthetic fixtures'}
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'passed': result['passed'], 'checks': checks}, indent=2))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--phoenixa-url', required=True)
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args.root.resolve(), args.phoenixa_url, args.fixture.resolve(), args.output.resolve())))
