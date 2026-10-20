from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest
import requests

from artemis.services import cpi_release_sources as source
from artemis.engines.task_engine.download import cpi_release as worker

UTC = timezone.utc
NOW = datetime(2026, 10, 14, 12, 29, tzinfo=UTC)


def event(title='美国9月核心CPI月率季调后(%)', actual='未公布', **overrides):
    return dict(region='美国', title=title, date='2026-10-14', time='20:30',
                pubVal=actual, indicateVal='0.2%', formerVal='-0.4%', **overrides)


def calendar(rows, total=None):
    return {'ResultCode': 0, 'Result': {'calendarInfo': [
        {'date': '2026-10-14', 'list': rows, 'total': len(rows) if total is None else total}]}}


class Response:
    def __init__(self, body=None, status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}
        self.content = json.dumps(body, ensure_ascii=False).encode()

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError('HTTP ' + str(self.status_code))


def test_parser_preserves_percent_zero_negative_null_and_reference_clock():
    rows = source.baidu_rows(calendar([event(actual='0.0%'), event(title='美国9月CPI月率季调后(%)', actual='-0.4%'),
                                       event(title='美国9月CPI年率未季调(%)')]), NOW)
    assert [r['actual'] for r in rows] == [0, -.4, None]
    assert rows[0]['previous'] == -.4 and rows[0]['reference_period'] == '2026-09'
    assert rows[0]['scheduled_at'] == '2026-10-14T12:30:00+00:00'
    assert rows[0]['first_seen_at'] == NOW.isoformat()
    assert rows[0]['source_actual_updated_at'] is None
    assert 'received_at' not in rows[0] and 'event_key' not in rows[0]
    winter = event(title='美国12月核心CPI月率季调后(%)')
    winter.update(date='2027-01-12', time='21:30')
    parsed = source.baidu_rows(calendar([winter]), NOW)[0]
    assert parsed['reference_period'] == '2026-12' and '13:30:00' in parsed['scheduled_at']


def test_wrong_seasonal_basis_is_not_relabelled_and_nonfinite_rejected():
    assert source.baidu_rows(calendar([event(title='美国9月核心CPI月率未季调(%)')]), NOW) == []
    with pytest.raises(ValueError):
        source.percent('NaN')
    with pytest.raises(ValueError):
        source.timestamp(datetime(2026, 10, 14))


def test_weekly_export_has_no_actual_or_certified_reference_month():
    rows = source.weekly_rows([{'country': 'USD', 'title': 'Core CPI m/m',
                               'date': '2026-10-14T08:30:00-04:00',
                               'forecast': '.2%', 'previous': '0.0%', 'actual': '99%'}], NOW)
    assert rows[0]['actual'] is None and rows[0]['reference_period'] is None
    assert rows[0]['previous'] == 0 and rows[0]['consensus'] == .2


def test_page_number_pagination_retains_cpi_on_second_page():
    pages = []
    def get(url, params, **kwargs):
        pages.append(params['pn'])
        return Response(calendar([event(actual='0.3%')] if params['pn'] == '0' else
                                 [event(title='美国9月CPI年率未季调(%)', actual='3.7%')], total=2))
    rows, stats = source.collect(date(2026, 10, 14), date(2026, 10, 14), get=get,
                                 clock=lambda: NOW, include_weekly=False)
    assert pages == ['0', '1'] and len(rows) == 2 and stats['baidu_complete']
    assert rows[1]['metric'] == 'CPI_HEADLINE_YOY_NSA'
    assert rows[1]['raw_payload']['params']['pn'] == '1'


def test_partial_page_failure_keeps_already_captured_facts():
    def get(url, params, **kwargs):
        if params['pn'] == '1':
            raise requests.ConnectionError('temporary disconnect')
        return Response(calendar([event(actual='0.3%')], total=2))
    rows, stats = source.collect(date(2026, 10, 14), date(2026, 10, 14), get=get,
                                 clock=lambda: NOW, include_weekly=False)
    assert len(rows) == 1 and not stats['baidu_complete'] and 'baidu' in stats['source_errors']


def test_fast_capture_does_not_reuse_hourly_snapshot():
    state, calls, clock = source.CaptureState(), [], [NOW]
    def get(url, **kwargs):
        calls.append(url)
        return Response(calendar([event(actual='0.0%' if len(calls) == 2 else '未公布')]))
    options = dict(state=state, clock=lambda: clock[0], get=get, include_weekly=False)
    first, _ = source.collect(date(2026, 10, 14), date(2026, 10, 14), **options)
    clock[0] += timedelta(minutes=2)
    second, _ = source.collect(date(2026, 10, 14), date(2026, 10, 14), fast=True, **options)
    assert len(calls) == 2 and first[0]['actual'] is None and second[0]['actual'] == 0
    assert second[0]['first_seen_at'] != first[0]['first_seen_at']


def test_one_bad_metric_does_not_hide_other_valid_release_facts():
    def get(url, **kwargs):
        return Response(calendar([event(actual='NaN'), event(title='美国9月CPI月率季调后(%)', actual='0.6%')]))
    rows, stats = source.collect(date(2026, 10, 14), date(2026, 10, 14), get=get,
                                 clock=lambda: NOW, include_weekly=False)
    assert len(rows) == 1 and rows[0]['actual'] == .6 and stats['baidu_complete']
    assert stats['source_errors']['baidu_records'][0]['title'] == '美国9月核心CPI月率季调后(%)'


def test_weekly_hourly_cache_does_not_create_a_new_capture_time():
    state, calls, clock = source.CaptureState(), [], [NOW]
    weekly = [{'country': 'USD', 'title': 'CPI m/m', 'date': '2026-10-14T08:30:00-04:00',
               'forecast': '.6%', 'previous': '.4%'}]
    def get(url, **kwargs):
        calls.append(url)
        return Response(weekly if url == source.WEEKLY_URL else calendar([]))
    args = dict(state=state, clock=lambda: clock[0], get=get)
    first, _ = source.collect(date(2026, 10, 14), date(2026, 10, 14), **args)
    clock[0] += timedelta(minutes=30)
    second, _ = source.collect(date(2026, 10, 14), date(2026, 10, 14), **args)
    assert calls.count(source.WEEKLY_URL) == 1 and first == second
    assert second[0]['first_seen_at'] == NOW.isoformat()
    clock[0] += timedelta(minutes=31)
    source.collect(date(2026, 10, 14), date(2026, 10, 14), **args)
    assert calls.count(source.WEEKLY_URL) == 2


@pytest.mark.parametrize('status', [401, 403])
def test_permission_rejection_persists_without_expiry_and_other_publisher_works(status):
    class Backend:
        saved = {}
        def get_json(self, key):
            return self.saved.get(key), None
        def set_json(self, key, value, ttl):
            self.saved[key] = value
            if 'stop:baidu' in key:
                assert ttl is None
    backend, calls = Backend(), []
    weekly = [{'country': 'USD', 'title': 'CPI m/m', 'date': NOW.isoformat(), 'forecast': '.6%'}]
    def get(url, **kwargs):
        calls.append(url)
        return Response(weekly) if url == source.WEEKLY_URL else Response(status=status)
    for clock in [NOW, NOW + timedelta(days=2)]:
        rows, stats = source.collect(date(2026, 10, 14), date(2026, 10, 14),
                                     state=source.CaptureState(backend), get=get, clock=lambda: clock)
        assert len(rows) == 1 and rows[0]['source'] == 'forexfactory'
        assert 'baidu' in stats['source_errors']
    assert calls.count(source.BAIDU_URL) == 1


def test_rate_limit_respects_retry_after_and_does_not_change_host():
    state, calls, clock = source.CaptureState(), [], [NOW]
    def get(url, **kwargs):
        calls.append(url)
        return Response(status=429, headers={'Retry-After': '120'}) if len(calls) == 1 else Response(calendar([]))
    args = dict(state=state, clock=lambda: clock[0], get=get, include_weekly=False)
    for seconds in [0, 119, 120]:
        clock[0] = NOW + timedelta(seconds=seconds)
        source.collect(date(2026, 10, 14), date(2026, 10, 14), **args)
    assert calls == [source.BAIDU_URL, source.BAIDU_URL]


@pytest.mark.parametrize('planned,now,active', [
    ('2026-10-14T12:30:00Z', '2026-10-14T12:00:00Z', True),
    ('2026-10-14T12:30:00Z', '2026-10-14T11:59:59Z', False),
    ('2026-11-10T13:30:00Z', '2026-11-10T13:29:00Z', True),
    ('2026-11-10T13:30:00Z', '2026-11-10T15:30:01Z', False),
])
def test_window_uses_schedule_not_fixed_beijing_hour(monkeypatch, planned, now, active):
    calls = []
    class Client:
        def get(self, path, params):
            return Response({'data': [{'metric': 'CPI_CORE_MOM_SA', 'scheduled_at': planned}], 'has_more': False})
    ctx = SimpleNamespace(params={'scope': 'window'}, stats={}, dept_http={worker.DeptServices.PHOENIXA: Client()},
                          skip=lambda message: calls.append(('skip', message)))
    monkeypatch.setattr(worker, 'utc_now', lambda: source.timestamp(now))
    monkeypatch.setattr(worker.source, 'collect', lambda family, day, end, **kwargs: (calls.append(('fetch', day)) or [], {'source_errors': {}}))
    worker.CPIReleaseRefresh().execute(ctx)
    assert any(c[0] == 'fetch' for c in calls) == active
    assert any(c[0] == 'skip' for c in calls) != active


def test_sink_preserves_collector_time_and_propagates_failure():
    captured = source.baidu_rows(calendar([event(actual='0.0%')]), NOW)
    calls = []
    class Client:
        def post(self, path, body):
            calls.append((path, body))
            return Response({'inserted': 1})
    ctx = SimpleNamespace(stats={}, dept_http={worker.DeptServices.PHOENIXA: Client()})
    worker.CPIReleaseRefresh().sink(ctx, captured)
    assert ctx.stats['inserted_count'] == 1 and calls[0][1][0]['first_seen_at'] == NOW.isoformat()
    captured[0]['actual_value'] = 0.1
    Client.post = lambda *args: Response(status=503)
    with pytest.raises(requests.HTTPError):
        worker.CPIReleaseRefresh().sink(ctx, captured)


def test_unknown_scope_and_unordered_range_fail_before_network():
    with pytest.raises(ValueError):
        worker.CPIReleaseRefresh().execute(SimpleNamespace(params={'scope': 'future'}))
    with pytest.raises(ValueError):
        source.collect(date(2026, 10, 15), date(2026, 10, 14))


def test_calendar_discovers_dates_without_turning_midnight_hint_into_release_time():
    dates = []
    def get(url, params, **kwargs):
        if url == source.WEEKLY_URL:
            return Response([])
        if url == source.DATE_URL:
            return Response({'result': {'data': [
                {'COUNTRY': '美国', 'INDICATOR_ID': 'EMG00000733', 'PUBLISH_DATE': '2026-10-14 00:00:00'},
                {'COUNTRY': '美国', 'INDICATOR_ID': 'EMG00000733', 'PUBLISH_DATE': '2026-11-10 00:00:00'}]}})
        assert params['start_date'] == params['end_date']
        dates.append(params['start_date'])
        row = event()
        row.update(date=params['start_date'], time='21:30' if '11-10' in row['date'] else '20:30')
        return Response(calendar([row]))
    rows, stats = source.collect_calendar(date(2026, 10, 18), get=get, clock=lambda: NOW)
    assert dates == ['2026-10-14', '2026-11-10'] and len(rows) == 2
    assert all('00:00:00' not in r['scheduled_at'] for r in rows)
    assert stats['baidu_complete'] and all(h['precision'] == 'date_only' for h in stats['date_hints'])
    assert len(stats['source_errors']['baidu_missing_metrics']) == 3


def test_date_discovery_failure_keeps_weekly_and_supported_day_capture():
    def get(url, params, **kwargs):
        if url == source.DATE_URL:
            raise requests.ConnectionError('unavailable')
        if url == source.WEEKLY_URL:
            return Response([{'country': 'USD', 'title': 'Core CPI m/m', 'date': NOW.isoformat(), 'forecast': '.2%'}])
        return Response(calendar([event(actual='0.3%')]))
    rows, stats = source.collect_calendar(date(2026, 10, 18), get=get, clock=lambda: NOW)
    assert {r['source'] for r in rows} == {'baidu', 'forexfactory'}
    assert stats['source_errors']['eastmoney_dates'] and stats['baidu_complete']


def test_task_registry_reload_keeps_local_source_backoff_state():
    from artemis.consts import TaskCode
    from artemis.core.task_registry import registry
    previous = worker.SOURCE_STATE
    resolved = registry.get_task(TaskCode.CPI_RELEASE_REFRESH)
    assert resolved.__name__ == 'CPIReleaseRefresh'
    assert worker.SOURCE_STATE is previous


def test_fast_poll_refreshes_each_fifteen_second_tick_despite_response_duration():
    state, calls, clock = source.CaptureState(), [], [NOW]
    def get(url, **kwargs):
        calls.append(url)
        clock[0] += timedelta(milliseconds=200)
        return Response(calendar([event()]))
    options = dict(state=state, clock=lambda: clock[0], get=get, include_weekly=False, fast=True)
    first, _ = source.collect(date(2026, 10, 14), date(2026, 10, 14), **options)
    clock[0] = NOW + timedelta(seconds=15)
    second, _ = source.collect(date(2026, 10, 14), date(2026, 10, 14), **options)
    assert len(calls) == 2 and first[0]['first_seen_at'] != second[0]['first_seen_at']
