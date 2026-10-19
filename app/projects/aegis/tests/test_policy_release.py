from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from aegis.api.us_risk_routes import notice_payload
from aegis.domain.event_candidates import candidates
from aegis.domain.policy_release import policy_view, LOWER, UPPER

BASE = datetime(2026, 9, 16, 18, tzinfo=timezone.utc)


def pair(seconds=1, lower=3.75, upper=4., change=25.):
    action = 'HIKE' if change > 0 else 'CUT' if change < 0 else 'HOLD'
    raw = {'target_lower_percent': lower, 'target_upper_percent': upper, 'announced_change_bp': change,
           'action': action, 'announced_at': BASE.isoformat(),
           'provider_url': 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20260916a.htm'}
    return [{'observation_id': f'{metric}-{seconds}', 'event_key': metric, 'metric': metric, 'unit': 'percent',
             'source': 'federalreserve', 'scheduled_at': BASE.isoformat(),
             'first_seen_at': (BASE + timedelta(seconds=seconds)).isoformat(),
             'received_at': (BASE + timedelta(seconds=seconds + .1)).isoformat(),
             'actual': value, 'previous': value - change / 100, 'consensus': None, 'reference_period': None,
             'raw_payload': {'source_row': deepcopy(raw)}} for metric, value in ((LOWER, lower), (UPPER, upper))]


@pytest.mark.parametrize('change,action', [(25., 'HIKE'), (-25., 'CUT'), (0., 'HOLD')])
def test_each_formal_decision_creates_one_candidate_without_a_stock_floor(change, action):
    rows = pair(change=change)
    view = policy_view(rows, BASE + timedelta(minutes=1))
    assert view['status'] == 'AVAILABLE' and view['latest']['action'] == action
    assert view['latest']['target_lower_percent'] == 3.75
    selected = candidates([], rows, BASE + timedelta(minutes=1))
    assert len(selected) == 1 and selected[0]['kind'] == 'POLICY_ACTUAL'
    assert selected[0]['observation_id'] == rows[1]['observation_id']


def test_asof_does_not_submit_a_pair_until_both_receipts_are_available():
    rows = pair()
    rows[0]['received_at'] = (BASE + timedelta(seconds=3)).isoformat()
    assert policy_view(rows, BASE + timedelta(seconds=2))['status'] == 'PARTIAL'
    assert not candidates([], rows, BASE + timedelta(seconds=2))
    assert len(candidates([], rows, BASE + timedelta(seconds=4))) == 1


def test_history_import_is_displayed_but_does_not_broadcast_an_old_statement():
    rows = pair(seconds=86400 * 30)
    as_of = BASE + timedelta(days=31)
    assert policy_view(rows, as_of)['latest']['announced_at'] == BASE.isoformat()
    assert not candidates([], rows, as_of)


def test_range_revision_never_combines_new_lower_with_older_upper():
    original, revision = pair(), pair(seconds=10, lower=3.5, upper=3.75, change=0)
    view = policy_view(original + revision[:1], BASE + timedelta(seconds=11))
    assert view['status'] == 'PARTIAL' and view['latest']['target_lower_percent'] == 3.5
    assert view['latest']['target_upper_percent'] is None
    assert not candidates([], original + revision[:1], BASE + timedelta(seconds=11))
    view = policy_view(original + revision, BASE + timedelta(seconds=11))
    assert view['status'] == 'AVAILABLE' and view['latest']['revision_count'] == 1
    assert candidates([], original + revision, BASE + timedelta(seconds=11))[0]['observation_id'] == revision[1]['observation_id']


def test_zero_lower_and_unchanged_rate_stay_visible():
    result = policy_view(pair(lower=0, upper=.25, change=0), BASE + timedelta(minutes=1))
    assert result['latest']['target_lower_percent'] == 0
    assert result['latest']['announced_change_bp'] == 0


def test_revision_count_retains_a_reversion_and_deduplicates_the_paired_rows():
    original = pair()
    revised = pair(seconds=10, lower=3.5, upper=3.75, change=0)
    restored = pair(seconds=20)
    rows = original + revised + restored
    result = policy_view(rows + deepcopy(rows), BASE + timedelta(seconds=30))
    assert result['latest']['revision_count'] == 2
    assert result['latest']['target_lower_percent'] == 3.75
    assert policy_view(rows, BASE + timedelta(seconds=15))['latest']['revision_count'] == 1


def test_policy_notices_require_independent_client_opt_in():
    payload = {'notices': [{'kind': kind} for kind in ('CPI_RELEASE', 'MACRO_CHANGE', 'ECON_RELEASE', 'POLICY_RELEASE', 'POLICY_UPDATE')]}
    original = deepcopy(payload)
    assert [r['kind'] for r in notice_payload(payload, True)['notices']] == ['CPI_RELEASE', 'MACRO_CHANGE', 'ECON_RELEASE']
    assert notice_payload(payload, True, True)['notices'] == payload['notices']
    assert [r['kind'] for r in notice_payload(payload, False, True)['notices']] == ['CPI_RELEASE', 'POLICY_RELEASE', 'POLICY_UPDATE']
    assert payload == original
