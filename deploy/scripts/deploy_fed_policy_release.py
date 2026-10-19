"""Accept official FOMC facts on142, then promote that exact artifact to72/35.

Reuse the reviewed pause/drain, rollback, topology and frontend verification
pipeline; replace only release identities, migration and the added collector.
"""
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import argparse
import hashlib
import json
from pathlib import Path
import re
import textwrap
import time

import yaml
import build_macro_change_release as builder
import deploy_macro_change_release as dev
import deploy_macro_change_production as prod
import configure_us_risk_tasks as scheduler
from build_fed_policy_release import VERSIONS, BASE_IMAGES

MIGRATION = '0027_fed_policy_facts.sql'
JOB = 'us_risk_fed_policy'
PLAN = (JOB, 'FOMC_RELEASE_REFRESH', 'latest', '0 * * * * *')
RUNTIME_FILES = {
    'phoenixa': ['phoenixa', 'migrations/postgresql/security/' + MIGRATION],
    'artemis': ['artemis/services/fed_policy_sources.py', 'artemis/engines/task_engine/__init__.py',
                'artemis/engines/task_engine/download/fed_policy.py', 'artemis/engines/task_engine/download/cpi_release.py'],
    'aegis': ['aegis/__init__.py', 'aegis/api/us_risk_routes.py', 'aegis/domain/policy_release.py',
              'aegis/domain/event_candidates.py', 'aegis/application/us_risk_overview.py'],
}
original_acceptance = dev.acceptance


def migrate(cfg, source):
    path = Path(source) / 'app/projects/phoenixA/migrations/postgresql/security' / MIGRATION
    body = path.read_text()
    digest = hashlib.sha256(body.encode()).hexdigest()
    connection = dev.connect(cfg)
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout='5s'")
                cursor.execute('SELECT pg_advisory_xact_lock(70861027)')
                cursor.execute('SELECT filename,checksum FROM ods._migrations')
                applied = dict(cursor.fetchall())
                if '0026_cfi_dollar_source.sql' not in applied:
                    raise ValueError('Required predecessor absent')
                if MIGRATION in applied:
                    if applied[MIGRATION] != digest:
                        raise ValueError('Applied FOMC migration checksum differs')
                    changed = False
                else:
                    cursor.execute(body)
                    cursor.execute('INSERT INTO ods._migrations(filename,checksum) VALUES(%s,%s)', (MIGRATION, digest))
                    changed = True
                cursor.execute("SELECT source_id,source_code FROM govern.data_source_registry WHERE source_id=22 OR source_code='federalreserve'")
                if cursor.fetchall() != [(22, 'federalreserve')]:
                    raise ValueError('Official source identity differs')
        return {'changed': changed, 'filename': MIGRATION, 'checksum': digest}
    finally:
        connection.close()


def policy_task_config(text):
    original = yaml.safe_load(text)
    desired = {'variants': [{'match': {}, 'config': {'scope': 'latest'}}]}
    code = 'FOMC_RELEASE_REFRESH'
    if code in original['tasks']:
        if original['tasks'][code] != desired:
            raise ValueError('Existing FOMC task configuration differs')
        return text, False
    headers = list(re.finditer(r'^tasks:[ \t]*(?:#.*)?$', text, re.MULTILINE))
    if len(headers) != 1:
        raise ValueError('Expected one task root')
    fragment = textwrap.indent(yaml.safe_dump({code: desired}, sort_keys=False), '  ').rstrip('\n')
    end = headers[0].end()
    updated = text[:end] + '\n' + fragment + text[end:]
    expected = deepcopy(original)
    expected['tasks'][code] = desired
    if yaml.safe_load(updated) != expected:
        raise ValueError('Unrelated task configuration changed')
    return updated, True


def configure_policy(host):
    previous = scheduler.PLANS
    try:
        scheduler.PLANS = [PLAN]
        jobs = scheduler.configure(host, enable=False, verify=True)
        if jobs[JOB]['status'] != 'SUCCESS':
            raise ValueError('Policy collector must actually complete')
        return jobs
    finally:
        scheduler.PLANS = previous


def statuses(before, after):
    current = {row['id']: row for row in after}
    old = [row for row in before if row['name'] != JOB]
    planned = [row for row in after if row['name'] == JOB]
    return {'original_task_statuses_restored': all(current.get(row['id'], {}).get('status') == row['status'] for row in old),
            'original_task_count_checked': len(old),
            # Retained pipeline result key, explicitly scoped by policy_job below.
            'employment_jobs_enabled': len(planned) == 1 and planned[0]['status'] == 'ENABLED',
            'policy_job_enabled': len(planned) == 1 and planned[0]['status'] == 'ENABLED'}


def automatic(host, job, start=None):
    deadline = time.monotonic() + 85
    while time.monotonic() < deadline:
        rows = dev.call(host, 8082, 'GET', f"/api/v1/tasks/{job['task_id']}/runs", params={'limit': 10})['items']
        for row in rows:
            at = datetime.fromisoformat(row['scheduled_time'].replace('Z', '+00:00'))
            if row['id'] > job['run_id'] and at.second == 0 and row['status'] == 'SUCCESS' and (start is None or at >= start):
                return {key: row[key] for key in ('id', 'task_id', 'scheduled_time', 'status', 'end_time')}
        time.sleep(1)
    raise RuntimeError('No autonomous minute FOMC completion observed')


def acceptance(host, before, counts, cfg, began):
    result = original_acceptance(host, before, counts, cfg, began)
    overview = dev.call(host, 8087, 'GET', '/api/v1/risk/us/overview', params={'macro_events': 'true', 'policy_events': 'true'})
    releases = dev.call(host, 8085, 'GET', '/api/v2/macro-risk/releases',
                        params={'start_date': (began - timedelta(days=550)).date().isoformat(), 'limit': 5000})['data']
    policy = overview.get('policy') or {}
    latest = policy.get('latest') or {}
    indexed = {row['observation_id']: row for row in releases}
    pair = [indexed.get(latest.get(key)) for key in ('lower_observation_id', 'upper_observation_id')]
    valid_pair = all(pair)
    fact = pair[0]['raw_payload']['source_row'] if valid_pair else {}
    legacy = dev.call(host, 8087, 'GET', '/api/v1/risk/us/notices', params={'macro_events': 'true'})
    checks = {
        'official_policy_complete_range': policy.get('status') == 'AVAILABLE' and valid_pair,
        'official_bounds_adjustment_and_link_match_persisted_evidence': valid_pair and all(latest.get(key) == fact.get(key) for key in ('target_lower_percent', 'target_upper_percent', 'announced_change_bp', 'action')) and latest.get('statement_url') == fact.get('provider_url'),
        'paired_official_publication_and_capture_clocks': valid_pair and all(row['source'] == 'federalreserve' and row['unit'] == 'percent' and row['consensus'] is None and row['reference_period'] is None and datetime.fromisoformat(row['scheduled_at']) == datetime.fromisoformat(fact['announced_at']) and datetime.fromisoformat(row['source_actual_updated_at']) == datetime.fromisoformat(fact['announced_at']) for row in pair) and pair[0]['first_seen_at'] == pair[1]['first_seen_at'],
        'archive_not_broadcast_as_current_policy': datetime.fromisoformat(latest['announced_at']) >= began-timedelta(days=1) or not any(row['kind'].startswith('POLICY_') for row in overview['notices']),
        'legacy_tabs_do_not_receive_policy_notices': not any(row['kind'].startswith('POLICY_') for row in legacy['notices']),
        'no_invented_downside_probability': overview['forecast_probabilities'] is None,
    }
    if not all(checks.values()):
        raise ValueError('FOMC acceptance failed: ' + str(checks))
    result['checks'].update(checks)
    result['overview'] = overview
    return result


def code_bytes(remote, manifest):
    payload = Path(manifest['directory']) / 'payload'
    checks = {}
    for name, paths in RUNTIME_FILES.items():
        state = remote.inspect(name)
        checks[name + '_image_revision'] = (state['State']['Running'] and state['Config']['Image'] == name + ':v' + VERSIONS[name]
            and state['Config']['Labels'].get('org.opencontainers.image.revision') == manifest['commit'])
        for path in paths:
            checks[name + ':' + path] = remote.run(['docker', 'exec', name, 'sha256sum', '/app/' + path]).split()[0] == hashlib.sha256((payload / path).read_bytes()).hexdigest()
    if not all(checks.values()):
        raise ValueError('Policy artifact bytes differ: ' + str(checks))
    return checks


def configure():
    builder.VERSIONS = dict(VERSIONS)
    builder.BASE_IMAGES = dict(BASE_IMAGES)
    builder.REUSED_COMPONENTS = {}
    for module in (dev, prod):
        module.VERSIONS = dict(VERSIONS)
        module.BASE_IMAGES = dict(BASE_IMAGES)
        module.REUSED_COMPONENTS = {}
        module.JOB_NAMES = {JOB}
        module.migrate = migrate
        module.configure_employment = configure_policy
        module.task_status_checks = statuses
        module.acceptance = acceptance
    dev.wait_automatic_window = automatic
    prod.employment_task_config = policy_task_config
    prod.code_bytes = code_bytes
    # The reused pipeline verifies target label, binary and previous runtime
    # files before resuming; final acceptance adds every FOMC runtime file.
    prod.measure = lambda host, identity, start: automatic(host, {'task_id': identity, 'run_id': 0}, start)
    prod.disable_new_jobs = dev.disable_new_jobs


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--environment', choices=['dev', 'prod'], required=True)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--preflight')
    parser.add_argument('--dev-acceptance')
    args = parser.parse_args()
    configure()
    out = Path(args.output).resolve()
    out.relative_to((dev.ROOT / 'logs').resolve())
    if out == dev.ROOT / 'logs':
        raise ValueError('Output must be a private child directory')
    out.mkdir(mode=0o700, exist_ok=False)
    manifest = dev.load_manifest(args.manifest)
    if args.environment == 'dev':
        if not args.preflight:
            parser.error('Dev process preflight required')
        dev.development(manifest, out, args.preflight)
    else:
        if not args.dev_acceptance:
            parser.error('Successful142 acceptance required')
        prod.deploy(manifest, out, args.dev_acceptance)
