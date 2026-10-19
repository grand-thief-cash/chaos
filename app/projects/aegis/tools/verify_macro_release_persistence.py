"""Run the real PhoenixA/API/Aegis contract in a private workspace Postgres.

Requires an already extracted PostgreSQL14 runtime and psycopg/psycopg2.
Starts no TCP listener and never connects to the application's configured DB.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[4])
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--go', default=shutil.which('go') or '/usr/local/go/bin/go')
    parser.add_argument('--capture-fixture', type=Path)
    parser.add_argument('--us-risk-fixture', type=Path)
    parser.add_argument('--ft-fixture', type=Path)
    parser.add_argument('--employment-fixture', type=Path)
    parser.add_argument('--dxy-fixture', type=Path)
    parser.add_argument('--macro-context-fixture', type=Path)
    parser.add_argument('--policy-fixture', type=Path)
    args = parser.parse_args()
    if args.employment_fixture and not args.us_risk_fixture:
        parser.error('employment replay requires the private US risk test server')
    if args.dxy_fixture and not args.us_risk_fixture:
        parser.error('DXY replay requires the private US risk test server')
    if args.macro_context_fixture and not args.us_risk_fixture:
        parser.error('macro context replay requires the private US risk test server')
    if args.policy_fixture and not args.us_risk_fixture:
        parser.error('policy replay requires the private US risk test server')
    root = args.root.resolve()
    workspace_logs = (root / 'logs').resolve()
    out = (root / args.output).resolve()
    runtime = (root / args.runtime).resolve()
    for path in (out, runtime):
        path.relative_to(workspace_logs)
        if path == workspace_logs:
            parser.error('runtime and output must be child directories of workspace logs')
    binary = runtime / 'usr/lib/postgresql/14/bin'
    share = runtime / 'usr/share/postgresql/14'
    for name in ('initdb', 'pg_ctl'):
        if not (binary / name).is_file():
            parser.error('missing extracted PostgreSQL14 utility: ' + str(binary / name))
    # A private, previously unused directory prevents another run's cluster or
    # socket from being selected or modified accidentally.
    out.mkdir(mode=0o700, exist_ok=False)
    sock = out / 'sock'
    sock.mkdir(mode=0o700)
    data = out / 'pgdata'
    log = out / 'test.log'
    runtime_env = dict(os.environ)
    runtime_env['LD_LIBRARY_PATH'] = str(runtime / 'usr/lib/x86_64-linux-gnu') + (
        ':' + runtime_env['LD_LIBRARY_PATH'] if runtime_env.get('LD_LIBRARY_PATH') else '')
    state = {
        'started_at': datetime.now(timezone.utc).isoformat(),
        'scope': 'isolated workspace Unix-socket PostgreSQL14; no business database',
        'fixture_type': 'synthetic contract fixtures; not an observed CPI release',
    }

    def run(command, env=None):
        with log.open('a') as output:
            result = subprocess.run([str(x) for x in command], cwd=root,
                                    env=env or runtime_env, stdout=output,
                                    stderr=subprocess.STDOUT)
        if result.returncode:
            raise RuntimeError('Command failed; see isolated test.log: ' + str(command[0]))

    started = False
    try:
        run([binary / 'initdb', '-D', data, '-L', share, '-U', 'macrotest',
             '--auth-local=trust', '--auth-host=reject', '--no-locale', '-E', 'UTF8'])
        # Paths are resolved workspace paths; PostgreSQL string escaping keeps
        # unusual workspace names from changing this private configuration.
        quoted_socket = str(sock).replace("'", "''")
        with (data / 'postgresql.conf').open('a') as config:
            config.write("\nlisten_addresses = ''\nport = 55439\n"
                         "unix_socket_directories = '" + quoted_socket + "'\n"
                         "shared_buffers = '32MB'\nmax_connections = 20\nfsync = off\n")
        run([binary / 'pg_ctl', '-D', data, '-l', out / 'postgres.log',
             '-w', '-t', '20', 'start'])
        started = True
        for module in ('psycopg2', 'psycopg'):
            try:
                pg = importlib.import_module(module)
                break
            except ImportError:
                continue
        else:
            raise RuntimeError('No local PostgreSQL Python driver')
        conn = pg.connect(host=str(sock), port=55439, user='macrotest', dbname='postgres')
        try:
            conn.autocommit = True
            with conn.cursor() as cursor:
                cursor.execute('CREATE DATABASE macro_release_test_r30')
                if args.us_risk_fixture:
                    cursor.execute('CREATE DATABASE macro_release_test_us_r32')
        finally:
            conn.close()
        env = dict(runtime_env,
                   PHOENIXA_RELEASE_TEST_DSN=(f'host={sock} port=55439 user=macrotest '
                                             'dbname=macro_release_test_r30 sslmode=disable'),
                   PHOENIXA_RELEASE_TEST_EXPORT_PATH=str(out / 'api_export.json'))
        fixture = None
        if args.capture_fixture:
            fixture_path = (root / args.capture_fixture).resolve()
            fixture_path.relative_to(workspace_logs)
            fixture = json.loads(fixture_path.read_text())
            env.update(PHOENIXA_RELEASE_CAPTURE_FIXTURE=str(fixture_path),
                       PHOENIXA_RELEASE_CAPTURE_EXPORT_PATH=str(out / 'captured_api_export.json'))
        selector = 'TestMacroReleaseJournalPostgres'
        if args.us_risk_fixture:
            us_fixture_path = (root / args.us_risk_fixture).resolve()
            us_fixture_path.relative_to(workspace_logs)
            env.update(PHOENIXA_USRISK_TEST_DSN=(f'host={sock} port=55439 user=macrotest '
                                               'dbname=macro_release_test_us_r32 sslmode=disable'),
                       PHOENIXA_USRISK_TEST_FIXTURE=str(us_fixture_path),
                       PHOENIXA_USRISK_PYTHON=sys.executable,
                       PHOENIXA_USRISK_REPO_ROOT=str(root),
                       PHOENIXA_USRISK_VERIFY_SCRIPT=str(root / 'app/projects/aegis/tools/verify_us_risk_api.py'),
                       PHOENIXA_USRISK_VERIFY_OUTPUT=str(out / 'us_risk_api_verification.json'),
                       PHOENIXA_US_DAILY_VERIFY_SCRIPT=str(root / 'app/projects/aegis/tools/verify_us_daily_runtime.py'),
                       PHOENIXA_US_DAILY_VERIFY_OUTPUT=str(out / 'us_daily_runtime_verification.json'),
                       PHOENIXA_US_DAILY_HISTORY_OUTPUT=str(out / 'us_daily_history_verification.json'),
                       PHOENIXA_US_EVENT_VERIFY_OUTPUT=str(out/'us_event_runtime_verification.json'))
            selector += '|TestUSRiskJournalPostgres'
            if args.employment_fixture:
                employment_path = (root / args.employment_fixture).resolve()
                employment_path.relative_to(workspace_logs)
                env.update(PHOENIXA_EMPLOYMENT_FIXTURE=str(employment_path),
                           PHOENIXA_EMPLOYMENT_OUTPUT=str(out / 'employment_runtime_verification.json'))
            if args.policy_fixture:
                policy_path = (root / args.policy_fixture).resolve()
                policy_path.relative_to(workspace_logs)
                env.update(PHOENIXA_POLICY_FIXTURE=str(policy_path),
                           PHOENIXA_POLICY_OUTPUT=str(out / 'policy_runtime_verification.json'))
            if args.dxy_fixture:
                dxy_path=(root/args.dxy_fixture).resolve();dxy_path.relative_to(workspace_logs)
                env.update(PHOENIXA_DXY_FIXTURE=str(dxy_path),PHOENIXA_DXY_OUTPUT=str(out/'dxy_runtime_verification.json'))
            if args.macro_context_fixture:
                context_path=(root/args.macro_context_fixture).resolve();context_path.relative_to(workspace_logs)
                env.update(PHOENIXA_MACRO_CONTEXT_FIXTURE=str(context_path),PHOENIXA_MACRO_CONTEXT_OUTPUT=str(out/'macro_context_runtime_verification.json'))
            if args.ft_fixture:
                ft_path=(root/args.ft_fixture).resolve()
                ft_path.relative_to(workspace_logs)
                env.update(PHOENIXA_USRISK_FT_FIXTURE=str(ft_path),PHOENIXA_USRISK_FT_OUTPUT=str(out/'us_ft_runtime_verification.json'))
        run([args.go, '-C', root / 'app/projects/phoenixA', 'test', '-count=1', '-run',
             selector, '-v', './internal/dao'], env)
        if args.us_risk_fixture:
            if args.policy_fixture:
                policy_result = json.loads((out / 'policy_runtime_verification.json').read_text())
                if not policy_result['passed']:
                    raise AssertionError(policy_result['checks'])
                state.update(policy_runtime_checks=policy_result['checks'],
                             policy_fixture_sha256=hashlib.sha256(policy_path.read_bytes()).hexdigest())
            if args.macro_context_fixture:
                context_result=json.loads((out/'macro_context_runtime_verification.json').read_text())
                if not context_result['passed']:raise AssertionError(context_result['checks'])
                state.update(macro_context_checks=context_result['checks'],macro_context_fixture_sha256=hashlib.sha256(context_path.read_bytes()).hexdigest())
            if args.dxy_fixture:
                dxy_result=json.loads((out/'dxy_runtime_verification.json').read_text())
                if not dxy_result['passed']:raise AssertionError(dxy_result['checks'])
                state.update(dxy_runtime_checks=dxy_result['checks'],dxy_fixture_sha256=hashlib.sha256(dxy_path.read_bytes()).hexdigest())
            if args.employment_fixture:
                employment_result = json.loads((out / 'employment_runtime_verification.json').read_text())
                if not employment_result['passed']:
                    raise AssertionError(employment_result['checks'])
                state.update(employment_runtime_checks=employment_result['checks'],
                             employment_fixture_sha256=hashlib.sha256(employment_path.read_bytes()).hexdigest(),
                             employment_runtime_sha256=hashlib.sha256((out / 'employment_runtime_verification.json').read_bytes()).hexdigest())
            if args.ft_fixture:
                ft_result=json.loads((out/'us_ft_runtime_verification.json').read_text())
                if not ft_result['passed']:raise AssertionError(ft_result['checks'])
                state.update(ft_runtime_checks=ft_result['checks'],ft_runtime_sha256=hashlib.sha256((out/'us_ft_runtime_verification.json').read_bytes()).hexdigest(),ft_fixture_sha256=hashlib.sha256(ft_path.read_bytes()).hexdigest())
            us_result = json.loads((out / 'us_risk_api_verification.json').read_text())
            if not us_result['passed']:
                raise AssertionError(us_result['checks'])
            daily_result=json.loads((out/'us_daily_runtime_verification.json').read_text())
            if not daily_result['passed']:raise AssertionError(daily_result['checks'])
            event_result=json.loads((out/'us_event_runtime_verification.json').read_text())
            if not event_result['passed']:raise AssertionError(event_result['checks'])
            state.update(us_event_runtime_checks=event_result['checks'],us_event_runtime_sha256=hashlib.sha256((out/'us_event_runtime_verification.json').read_bytes()).hexdigest())
            history_result=json.loads((out/'us_daily_history_verification.json').read_text())
            if not history_result['passed']:raise AssertionError(history_result['checks'])
            state.update(us_daily_history_checks=history_result['checks'], us_daily_history_sha256=hashlib.sha256((out/'us_daily_history_verification.json').read_bytes()).hexdigest())
            state.update(us_daily_runtime_checks=daily_result['checks'], us_daily_runtime_sha256=hashlib.sha256((out/'us_daily_runtime_verification.json').read_bytes()).hexdigest())
            state.update(us_risk_api_checks=us_result['checks'],
                         fixture_type='synthetic edge cases plus separately retained actual US/CPI captures through Go HTTP/SQL/Aegis route',
                         current_view_fixture_type='synthetic CPI edge case; observed US overview is in the separate API verification result',
                         us_risk_api_result_sha256=hashlib.sha256((out / 'us_risk_api_verification.json').read_bytes()).hexdigest(),
                         us_risk_fixture_sha256=hashlib.sha256(us_fixture_path.read_bytes()).hexdigest())
        response = json.loads((out / 'api_export.json').read_text())
        rows = response['data']
        sys.path.insert(0, str(root / 'app/projects/aegis'))
        from aegis.domain.macro_release import release_view, utc_time
        key = rows[0]['event_key']
        current = release_view(rows, key, datetime.now(timezone.utc))
        before_ingestion = min(utc_time(x['received_at']) for x in rows) - timedelta(microseconds=1)
        checks = {
            'api_roundtrip_two_versions': len(rows) == 2,
            'zero_actual_retained': current['actual'] == 0,
            'negative_previous_retained': current['previous'] == -.4,
            'late_ingested_consensus_not_prior': current['pre_release_consensus'] is None,
            'published_consensus_still_visible': current['published_consensus'] == .2,
            'before_ingestion_view_empty': release_view(rows, key, before_ingestion) is None,
            'actual_available_at_present': current['actual_available_at'] is not None,
        }
        if not all(checks.values()):
            raise AssertionError(checks)
        if fixture is not None:
            observed = json.loads((out / 'captured_api_export.json').read_text())['data']
            views = [release_view(observed, key, datetime.now(timezone.utc))
                     for key in sorted({r['event_key'] for r in observed})]
            spec = fixture['specification']
            current_observed = [v for v in views if v['reference_period'] == spec['reference_period']]
            upcoming = [v for v in views if v['reference_period'] == spec['next_reference_period']]
            source_checks = {
                'official_four_actuals_after_database': len(current_observed) == 4 and {v['metric']: v['actual'] for v in current_observed} == spec['official_actuals'],
                'late_observed_forecasts_not_prior': len(current_observed) == 4 and all(v['pre_release_consensus'] is None for v in current_observed),
                'upcoming_four_not_released': len(upcoming) == 4 and all(v['actual'] is None and v['state'] == 'SCHEDULED' for v in upcoming),
                'all_collector_versions_stored': len(observed) == len(fixture['captures']),
            }
            if not all(source_checks.values()):
                raise AssertionError(source_checks)
            state.update(captured_source_checks=source_checks, captured_source_views=views,
                         capture_fixture_sha256=hashlib.sha256(fixture_path.read_bytes()).hexdigest(),
                         fixture_type='synthetic edge cases plus separately labelled observed source captures')
        files = [
            'app/projects/phoenixA/migrations/postgresql/security/0027_fed_policy_facts.sql',
            'app/projects/phoenixA/internal/dao/fed_policy_storage_integration_test.go',
            'app/projects/artemis/artemis/services/fed_policy_sources.py',
            'app/projects/aegis/tools/verify_fed_policy_runtime.py',
            'app/projects/phoenixA/migrations/postgresql/security/0026_cfi_dollar_source.sql',
            'app/projects/artemis/artemis/services/cfi_dollar.py',
            'app/projects/artemis/tests/test_cfi_dollar.py',
            'app/projects/aegis/aegis/domain/inflation_pace.py',
            'app/projects/aegis/tools/verify_macro_context_runtime.py',
            'app/projects/phoenixA/migrations/postgresql/security/0020_macro_risk_release_journal.sql',
            'app/projects/phoenixA/internal/model/macro_risk_release.go',
            'app/projects/phoenixA/internal/service/macro_risk_release_service.go',
            'app/projects/phoenixA/internal/dao/macro_risk_release_dao.go',
            'app/projects/phoenixA/internal/dao/macro_risk_release_integration_test.go',
            'app/projects/phoenixA/internal/controller/macro_risk_release_controller.go',
            'app/projects/aegis/aegis/domain/macro_release.py',
            'app/projects/aegis/tools/verify_macro_release_persistence.py',
            'docs/research/2026-10-18_market_experiments/r30_storage_specification.json',
        ]
        if args.us_risk_fixture:
            files.extend([
                *(['app/projects/aegis/tools/verify_us_dxy_runtime.py','app/projects/artemis/artemis/services/us_risk_sources.py'] if args.dxy_fixture else []),
                'app/projects/phoenixA/migrations/postgresql/security/0021_us_risk_observation_journal.sql',
                'app/projects/phoenixA/internal/service/us_risk_observation_service.go',
                'app/projects/phoenixA/internal/dao/us_risk_observation_dao.go',
                'app/projects/phoenixA/internal/dao/us_risk_observation_integration_test.go',
                'app/projects/phoenixA/internal/controller/us_risk_observation_controller.go',
                'app/projects/aegis/aegis/application/us_risk_service.py',
                'app/projects/aegis/aegis/application/us_risk_overview.py',
                'app/projects/aegis/aegis/domain/us_cash_calendar.py',
                'app/projects/aegis/tools/verify_us_risk_api.py',
                'app/projects/artemis/artemis/services/us_risk_sources.py',
                'docs/research/2026-10-18_market_experiments/r32_integration_specification.json',
            ])
        if args.us_risk_fixture:
            files.extend(['app/projects/phoenixA/migrations/postgresql/security/0022_us_risk_daily_state.sql',
                          'app/projects/phoenixA/internal/model/us_risk_daily.go',
                          'app/projects/phoenixA/internal/service/us_risk_daily_service.go',
                          'app/projects/phoenixA/internal/dao/us_risk_daily_dao.go',
                          'app/projects/phoenixA/internal/controller/us_risk_daily_controller.go',
                          'app/projects/aegis/aegis/domain/daily_pressure.py',
                          'app/projects/aegis/aegis/application/us_daily_worker.py',
                          'app/projects/aegis/tools/verify_us_daily_runtime.py',
                          'app/projects/aegis/tools/verify_us_daily_history.py',
                          'app/projects/aegis/aegis/application/us_risk_series.py',
                          'app/projects/aegis/aegis/api/us_risk_routes.py',
                          'app/projects/aegis/aegis/application/us_event_worker.py',
                          'app/projects/aegis/aegis/domain/event_candidates.py',
                          'app/projects/aegis/tools/verify_us_event_runtime.py',
                          'app/projects/phoenixA/internal/model/us_risk_event.go',
                          'app/projects/phoenixA/internal/service/us_risk_event_service.go',
                          'app/projects/phoenixA/internal/dao/us_risk_event_dao.go',
                          'app/projects/phoenixA/internal/controller/us_risk_event_controller.go',
                          'app/projects/phoenixA/internal/dao/us_risk_event_storage_integration_test.go',
                          'app/projects/phoenixA/migrations/postgresql/security/0023_us_risk_event_notice.sql'])
        if args.us_risk_fixture:
            files.extend([
                'app/projects/phoenixA/migrations/postgresql/security/0025_macro_change_and_employment.sql',
                'app/projects/phoenixA/internal/model/macro_change.go',
                'app/projects/phoenixA/internal/model/macro_movement.go',
                'app/projects/phoenixA/internal/model/macro_movement_test.go',
                'app/projects/phoenixA/internal/dao/macro_change_dao.go',
                'app/projects/phoenixA/internal/dao/macro_change_storage_integration_test.go',
                'app/projects/phoenixA/internal/service/employment_release_test.go',
                'app/projects/aegis/aegis/domain/macro_changes.py',
                'app/projects/aegis/tests/test_macro_change_runtime.py',
            ])
        if args.employment_fixture:
            files.extend(['app/projects/aegis/tools/verify_employment_runtime.py',
                          'app/projects/artemis/artemis/services/employment_release_sources.py',
                          'app/projects/artemis/artemis/services/cpi_release_sources.py',
                          'app/projects/artemis/artemis/engines/task_engine/download/cpi_release.py',
                          'app/projects/artemis/artemis/engines/task_engine/download/employment_release.py'])
        if args.ft_fixture:
            files.extend(['app/projects/phoenixA/migrations/postgresql/security/0024_ft_yield_published_change.sql',
                          'app/projects/phoenixA/internal/consts/data_source.go',
                          'app/projects/phoenixA/internal/dao/us_risk_observation_integration_test.go',
                          'app/projects/artemis/artemis/services/ft_rates.py',
                          'app/projects/aegis/tools/verify_us_ft_runtime.py'])
        state.update(checks=checks, passed=True, current_view=current,
                     input_hashes={name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                                   for name in files})
    except Exception as error:
        state.update(passed=False, error=type(error).__name__ + ': ' + str(error))
    finally:
        if started:
            try:
                run([binary / 'pg_ctl', '-D', data, '-m', 'fast', '-w', 'stop'])
                state['database_stopped'] = True
            except Exception as error:
                state['stop_error'] = str(error)
        state['finished_at'] = datetime.now(timezone.utc).isoformat()
        (out / 'results.json').write_text(json.dumps(state, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps(state, indent=2, ensure_ascii=False), flush=True)
    return 0 if state.get('passed') and state.get('database_stopped') else 1


if __name__ == '__main__':
    raise SystemExit(main())
