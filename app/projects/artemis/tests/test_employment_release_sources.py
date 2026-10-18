from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace
import pytest
import requests
from artemis.services import cpi_release_sources as common
from artemis.services import employment_release_sources as source
from artemis.services.employment_release_sources import employment_baidu_rows, source_number

CAPTURE = datetime(2026, 10, 18, 14, 42, tzinfo=timezone.utc)


def row(title='美国9月非农就业人口变动季调后(万)', **updates):
    return {'title': title, 'date': '2026-10-02', 'time': '20:30', 'region': '美国',
            'pubVal': '2.9', 'indicateVal': '9', 'formerVal': '13.3', **updates}


def calendar(*rows):
    return {'ResultCode': 0, 'Result': {'calendarInfo': [
        {'date': rows[0]['date'] if rows else '2026-10-02', 'list': list(rows), 'total': len(rows)}]}}


def test_live_source_scale_clock_previous_and_raw_values_are_preserved():
    raw = row()
    parsed = employment_baidu_rows(calendar(raw), CAPTURE)[0]
    assert parsed['metric'] == 'NFP_PAYROLL_CHANGE_SA' and parsed['unit'] == 'thousand_persons'
    assert (parsed['actual'], parsed['consensus'], parsed['previous']) == (29, 90, 133)
    assert parsed['scheduled_at'] == '2026-10-02T12:30:00+00:00'
    assert parsed['first_seen_at'] == CAPTURE.isoformat()
    assert parsed['source_actual_updated_at'] is None and 'received_at' not in parsed
    assert parsed['reference_period'] == '2026-09'
    assert parsed['raw_payload']['source_row']['pubVal'] == '2.9'
    assert raw == row()


def test_unemployment_is_percent_not_multiplied_by_ten():
    parsed = employment_baidu_rows(calendar(row('美国9月失业率(%)', pubVal='4.2', indicateVal='4.1', formerVal='4.1')), CAPTURE)[0]
    assert parsed['metric'] == 'UNEMPLOYMENT_RATE_SA'
    assert parsed['unit'] == 'percent' and parsed['actual'] == 4.2


def test_private_nonfarm_u6_and_foreign_series_do_not_become_total_payroll():
    payload = calendar(row('美国9月私营企业非农就业人数变动(万)'), row('美国9月U6失业率(%)'),
                       row('美国9月非农就业人口变动季调后(%)'), row(region='加拿大'))
    assert employment_baidu_rows(payload, CAPTURE) == []


def test_zero_negative_and_unpublished_values_are_not_confused():
    parsed = employment_baidu_rows(calendar(row(pubVal='0', indicateVal='未公布', formerVal='-3.2')), CAPTURE)[0]
    assert parsed['actual'] == 0 and parsed['consensus'] is None and parsed['previous'] == -32


def test_year_boundary_and_winter_clock():
    parsed = employment_baidu_rows(calendar(row('美国12月非农就业人口变动季调后(万)', date='2027-01-08', time='21:30')), CAPTURE)[0]
    assert parsed['reference_period'] == '2026-12'
    assert parsed['scheduled_at'] == '2027-01-08T13:30:00+00:00'


@pytest.mark.parametrize('bad', ['NaN', 'Infinity', '29K'])
def test_invalid_values_are_not_silently_relabelled_as_ten_thousand_people(bad):
    with pytest.raises(ValueError):
        source_number(bad)


def test_one_bad_observation_does_not_drop_the_other_macro_release():
    errors = []
    parsed = employment_baidu_rows(calendar(row(pubVal='NaN'), row('美国9月失业率(%)', pubVal='4.2')), CAPTURE, record_errors=errors)
    assert len(parsed) == 1 and parsed[0]['metric'] == 'UNEMPLOYMENT_RATE_SA'
    assert len(errors) == 1


def test_retrospective_forecast_is_not_claimed_to_have_been_archived_before_release():
    parsed = employment_baidu_rows(calendar(row()), CAPTURE)[0]
    assert parsed['first_seen_at'] > parsed['scheduled_at']
    assert 'pre_release_consensus' not in parsed and 'surprise' not in parsed


class Response:
    def __init__(self, body, status=200):
        self.body, self.status_code, self.headers = body, status, {}
        self.content = json.dumps(body, ensure_ascii=False).encode()

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError('HTTP ' + str(self.status_code))


def test_weekly_payroll_units_negative_zero_and_actual_absence():
    records = source.employment_weekly_rows([
        {'country': 'USD', 'title': 'Non-Farm Employment Change', 'date': '2026-11-06T08:30:00-05:00',
         'forecast': '-0.125M', 'previous': '0', 'actual': '999K'},
        {'country': 'USD', 'title': 'Unemployment Rate', 'date': '2026-11-06T08:30:00-05:00',
         'forecast': '4.2%', 'previous': '4.1%'},
        {'country': 'CAD', 'title': 'Non-Farm Employment Change', 'date': CAPTURE.isoformat()},
        {'country': 'USD', 'title': 'ADP Non-Farm Employment Change', 'date': CAPTURE.isoformat()},
    ], CAPTURE)
    assert len(records) == 2
    assert records[0]['consensus'] == -125 and records[0]['previous'] == 0
    assert records[0]['scheduled_at'] == '2026-11-06T13:30:00+00:00'
    assert records[0]['unit'] == 'thousand_persons'
    assert records[1]['consensus'] == 4.2 and records[1]['unit'] == 'percent'
    assert all(r['actual'] is None and r['reference_period'] is None for r in records)
    assert source.weekly_payroll_number('29K') == 29
    with pytest.raises(ValueError):
        source.weekly_payroll_number('29')


def test_shared_http_pagination_keeps_employment_on_second_page_and_ignores_cpi():
    calls = []
    def get(url, params, **kwargs):
        calls.append(params['pn'])
        selected = row('美国9月CPI年率未季调(%)') if params['pn'] == '0' else row()
        return Response({'ResultCode': 0, 'Result': {'calendarInfo': [
            {'date': '2026-10-02', 'list': [selected], 'total': 2}]}})
    rows, stats = source.collect(date(2026, 10, 2), date(2026, 10, 2), include_weekly=False,
                                 get=get, clock=lambda: CAPTURE)
    assert calls == ['0', '1'] and len(rows) == 1 and stats['baidu_complete']
    assert rows[0]['actual'] == 29 and stats['pages'][1]['employment_records'] == 1


def test_calendar_discovers_last_and_next_jobs_without_inventing_midnight_times():
    fetched = []
    def get(url, params, **kwargs):
        if url == common.WEEKLY_URL:
            return Response([])
        if url == common.DATE_URL:
            assert 'EMG00152118' in params['filter']
            return Response({'result': {'data': [
                {'COUNTRY': '美国', 'INDICATOR_ID': source.DATE_INDICATOR, 'PUBLISH_DATE': '2026-10-02 00:00:00'},
                {'COUNTRY': '美国', 'INDICATOR_ID': source.DATE_INDICATOR, 'PUBLISH_DATE': '2026-11-06 00:00:00'}]}})
        assert params['start_date'] == params['end_date']
        fetched.append(params['start_date'])
        future = params['start_date'] == '2026-11-06'
        fields = {'date': params['start_date'], 'time': '21:30' if future else '20:30'}
        records = [row('美国10月非农就业人口变动季调后(万)' if future else '美国9月非农就业人口变动季调后(万)', **fields),
                   row('美国10月失业率(%)' if future else '美国9月失业率(%)', pubVal='未公布' if future else '4.2', **fields)]
        if future:
            records[0]['pubVal'] = '未公布'
        return Response(calendar(*records))
    rows, stats = source.collect_calendar(date(2026, 10, 19), get=get, clock=lambda: CAPTURE)
    assert fetched == ['2026-10-02', '2026-11-06'] and len(rows) == 4
    assert not stats['source_errors'] and stats['baidu_complete']
    assert {r['scheduled_at'] for r in rows} == {'2026-10-02T12:30:00+00:00', '2026-11-06T13:30:00+00:00'}
    assert all(h['precision'] == 'date_only' for h in stats['date_hints'])
    assert all(r['first_seen_at'] == CAPTURE.isoformat() for r in rows)


def test_date_discovery_outage_does_not_drop_weekly_consensus_or_baidu_actual():
    def get(url, params, **kwargs):
        if url == common.DATE_URL:
            raise requests.ConnectionError('temporary disconnect')
        if url == common.WEEKLY_URL:
            return Response([{'country': 'USD', 'title': 'Non-Farm Employment Change',
                              'date': '2026-10-02T08:30:00-04:00', 'forecast': '90K', 'previous': '133K'}])
        return Response(calendar(row(), row('美国9月失业率(%)', pubVal='4.2')))
    rows, stats = source.collect_calendar(date(2026, 10, 19), get=get, clock=lambda: CAPTURE)
    assert {r['source'] for r in rows} == {'forexfactory', 'baidu'}
    assert stats['source_errors']['eastmoney_dates'] and stats['baidu_complete']
    assert next(r for r in rows if r['source'] == 'baidu' and r['metric'] == 'NFP_PAYROLL_CHANGE_SA')['actual'] == 29


@pytest.mark.parametrize('planned,now,active', [
    ('2026-10-02T12:30:00Z', '2026-10-02T12:00:00Z', True),
    ('2026-10-02T12:30:00Z', '2026-10-02T11:59:59Z', False),
    ('2026-11-06T13:30:00Z', '2026-11-06T13:29:00Z', True),
    ('2026-11-06T13:30:00Z', '2026-11-06T15:30:01Z', False),
])
def test_employment_window_respects_family_pagination_and_dst(monkeypatch, planned, now, active):
    from artemis.engines.task_engine.download import cpi_release, employment_release
    fetched, queries, skipped = [], [], []
    class Client:
        def get(self, path, params):
            queries.append(dict(params))
            if len(queries) == 1:
                return Response({'data': [{'metric': 'CPI_CORE_MOM_SA', 'scheduled_at': now}],
                                 'has_more': True, 'as_of': now, 'next_offset': 1})
            assert params['as_of'] == now and params['offset'] == 1
            return Response({'data': [{'metric': 'NFP_PAYROLL_CHANGE_SA', 'scheduled_at': planned},
                                      {'metric': 'UNEMPLOYMENT_RATE_SA', 'scheduled_at': planned}], 'has_more': False})
    ctx = SimpleNamespace(params={'scope': 'window'}, stats={},
                          dept_http={cpi_release.DeptServices.PHOENIXA: Client()}, skip=skipped.append)
    monkeypatch.setattr(cpi_release, 'utc_now', lambda: common.timestamp(now))
    monkeypatch.setattr(employment_release.source, 'collect', lambda family, day, end, **kw:
                        (fetched.append((day, kw)) or [], {'source_errors': {}}))
    employment_release.EmploymentReleaseRefresh().execute(ctx)
    assert len(queries) == 2 and bool(fetched) == active and bool(skipped) != active
    if active:
        assert len(fetched) == 1 and fetched[0][1]['fast'] and not fetched[0][1]['include_weekly']


def test_cpi_window_ignores_employment_release(monkeypatch):
    from artemis.engines.task_engine.download import cpi_release
    class Client:
        def get(self, path, params):
            return Response({'data': [{'metric': 'NFP_PAYROLL_CHANGE_SA', 'scheduled_at': CAPTURE.isoformat()}], 'has_more': False})
    skipped = []
    ctx = SimpleNamespace(params={'scope': 'window'}, stats={}, skip=skipped.append,
                          dept_http={cpi_release.DeptServices.PHOENIXA: Client()})
    monkeypatch.setattr(cpi_release, 'utc_now', lambda: CAPTURE)
    monkeypatch.setattr(cpi_release.source, 'collect', lambda *args, **kw: pytest.fail('CPI fetched on jobs schedule'))
    assert cpi_release.CPIReleaseRefresh().execute(ctx) == [] and skipped


def test_employment_sink_and_reload_preserve_shared_capture_state():
    from artemis.consts import DeptServices, TaskCode
    from artemis.core.task_registry import registry
    from artemis.engines.task_engine.download import employment_release
    shared = employment_release.SOURCE_STATE
    resolved = registry.get_task(TaskCode.EMPLOYMENT_RELEASE_REFRESH)
    assert resolved.__name__ == 'EmploymentReleaseRefresh' and employment_release.SOURCE_STATE is shared
    captured = employment_baidu_rows(calendar(row()), CAPTURE)
    posted = []
    class Client:
        def post(self, path, body):
            posted.append((path, body))
            return Response({'inserted': 1})
    ctx = SimpleNamespace(stats={}, dept_http={DeptServices.PHOENIXA: Client()})
    resolved().sink(ctx, captured)
    assert posted[0][0] == '/api/v2/macro-risk/releases/upsert'
    assert posted[0][1][0]['actual'] == 29 and posted[0][1][0]['first_seen_at'] == CAPTURE.isoformat()
    assert ctx.stats['inserted_count'] == 1
