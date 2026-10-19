from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from measure_macro_source_cadence import analyze, compact, stats

BASE = datetime(2026, 10, 19, 1, tzinfo=timezone.utc)


def iso(seconds):
    return (BASE + timedelta(seconds=seconds)).isoformat()


def quote(identifier, source_clock, first_seen, received=None, **overrides):
    return {'observation_id': identifier, 'metric': 'DXY', 'source': 'cfi',
            'provider_identity': '14007:UDI', 'frequency': 'quote', 'observation_date': '2026-10-19',
            'source_at': iso(source_clock) if source_clock is not None else None,
            'first_seen_at': iso(first_seen), 'received_at': iso(received if received is not None else first_seen + .1),
            'value': 100., 'unit': 'index_points', 'declared_delay_minutes': None, **overrides}


def sample(at, *rows, error=None):
    result = {'started_at': iso(at), 'finished_at': iso(at + .5), 'observations': list(rows)}
    if error:
        result['error'] = error
    return result


def test_initial_archival_import_is_separate_from_in_capture_clock_progress():
    old = quote('old', -86400, -60)
    new = quote('new', 20, 22, 22.2)
    result = analyze([sample(0, old), sample(30, new), sample(60, new)])
    stream = result['streams'][0]
    assert stream['initial']['collector_recorded_age_seconds'] == 86340
    assert stream['unique_observations'] == 2 and len(stream['clock_advances']) == 1
    assert stream['in_capture_collector_recorded_age_seconds']['count'] == 1
    assert stream['in_capture_collector_recorded_age_seconds']['median'] == 2
    assert stream['clock_advances'][0]['service_ingestion_seconds'] == pytest.approx(.2)
    assert result['request_start_interval_seconds']['median'] == 30


def test_same_quote_repeated_does_not_become_new_updates_or_latency_evidence():
    row = quote('same', -100, -10)
    stream = analyze([sample(0, row), sample(30, deepcopy(row))])['streams'][0]
    assert stream['visible_samples'] == 2 and stream['unique_observations'] == 1
    assert stream['status'] == 'NO_SOURCE_CLOCK_ADVANCE_IN_CAPTURE'
    assert stream['in_capture_collector_recorded_age_seconds']['count'] == 0


def test_same_clock_revision_is_not_a_new_clock_tick():
    a = quote('a', -20, -10)
    b = quote('b', -20, 20, value=100.2)
    stream = analyze([sample(0, a), sample(30, b)])['streams'][0]
    assert stream['same_clock_new_versions'] == 1 and stream['clock_advances'] == []


def test_clock_regression_keeps_high_watermark_and_cannot_inflate_update_count():
    samples = [sample(0, quote('a', -20, -10)), sample(30, quote('b', -40, 20)),
               sample(60, quote('c', -10, 40))]
    stream = analyze(samples)['streams'][0]
    assert stream['clock_regressions'] == 1 and len(stream['clock_advances']) == 1
    assert stream['clock_advances'][0]['source_clock_step_seconds'] == 10
    assert stream['in_capture_collector_recorded_age_seconds']['count'] == 0


def test_sources_instruments_and_frequencies_never_share_a_clock():
    a = quote('a', -20, -10)
    b = quote('b', -10, 20, source='other')
    c = quote('c', -10, 20, provider_identity='other:UDI')
    d = quote('d', None, 20, frequency='daily')
    result = analyze([sample(0, a), sample(30, b, c, d)])
    assert len(result['streams']) == 4
    assert all(not s['clock_advances'] for s in result['streams'])
    assert next(s for s in result['streams'] if s['frequency'] == 'daily')['status'] == 'DATE_ONLY'


def test_bad_clock_does_not_hide_an_independent_valid_stream():
    bad = quote('bad', 60, -10)
    good = quote('good', -20, -10, metric='US2Y', source='ft', provider_identity='US2YT', unit='percent')
    result = analyze([sample(0, bad, good), sample(30, good)])
    assert len(result['clock_or_identity_issues']) == 1
    assert next(s for s in result['streams'] if s['metric'] == 'DXY')['status'] == 'INVALID_OBSERVATIONS'
    assert next(s for s in result['streams'] if s['metric'] == 'US2Y')['initial'] is not None


def test_missing_quote_clock_and_naive_clock_are_reported_without_fabrication():
    missing = quote('a', None, -10)
    naive = quote('b', -20, -10, source='other')
    naive['source_at'] = '2026-10-19T00:59:40'
    result = analyze([sample(0, missing, naive)])
    assert len(result['clock_or_identity_issues']) == 2
    assert all(s['initial'] is None for s in result['streams'])


def test_a_delayed_source_keeps_its_disclosure_and_does_not_prove_live_latency():
    a = quote('a', -1500, -10, declared_delay_minutes=20)
    b = quote('b', -1200, 20, declared_delay_minutes=20)
    stream = analyze([sample(0, a), sample(30, b)])['streams'][0]
    assert stream['clock_advances'][0]['collector_recorded_age_seconds'] == 1220
    assert stream['clock_advances'][0]['declared_delay_minutes'] == 20
    assert stream['in_capture_collector_recorded_age_seconds']['count'] == 0
    assert stream['source_clock_step_seconds']['median'] == 300


def test_transient_request_failure_is_retained_and_does_not_restart_the_window():
    a = quote('a', -20, -10)
    b = quote('b', 50, 52)
    result = analyze([sample(0, a), sample(30, error='TimeoutError'), sample(60, b)])
    assert len(result['failed_requests']) == 1
    assert result['samples'] == 3 and len(result['streams'][0]['clock_advances']) == 1


def test_immutable_observation_conflict_and_input_order_are_checked():
    a = quote('a', -20, -10)
    result = analyze([sample(0, a), sample(30, {**a, 'value': 101})])
    assert result['clock_or_identity_issues'][0]['issue'] == 'immutable observation changed'
    with pytest.raises(ValueError, match='chronological'):
        analyze([sample(30, a), sample(0, a)])


def test_compaction_retains_the_quote_clock_and_removes_unneeded_release_history():
    row = quote('a', -20, -10)
    body = {'macro_factors': [{'code': 'CPI', 'releases': [{'actual': 3}]}, {'code': 'DXY', 'latest': row}],
            'cpi_release_history': ['not collected'], 'daily_worker': {'enabled': True}, 'source_errors': {'ft': 'timeout'}}
    result = compact(body)
    assert result['observations'] == [row] and 'cpi_release_history' not in result
    assert result['source_errors'] == {'ft': 'timeout'}
    assert stats([])['p95'] is None and stats([10])['p95'] == 10


def test_late_visibility_of_preexisting_updates_cannot_prove_in_capture_arrival():
    a = quote('a', -600, -300)
    b = quote('b', -200, -150)
    stream = analyze([sample(0, a), sample(30, b)])['streams'][0]
    assert len(stream['clock_advances']) == 1
    assert not stream['clock_advances'][0]['collector_first_seen_in_capture']
    assert stream['in_capture_collector_recorded_age_seconds']['count'] == 0


def test_source_error_is_retained_even_when_the_api_still_serves_a_valid_old_quote():
    a = sample(0, quote('a', -20, -10))
    b = sample(30, quote('a', -20, -10))
    b['source_errors'] = {'cfi': 'upstream timeout'}
    result = analyze([a, b])
    assert result['source_error_samples'] == [{'sample': 1, 'errors': {'cfi': 'upstream timeout'}}]
    assert result['failed_requests'] == [] and result['streams'][0]['unique_observations'] == 1


def test_retained_capture_replays_identically_through_the_cli(tmp_path):
    import json
    import subprocess
    tool = Path(__file__).resolve().parents[1] / 'tools/measure_macro_source_cadence.py'
    source = tmp_path / 'input.jsonl'
    source.write_text('\n'.join(json.dumps(s) for s in [sample(0, quote('a', -20, -10)),
                      sample(30, quote('b', 20, 22))]) + '\n')
    reports = []
    for name in ('first', 'replay'):
        output = tmp_path / name
        subprocess.run([sys.executable, str(tool), '--input', str(source), '--output', str(output)], check=True,
                       capture_output=True, text=True)
        assert (output / 'samples.jsonl').read_bytes() == source.read_bytes()
        reports.append((output / 'results.json').read_bytes())
    assert reports[0] == reports[1]


def test_delayed_opening_quotes_report_recorded_age_without_weekend_gap_as_cadence():
    samples = [sample(0, quote('friday', -172800, -500)),
               sample(30, quote('monday1', -571, 30)),
               sample(60, quote('monday2', -541, 60)),
               sample(90, quote('monday3', -511, 90))]
    stream = analyze(samples)['streams'][0]
    assert stream['newly_received_update_recorded_age_seconds']['count'] == 3
    assert stream['newly_received_update_recorded_age_seconds']['median'] == 601
    assert stream['between_arriving_updates_source_step_seconds']['count'] == 2
    assert stream['between_arriving_updates_source_step_seconds']['max'] == 30
    assert stream['in_capture_collector_recorded_age_seconds']['count'] == 0
    assert stream['source_clock_step_seconds']['max'] > 172000
