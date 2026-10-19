from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json

import pytest
import requests

from artemis.services import fed_policy_sources as source
from artemis.services.cpi_release_sources import CaptureState

NOW = datetime(2026, 10, 19, 12, tzinfo=timezone.utc)
URL = 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20260916a.htm'
HTML = '''<div id="article"><h3 class="title">Federal Reserve issues FOMC statement</h3>
<p class="article__time">September 16, 2026</p><p class="releaseTime">For release at 2:00 p.m. EDT</p>
<p>The Committee decided to raise the target range for the federal funds rate by 1/4 percentage point
to 3-3/4<strong> </strong>to 4 percent.</p></div>'''


def feed():
    # Newest feed item is a minute publication; statements are intentionally unordered.
    return ('<rss><channel><item><title>Minutes of the Federal Open Market Committee</title></item>'
            '<item><title>Federal Reserve issues FOMC statement</title><link>' + URL + '</link>'
            '<pubDate>Wed, 16 Sep 2026 18:00:00 GMT</pubDate></item>'
            '<item><title>Federal Reserve issues FOMC statement</title><link>' + URL.replace('20260916', '20260729') + '</link>'
            '<pubDate>Wed, 29 Jul 2026 18:00:00 GMT</pubDate></item></channel></rss>')


class Response:
    headers = {'Date': 'Mon, 19 Oct 2026 12:00:00 GMT'}
    def __init__(self, body='', status=200):
        self.content = body.encode()
        self.status_code = status
    def raise_for_status(self):
        if self.status_code != 200:
            raise requests.HTTPError('source unavailable', response=self)


def test_paired_bounds_preserve_formal_publication_receipt_units_and_raw_evidence():
    rows = source.policy_rows(HTML, NOW, URL, '2026-09-16T18:00:00+00:00', {'response_sha256': 'wire-hash'})
    assert [r['metric'] for r in rows] == list(source.POLICY_METRICS)
    assert [r['actual'] for r in rows] == [3.75, 4]
    assert [r['previous'] for r in rows] == [3.5, 3.75]
    assert all(r['unit'] == 'percent' and r['source'] == 'federalreserve' for r in rows)
    assert all(r['scheduled_at'] == r['source_actual_updated_at'] == '2026-09-16T18:00:00+00:00' for r in rows)
    assert all(r['first_seen_at'] == NOW.isoformat() and r['consensus'] is None and r['reference_period'] is None for r in rows)
    assert rows[0]['raw_payload']['response_sha256'] == 'wire-hash'
    assert rows[0]['raw_payload']['source_row'] == rows[1]['raw_payload']['source_row']


@pytest.mark.parametrize('verb,amount,expected', [('maintain', 0, 'HOLD'), ('lower', -25, 'CUT'), ('raise', 25, 'HIKE')])
def test_all_official_decisions_include_hold_and_bidirectional_adjustment(verb, amount, expected):
    phrase = ('maintain the target range for the federal funds rate at' if not amount else
              verb + ' the target range for the federal funds rate by 1/4 percentage point to')
    body = HTML.replace('raise the target range for the federal funds rate by 1/4 percentage point\nto', phrase)
    row = source.policy_rows(body, NOW, URL, '2026-09-16T18:00:00+00:00')[0]
    assert row['raw_payload']['source_row']['action'] == expected
    assert row['raw_payload']['source_row']['announced_change_bp'] == amount
    assert row['previous'] == 3.75 - amount / 100


def test_collector_chooses_latest_formal_statement_and_refreshes_on_the_next_minute():
    calls = []
    def get(url, **kwargs):
        calls.append(url)
        return Response(feed() if url == source.FEED else HTML)
    state = CaptureState()
    first, stats = source.collect(state=state, get=get, clock=lambda: NOW)
    second, _ = source.collect(state=state, get=get, clock=lambda: NOW + timedelta(seconds=60))
    assert calls == [source.FEED, URL, source.FEED, URL]
    assert not stats['source_errors'] and len(first) == len(second) == 2
    assert first[0]['first_seen_at'] != second[0]['first_seen_at']
    assert first[0]['scheduled_at'] == second[0]['scheduled_at']


@pytest.mark.parametrize('denied', [source.FEED, URL])
def test_permission_denial_stops_the_publisher_without_inventing_policy_values(denied):
    calls = []
    def get(url, **kwargs):
        calls.append(url)
        return Response(feed() if url == source.FEED else HTML, 403 if url == denied else 200)
    state = CaptureState()
    for i in range(2):
        rows, stats = source.collect(state=state, get=get, clock=lambda: NOW + timedelta(seconds=i * 60))
        assert not rows and stats['source_errors']['federalreserve']
    assert calls.count(denied) == 1


@pytest.mark.parametrize('body,rss', [(HTML.replace('EDT', 'EST'), '2026-09-16T18:00:00+00:00'),
    (HTML, '2026-09-16T19:00:00+00:00'),
    (HTML.replace('Federal Reserve issues FOMC statement', 'Minutes'), '2026-09-16T18:00:00+00:00')])
def test_wrong_clock_or_document_does_not_become_a_current_decision(body, rss):
    with pytest.raises(ValueError):
        source.policy_rows(body, NOW, URL, rss)


def test_task_uses_registered_latest_scope_and_posts_both_bounds_in_one_sink_batch(monkeypatch):
    from artemis.engines.task_engine.download import fed_policy as worker
    from artemis.consts import DeptServices, TaskCode
    from artemis.core.task_registry import registry
    rows = source.policy_rows(HTML, NOW, URL, '2026-09-16T18:00:00+00:00')
    monkeypatch.setattr(worker.source, 'collect', lambda **kwargs: (rows, {'source_errors': {}, 'capture_count': 2}))
    calls = []
    class Client:
        def post(self, path, body):
            calls.append((path, body))
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {'inserted': 2})
    context = SimpleNamespace(params={'scope': 'latest'}, stats={}, dept_http={DeptServices.PHOENIXA: Client()})
    task = registry.get_task(TaskCode.FOMC_RELEASE_REFRESH)()
    result = task.execute(context)
    task.sink(context, result)
    assert calls == [('/api/v2/macro-risk/releases/upsert', rows)]
    assert context.stats['inserted_count'] == 2
    with pytest.raises(ValueError):
        task.execute(SimpleNamespace(params={'scope': 'window'}))
