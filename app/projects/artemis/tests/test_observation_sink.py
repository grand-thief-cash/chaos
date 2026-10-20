import pytest
from artemis.services.observation_sink import ObservationSink


class Client:
    def __init__(self):
        self.calls = []
        self.fail = False
    def post(self, path, rows):
        self.calls.append(rows)
        return self
    def raise_for_status(self):
        if self.fail:
            raise RuntimeError('unavailable')
    def json(self):
        return {'inserted': len(self.calls[-1])}


def test_unchanged_capture_is_suppressed_but_revision_and_clock_are_written():
    sink, client = ObservationSink(), Client()
    row = {'value': 7, 'first_seen_at': 'first', 'source_time': '10:00',
        'raw_payload': {'source_row': {'price': 7}, 'fetched_at': 'first'}}
    assert sink.write(client, '/quotes', [row, row]) == (1, 1)
    row = {**row, 'first_seen_at': 'second', 'raw_payload': {**row['raw_payload'], 'fetched_at': 'second'}}
    assert sink.write(client, '/quotes', [row]) == (0, 0)
    assert sink.write(client, '/quotes', [{**row, 'value': 8}]) == (1, 1)
    assert sink.write(client, '/quotes', [{**row, 'source_time': '10:05'}]) == (1, 1)
    assert sink.write(client, '/other', [row]) == (1, 1)


def test_failure_is_retried_and_cache_is_bounded():
    sink, client = ObservationSink(capacity=2), Client()
    client.fail = True
    with pytest.raises(RuntimeError):
        sink.write(client, '/quotes', [{'value': 1}])
    assert not sink.known
    client.fail = False
    assert sink.write(client, '/quotes', [{'value': 1}]) == (1, 1)
    sink.write(client, '/quotes', [{'value': 2}, {'value': 3}])
    assert len(sink.known) == 2
    assert sink.write(client, '/quotes', [{'value': 1}]) == (1, 1)


def test_fomc_capture_time_does_not_resubmit_an_unchanged_official_decision():
    sink, client = ObservationSink(), Client()
    row = {'metric': 'FED_POLICY_TARGET_UPPER', 'actual': 4,
        'raw_payload': {'source_row': {'first_captured_at': 'first', 'announced_at': 'fixed', 'decoded_text_sha256': 'statement-v1'}}}
    assert sink.write(client, '/release', [row]) == (1, 1)
    second = {**row, 'raw_payload': {'source_row': {**row['raw_payload']['source_row'], 'first_captured_at': 'second'}}}
    assert sink.write(client, '/release', [second]) == (0, 0)
    revised = {**row, 'raw_payload': {'source_row': {**row['raw_payload']['source_row'], 'decoded_text_sha256': 'statement-v2'}}}
    assert sink.write(client, '/release', [revised]) == (1, 1)
