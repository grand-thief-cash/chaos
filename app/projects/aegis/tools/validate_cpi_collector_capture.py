"""R31 ordinary-HTTP capture or offline replay; no business database writes."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import requests


def run(root, registration, output, replay=None):
    output.resolve().relative_to((root / 'logs').resolve())
    output.mkdir(parents=True, exist_ok=False)
    spec = json.loads(registration.read_text())
    started = datetime.now(timezone.utc)
    sys.path.insert(0, str(root / 'app/projects/artemis'))
    from artemis.services.cpi_release_sources import collect_calendar, timestamp, BAIDU_URL, WEEKLY_URL
    sys.path.insert(0, str(root / 'app/projects/aegis'))
    from aegis.domain.macro_release import parse_baidu, parse_forexfactory, append_vintages, release_view
    requests_log = []
    recorded = json.loads((replay / 'manifest.json').read_text()) if replay else None
    clock_value = [timestamp(recorded['started_at']) if replay else started]

    class ReplayResponse:
        def __init__(self, record):
            self.status_code = record['status']
            self.headers = record['headers']
            self.content = (replay / record['file']).read_bytes()
            assert hashlib.sha256(self.content).hexdigest() == record['sha256']

        def json(self):
            return json.loads(self.content)

        def raise_for_status(self):
            if self.status_code >= 400:
                raise requests.HTTPError('replayed HTTP ' + str(self.status_code))

    def clock():
        return clock_value[0] if replay else datetime.now(timezone.utc)

    def get(url, params, **kwargs):
        index = len(requests_log)
        if replay:
            record = recorded['requests'][index]
            assert record['url'] == url and record['params'] == params
            response = ReplayResponse(record)
            clock_value[0] = timestamp(record['received_at'])
        else:
            response = requests.get(url, params=params, **kwargs)
        received = clock()
        filename = f'response_{index}.json'
        (output / filename).write_bytes(response.content)
        requests_log.append({'url': url, 'params': params, 'received_at': received.isoformat(),
                             'status': response.status_code, 'headers': dict(response.headers),
                             'sha256': hashlib.sha256(response.content).hexdigest(), 'file': filename})
        return response

    today = clock().astimezone(ZoneInfo('Asia/Shanghai')).date()
    rows, stats = collect_calendar(today, get=get, clock=clock)
    manifest = {'started_at': (timestamp(recorded['started_at']) if replay else started).isoformat(),
                'requests': requests_log, 'mode': 'offline replay' if replay else 'ordinary HTTP',
                'replay_input': str(replay) if replay else None}
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n')
    independent = []
    for request in requests_log:
        if request['status'] != 200:
            continue
        payload = json.loads((output / request['file']).read_bytes())
        if request['url'] not in (BAIDU_URL, WEEKLY_URL):
            continue
        if request['url'] == BAIDU_URL and payload.get('ResultCode') != 0:
            continue
        parser = parse_baidu if request['url'] == BAIDU_URL else parse_forexfactory
        independent.extend(parser(payload, request['received_at']))
    def canonical(row):
        return tuple(row[k] for k in ('metric', 'source', 'scheduled_at', 'reference_period',
                                     'actual', 'consensus', 'previous'))
    current = [r for r in rows if r['source'] == 'baidu' and r['reference_period'] == spec['reference_period']
               and timestamp(r['scheduled_at']).date().isoformat() == spec['reference_release_date']]
    next_rows = [r for r in rows if r['source'] == 'baidu' and r['reference_period'] == spec['next_reference_period']
                 and timestamp(r['scheduled_at']).date().isoformat() == spec['next_release_date']]
    journal = append_vintages([], independent)
    current_keys = {r['event_key'] for r in independent if r['source'] == 'baidu'
                    and r['reference_period'] == spec['reference_period']}
    views = [release_view(journal, key, clock()) for key in sorted(current_keys)]
    checks = {
        'complete_baidu_pagination': stats['baidu_complete'],
        'no_source_errors': not stats['source_errors'],
        'current_four_match_official_reference': len(current) == 4 and {r['metric']: r['actual'] for r in current} == spec['official_actuals'],
        'future_four_actuals_null': len(next_rows) == 4 and all(r['actual'] is None for r in next_rows),
        'independent_parser_contract_matches': sorted(map(canonical, rows), key=repr) == sorted(map(canonical, independent), key=repr),
        'late_capture_not_pre_release_consensus': len(views) == 4 and all(v['pre_release_consensus'] is None for v in views),
    }
    if replay:
        checks['all_original_requests_replayed'] = len(requests_log) == len(recorded['requests'])
    manifest = {'started_at': (timestamp(recorded['started_at']) if replay else started).isoformat(),
                'requests': requests_log, 'mode': 'offline replay' if replay else 'ordinary HTTP',
                'replay_input': str(replay) if replay else None}
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n')
    fixture = {'captures': rows, 'specification': spec}
    (output / 'capture_fixture.json').write_text(json.dumps(fixture, indent=2, ensure_ascii=False) + '\n')
    result = {'specification': spec, 'checks': checks, 'passed': all(checks.values()),
              'capture_count': len(rows), 'stats': stats, 'current_views': views,
              'source_requests': requests_log, 'scope': 'captured-source contract; no publisher first-release latency measurement or business DB write',
              'input_hashes': {str(registration): hashlib.sha256(registration.read_bytes()).hexdigest()},
              'code_hashes': {str(p): hashlib.sha256((root / p).read_bytes()).hexdigest() for p in (
                  Path('app/projects/artemis/artemis/services/cpi_release_sources.py'),
                  Path('app/projects/artemis/artemis/engines/task_engine/download/cpi_release.py'),
                  Path('app/projects/aegis/aegis/domain/macro_release.py'),
                  Path('app/projects/aegis/tools/validate_cpi_collector_capture.py'))},
              'fixture_sha256': hashlib.sha256((output / 'capture_fixture.json').read_bytes()).hexdigest()}
    (output / 'results.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps({k: result[k] for k in ('checks', 'passed', 'capture_count', 'stats')}, indent=2, ensure_ascii=False))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=Path('.'))
    p.add_argument('--registration', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--replay', type=Path)
    args = p.parse_args()
    raise SystemExit(run(args.root.resolve(), args.registration, args.output, args.replay))
