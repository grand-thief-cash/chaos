import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import fetch_cpi_calendar_research as calendar


class Response:
    def __init__(self, payload, status=200):
        self.status_code = status
        self.content = json.dumps(payload).encode()
        self.headers = {'retry-after': '60'}
        self.payload = payload

    def raise_for_status(self):
        if self.status_code != 200:
            raise calendar.requests.HTTPError(str(self.status_code))

    def json(self):
        return self.payload


def body(rows, total=3, more='1'):
    return {'ResultCode': 0, 'Result': {'calendarInfo': [
        {'date': '2026-11-10', 'total': total, 'hasMore': more, 'list': rows}]}}


def test_pagination_uses_page_number_and_keeps_last_page(monkeypatch, tmp_path):
    calls = []
    responses = [Response(body([{'title': 'a'}, {'title': 'b'}])),
                 Response(body([{'region': '美国', 'title': '美国10月CPI年率未季调(%)'}], more=''))]

    def get(url, params, timeout):
        calls.append(params['pn'])
        return responses[len(calls) - 1]

    monkeypatch.setattr(calendar.requests, 'get', get)
    output = tmp_path / 'capture'
    calendar.fetch(['2026-11-10'], output)
    result = json.loads((output / 'manifest.json').read_text())['2026-11-10']
    assert calls == ['0', '1']
    assert result['complete'] and result['rows'] == 3
    assert result['cpi_rows'][0]['title'] == '美国10月CPI年率未季调(%)'


def test_repeated_page_stops_without_inflating_coverage(monkeypatch, tmp_path):
    calls = []

    def get(url, params, timeout):
        calls.append(params['pn'])
        return Response(body([{'title': 'a'}], total=5))

    monkeypatch.setattr(calendar.requests, 'get', get)
    output = tmp_path / 'capture'
    calendar.fetch(['2026-11-10'], output)
    result = json.loads((output / 'manifest.json').read_text())['2026-11-10']
    assert calls == ['0', '1'] and result['rows'] == 1
    assert not result['complete'] and 'Repeated page' in result['pages'][-1]['error']


def test_rate_rejection_stops_remaining_dates(monkeypatch, tmp_path):
    calls = []

    def get(url, params, timeout):
        calls.append(params['start_date'])
        return Response({}, 429)

    monkeypatch.setattr(calendar.requests, 'get', get)
    output = tmp_path / 'capture'
    calendar.fetch(['2026-11-10', '2026-12-10'], output)
    result = json.loads((output / 'manifest.json').read_text())
    assert len(calls) == 1 and not result['2026-11-10']['complete']
    assert result['2026-11-10']['pages'][0]['retry_after'] == '60'
    assert 'stopped' in result['2026-12-10']['error']
