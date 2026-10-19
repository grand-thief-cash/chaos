#!/usr/bin/env python3
"""Measure observed macro quote-clock progress through the existing read-only API.

These are timestamp ages and observed updates, not exchange latency or a service SLA.
Initial observations, date-only data, clock revisions and failed requests stay distinct.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import statistics
import time
from urllib.parse import urlsplit
from urllib.request import urlopen


FIELDS = ('observation_id', 'metric', 'source', 'provider_identity', 'frequency',
          'observation_date', 'source_at', 'first_seen_at', 'received_at', 'value',
          'unit', 'declared_delay_minutes')


def stamp(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.utcoffset() is None:
        raise ValueError('timestamp needs an explicit timezone')
    return result.astimezone(timezone.utc)


def stats(values):
    values = sorted(values)
    if not values:
        return {'count': 0, 'min': None, 'median': None, 'p95': None, 'max': None}
    point = (len(values) - 1) * .95
    lower, upper = math.floor(point), math.ceil(point)
    return {'count': len(values), 'min': values[0], 'median': statistics.median(values),
            'p95': values[lower] + (values[upper] - values[lower]) * (point - lower),
            'max': values[-1]}


def compact(body):
    rows = []
    for factor in body['macro_factors']:
        row = factor.get('latest')
        if row:
            rows.append({field: row.get(field) for field in FIELDS})
    return {'observations': rows, 'source_errors': body.get('source_errors', {}),
            'workers': {key: body.get(key) for key in ('daily_worker', 'event_worker')}}


def analyze(samples):
    if not samples:
        raise ValueError('no capture samples')
    streams, issues, errors, source_errors = {}, [], [], []
    starts, finishes = [], []
    for index, sample in enumerate(samples):
        started, finished = stamp(sample['started_at']), stamp(sample['finished_at'])
        if finished < started or (starts and started < starts[-1]):
            raise ValueError('capture samples must have chronological request clocks')
        starts.append(started)
        finishes.append(finished)
        if sample.get('error'):
            errors.append({'sample': index, 'error': sample['error']})
            continue
        if sample.get('source_errors'):
            source_errors.append({'sample': index, 'errors': sample['source_errors']})
        for row in sample.get('observations', []):
            key = tuple(row.get(k) for k in ('metric', 'source', 'provider_identity', 'frequency'))
            if any(not isinstance(k, str) or not k for k in key) or not row.get('observation_id'):
                issues.append({'sample': index, 'issue': 'incomplete stream identity'})
                continue
            state = streams.setdefault(key, {'identity': dict(zip(('metric', 'source', 'provider_identity', 'frequency'), key)),
                'seen': {}, 'initial': None, 'high_water_clock': None, 'clock_advances': [],
                'same_clock_new_versions': 0, 'clock_regressions': 0, 'date_only_observations': 0,
                'visible_samples': 0, 'latest': None})
            state['visible_samples'] += 1
            state['latest'] = row
            identifier = row['observation_id']
            if identifier in state['seen']:
                if state['seen'][identifier] != row:
                    issues.append({'sample': index, 'stream': list(key), 'issue': 'immutable observation changed'})
                continue
            state['seen'][identifier] = row
            try:
                first, received = stamp(row['first_seen_at']), stamp(row['received_at'])
                source = stamp(row['source_at']) if row.get('source_at') else None
                if key[3] == 'quote' and source is None:
                    raise ValueError('quote has no publisher timestamp')
                if received < first or received > finished or first > finished or (source and source > first):
                    raise ValueError('source/collector/service/capture clocks are inconsistent')
            except (ValueError, TypeError, KeyError) as exc:
                issues.append({'sample': index, 'stream': list(key), 'issue': str(exc)})
                continue
            evidence = {'observation_id': identifier, 'source_at': row.get('source_at'),
                        'observed_at': sample['finished_at'], 'first_seen_at': row['first_seen_at'],
                        'received_at': row['received_at'], 'value': row.get('value'),
                        'collector_recorded_age_seconds': (first - source).total_seconds() if source else None,
                        'service_ingestion_seconds': (received - first).total_seconds(),
                        'declared_delay_minutes': row.get('declared_delay_minutes'),
                        'collector_first_seen_in_capture': first >= starts[0],
                        'source_time_in_capture': source >= starts[0] if source else False}
            if state['initial'] is None:
                state['initial'] = evidence
            if source is None:
                state['date_only_observations'] += 1
                continue
            previous = state['high_water_clock']
            if previous is None:
                state['high_water_clock'] = source
                continue
            if source < previous:
                state['clock_regressions'] += 1
            elif source == previous:
                state['same_clock_new_versions'] += 1
            else:
                state['clock_advances'].append({**evidence,
                    'source_clock_step_seconds': (source - previous).total_seconds()})
                state['high_water_clock'] = source
    summaries = []
    for state in streams.values():
        advancing = state['clock_advances']
        live = [r for r in advancing if r['collector_first_seen_in_capture'] and r['source_time_in_capture']]
        arriving = [r for r in advancing if r['collector_first_seen_in_capture']]
        summaries.append({**state['identity'], 'visible_samples': state['visible_samples'],
            'unique_observations': len(state['seen']), 'initial': state['initial'],
            'latest': state['latest'], 'clock_advances': advancing,
            'same_clock_new_versions': state['same_clock_new_versions'],
            'clock_regressions': state['clock_regressions'],
            'date_only_observations': state['date_only_observations'],
            'source_clock_step_seconds': stats([r['source_clock_step_seconds'] for r in advancing]),
            'between_arriving_updates_source_step_seconds': stats([
                (stamp(b['source_at']) - stamp(a['source_at'])).total_seconds()
                for a, b in zip(arriving, arriving[1:])]),
            'newly_received_update_recorded_age_seconds': stats([r['collector_recorded_age_seconds'] for r in arriving]),
            'in_capture_collector_recorded_age_seconds': stats([r['collector_recorded_age_seconds'] for r in live]),
            'status': 'INVALID_OBSERVATIONS' if state['initial'] is None else
                      'DATE_ONLY' if state['high_water_clock'] is None
                      else 'CLOCK_ADVANCED' if advancing else 'NO_SOURCE_CLOCK_ADVANCE_IN_CAPTURE'})
    return {'capture_started_at': samples[0]['started_at'], 'capture_finished_at': samples[-1]['finished_at'],
            'samples': len(samples), 'failed_requests': errors, 'source_error_samples': source_errors,
            'clock_or_identity_issues': issues,
            'request_start_interval_seconds': stats([(b - a).total_seconds() for a, b in zip(starts, starts[1:])]),
            'request_duration_seconds': stats([(b - a).total_seconds() for a, b in zip(starts, finishes)]),
            'streams': sorted(summaries, key=lambda r: (r['metric'], r['source'], r['provider_identity'], r['frequency'])),
            'interpretation': 'Observed source-clock steps and collector-recorded timestamp ages; initial imports are separate; no exchange-latency or equity-prediction claim.'}


def capture(url, count, interval, target):
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.netloc or parts.username or parts.password:
        raise ValueError('use an HTTP(S) read-only overview URL without credentials')
    if count < 2 or interval < 1:
        raise ValueError('capture needs at least two samples and a positive interval of at least one second')
    samples, deadline = [], time.monotonic()
    with target.open('x') as handle:
        for index in range(count):
            if index:
                time.sleep(max(0, deadline - time.monotonic()))
            sample = {'started_at': datetime.now(timezone.utc).isoformat()}
            try:
                with urlopen(url, timeout=12) as response:
                    sample.update(compact(json.load(response)))
            except Exception as exc:
                sample['error'] = type(exc).__name__ + ': ' + str(exc)
            sample['finished_at'] = datetime.now(timezone.utc).isoformat()
            handle.write(json.dumps(sample, ensure_ascii=False, allow_nan=False) + '\n')
            handle.flush()
            samples.append(sample)
            deadline = max(deadline + interval, time.monotonic())
            print(json.dumps({'sample': index + 1, 'at': sample['finished_at'],
                              'observations': len(sample.get('observations', [])), 'error': sample.get('error')}), flush=True)
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--url', help='existing read-only /api/v1/risk/us/overview URL')
    source.add_argument('--input', type=Path, help='replay a retained samples.jsonl without network calls')
    parser.add_argument('--samples', type=int, default=16)
    parser.add_argument('--interval-seconds', type=float, default=30)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    if args.input:
        raw = args.input.read_bytes()
        samples = [json.loads(line) for line in raw.splitlines() if line.strip()]
        (args.output / 'samples.jsonl').write_bytes(raw)
    else:
        samples = capture(args.url, args.samples, args.interval_seconds, args.output / 'samples.jsonl')
    report = analyze(samples)
    report['input_sha256'] = hashlib.sha256((args.output / 'samples.jsonl').read_bytes()).hexdigest()
    (args.output / 'results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
    print(json.dumps({'report': str(args.output / 'results.json'),
                      'streams': [{k: s[k] for k in ('metric', 'source', 'frequency', 'status')} for s in report['streams']]}), flush=True)


if __name__ == '__main__':
    main()
