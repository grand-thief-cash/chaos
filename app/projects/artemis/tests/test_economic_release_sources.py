from copy import deepcopy
from datetime import date, datetime, timezone, timedelta
import json

import pytest
from artemis.services import economic_release_sources as source
from artemis.services import cpi_release_sources as common

NOW = datetime(2026, 10, 19, tzinfo=timezone.utc)


def calendar(rid=50):
    return ('<div id="release-dates-pager"><table>'
            '<tr><td>Friday October 02, 2026</td></tr>'
            f'<tr><td>7:30 am</td><td><a href="/release?rid={rid}">Release</a></td></tr>'
            '<tr><td>Friday November 06, 2026</td></tr>'
            f'<tr><td>7:30 am</td><td><a href="/release?rid={rid}">Release</a></td></tr>'
            '</table></div> All times are US Central Time')


def item(metric='NFP_PAYROLL_CHANGE_SA', value=29):
    identity, name, _ = source.SERIES[metric]
    raw = {'COUNTRY': '美国', 'INDICATOR_ID': identity, 'INDICATOR_NAME': name,
           'PUBLISH_DATE': '2026-10-02 00:00:00', 'REPORT_DATE': '2026-09-01 00:00:00',
           'VALUE': value, 'PRE_VALUE': 133}
    return {'payload': {'success': True, 'result': {'data': [raw]}},
            'captured_at': NOW.isoformat(), 'metadata': {'response_sha256': 'verified'}}


class Response:
    def __init__(self, data, status=200):
        self.status_code = status
        self.headers = {}
        self.data = data
        self.text = data if isinstance(data, str) else json.dumps(data)
        self.content = self.text.encode()

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError('HTTP ' + str(self.status_code))


@pytest.mark.parametrize('value', [29, 0, -29, None])
def test_api_payroll_native_thousands_never_uses_page_display_zoom(value):
    rows = source.eastmoney_rows('NFP_PAYROLL_CHANGE_SA', item(value=value), {}, date(2026, 10, 2), date(2026, 10, 2))
    row = rows[0]
    assert row['actual'] == value and row['previous'] == 133
    assert row['unit'] == 'thousand_persons' and row['source'] == 'eastmoney'
    assert row['source_actual_updated_at'] is None and row['first_seen_at'] == NOW.isoformat()
    assert row['scheduled_at'] == '2026-10-02T12:30:00+00:00'
    assert row['raw_payload']['publication_date_precision'] == 'date_only'
    assert row['raw_payload']['schedule_basis'] == 'bls_0830_et_rule'


def test_calendar_uses_documented_central_timezone_and_dst():
    rows = source.fred_schedule_rows(calendar(), 50)
    assert rows[date(2026, 10, 2)].isoformat() == '2026-10-02T12:30:00+00:00'
    assert rows[date(2026, 11, 6)].isoformat() == '2026-11-06T13:30:00+00:00'
    parsed = source.eastmoney_rows('NFP_PAYROLL_CHANGE_SA', item(), rows, date(2026, 10, 2), date(2026, 10, 2))[0]
    assert parsed['raw_payload']['schedule_basis'] == 'fred_calendar'
    with pytest.raises(ValueError):
        source.fred_schedule_rows(calendar().replace('All times are US Central Time', ''), 50)
    with pytest.raises(ValueError):
        source.fred_schedule_rows(calendar(), 10)


def test_changed_identity_and_seasonal_adjustment_cannot_silently_change_metric():
    changed = item('CPI_CORE_MOM_SA')
    changed['payload']['result']['data'][0]['INDICATOR_NAME'] = '美国:核心CPI:季调:当月同比'
    with pytest.raises(ValueError):
        source.eastmoney_rows('CPI_CORE_MOM_SA', changed, {}, date(2026, 10, 2), date(2026, 10, 2))
    assert 'CPI_CORE_YOY_NSA' not in source.SERIES
    assert all(r[0] != 'EMG00000746' for r in source.SERIES.values())


def test_core_unadjusted_yoy_preserves_index_operands_previous_and_missing_month():
    csv = ('observation_date,CPILFENS\n2025-08-01,329.970\n2025-09-01,330.804\n'
           '2025-10-01,\n2026-08-01,338.041\n2026-09-01,339.287\n')
    anchor = source.eastmoney_rows('CPI_HEADLINE_YOY_NSA', item('CPI_HEADLINE_YOY_NSA'), {}, date(2026, 10, 2), date(2026, 10, 2))[0]
    future = deepcopy(anchor);future['reference_period'] = '2026-10'
    rows = source.core_nsa_rows({'payload': csv, 'captured_at': NOW.isoformat(), 'metadata': {}}, [anchor, future])
    assert rows[0]['actual'] == 2.6 and rows[0]['previous'] == 2.4
    assert rows[0]['metric'] == 'CPI_CORE_YOY_NSA' and rows[0]['source'] == 'fred'
    assert rows[0]['raw_payload']['source_row']['year_ago_index'] == '330.804'
    assert rows[1]['actual'] is None and rows[1]['previous'] == 2.6
    with pytest.raises(ValueError):
        source.core_nsa_rows({'payload': csv.replace('CPILFENS', 'CPILFESL')}, [anchor])


def test_independent_collector_never_contacts_paused_baidu_and_caches_fast_requests():
    calls = []; clock = [NOW]; state = common.CaptureState()
    state.put('stop:baidu', {'reason': 'HTTP 403'}, NOW, None)
    def get(url, params, **kwargs):
        calls.append((url, params))
        assert url != common.BAIDU_URL
        if url == source.CALENDAR_URL:
            return Response(calendar())
        if url == common.DATE_URL:
            metric = next(k for k,v in source.SERIES.items() if v[0] in params['filter'])
            return Response(item(metric)['payload'])
        raise AssertionError(url)
    def run():
        return source.collect('employment', date(2026, 10, 2), date(2026, 10, 2), state=state,
                              include_weekly=False, fast=True, get=get, clock=lambda:clock[0])
    rows, stats = run()
    assert len(rows) == 2 and not stats['source_errors'] and len(calls) == 3
    clock[0] += timedelta(seconds=5);run();assert len(calls) == 3
    clock[0] += timedelta(seconds=10);run();assert len(calls) == 5
    assert state.get('stop:baidu', clock[0])['reason'] == 'HTTP 403'


def test_calendar_failure_still_returns_actuals_and_separately_archives_forecasts():
    def get(url, params, **kwargs):
        if url == source.CALENDAR_URL:
            return Response('', status=503)
        if url == common.DATE_URL:
            metric = next(k for k,v in source.SERIES.items() if v[0] in params['filter'])
            return Response(item(metric)['payload'])
        return Response([{'country': 'USD', 'title': 'Non-Farm Employment Change',
                          'date': '2026-10-02T08:30:00-04:00', 'forecast': '90K', 'previous': '133K'}])
    rows, stats = source.collect('employment', date(2026, 10, 2), date(2026, 10, 2), get=get, clock=lambda:NOW)
    assert stats['source_errors']['fred_calendar_2026'] and len(rows) == 3
    actuals = [r for r in rows if r['source'] == 'eastmoney']
    assert all(r['consensus'] is None for r in actuals)
    forecast = next(r for r in rows if r['source'] == 'forexfactory')
    assert forecast['consensus'] == 90 and forecast['actual'] is None
    assert forecast['first_seen_at'] == NOW.isoformat()


def test_metric_failure_preserves_successful_other_actuals():
    def get(url, params, **kwargs):
        if url == source.CALENDAR_URL:return Response(calendar())
        if source.SERIES['NFP_PAYROLL_CHANGE_SA'][0] in params['filter']:
            return Response({'success': False})
        return Response(item('UNEMPLOYMENT_RATE_SA', 4.2)['payload'])
    rows, stats = source.collect('employment', date(2026, 10, 2), date(2026, 10, 2),
                                include_weekly=False, get=get, clock=lambda:NOW)
    assert len(rows) == 1 and rows[0]['actual'] == 4.2
    assert 'NFP_PAYROLL_CHANGE_SA' in stats['source_errors']


def test_cpi_collects_four_consistent_basis_metrics_with_independent_core_index():
    def get(url, params, **kwargs):
        if url == source.CALENDAR_URL:return Response(calendar(10))
        if url == source.CORE_URL:
            assert params['id'] == 'CPILFENS'
            return Response('observation_date,CPILFENS\n2025-08-01,329.970\n2025-09-01,330.804\n2026-08-01,338.041\n2026-09-01,339.287\n')
        metric = next(k for k,v in source.SERIES.items() if v[0] in params['filter'])
        assert metric != 'CPI_CORE_YOY_NSA'
        return Response(item(metric, .3)['payload'])
    rows, stats = source.collect('cpi', date(2026, 10, 2), date(2026, 10, 2), include_weekly=False, get=get, clock=lambda:NOW)
    assert {r['metric'] for r in rows} == set(common.METRICS.values())
    assert not stats['source_errors']
    core = next(r for r in rows if r['source'] == 'fred')
    assert core['actual'] == 2.6 and core['consensus'] is None and core['source_actual_updated_at'] is None


def test_calendar_collects_six_actual_cpi_months_without_extending_jobs(monkeypatch):
    calls=[]
    monkeypatch.setattr(source,'collect',lambda *args,**kwargs:calls.append(args))
    today=date(2026,10,19)
    source.collect_calendar('cpi',today)
    source.collect_calendar('employment',today)
    assert calls[0]==('cpi',today-timedelta(days=210),today+timedelta(days=40))
    assert calls[1]==('employment',today-timedelta(days=40),today+timedelta(days=40))
