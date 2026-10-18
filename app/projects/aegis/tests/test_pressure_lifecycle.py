from copy import deepcopy
import pytest
from aegis.domain.pressure_lifecycle import advance_daily


def step(state, day, price, prior, signal=True, **kwargs):
    return advance_daily(state, asset='SPX', session=day, close=price,
                         previous_close=prior, signal=signal,
                         daily_trigger=1., finalized=kwargs.pop('finalized', True), **kwargs)


def test_watch_upgrades_once_and_snapshots_stay_immutable():
    state, events = step(None, '2026-10-12', 99, 100)
    before = deepcopy(state)
    high, upgrades = step(state, '2026-10-13', 96, 99)
    later, again = step(high, '2026-10-14', 93, 96)
    assert state == before and state['level'] == 1
    assert [x['transition'] for x in upgrades] == ['UPGRADE']
    assert later['level'] == 2 and again == []
    assert events[0]['evidence']['low'] == 99
    assert upgrades[0]['evidence']['low'] == 96


def test_immediate_high_open_has_no_redundant_upgrade_at_exact_boundary():
    state, events = step(None, '2026-10-12', 98, 100)
    assert state['level'] == 2
    assert [x['transition'] for x in events] == ['OPEN']


def test_recovery_counts_completed_sessions_not_duplicate_polls():
    state, _ = step(None, '2026-10-12', 98, 100)
    state, _ = step(state, '2026-10-13', 99, 98, False)
    assert state['phase'] == 'RECOVERING' and state['level'] == 2
    same, events = step(state, '2026-10-13', 99, 98, False)
    assert same == state and not events and same['quiet_sessions'] == 1
    done, events = step(same, '2026-10-14', 99.1, 99, False)
    assert done['phase'] == 'INACTIVE'
    assert [x['transition'] for x in events] == ['RESOLVE']


def test_unfinished_cash_session_cannot_advance_recovery():
    state, _ = step(None, '2026-10-12', 98, 100)
    with pytest.raises(ValueError, match='finalized'):
        step(state, '2026-10-13', 99, 98, False, finalized=False)
    assert state['quiet_sessions'] == 0


def test_new_pressure_cancels_quiet_streak_and_recovery_needs_price_repair():
    state, _ = step(None, '2026-10-12', 98, 100)
    state, _ = step(state, '2026-10-13', 97, 98, False)
    state, _ = step(state, '2026-10-14', 96, 97)
    assert state['quiet_sessions'] == 0
    state, _ = step(state, '2026-10-15', 96.1, 96, False)
    state, _ = step(state, '2026-10-16', 96.2, 96.1, False)
    assert state['active'] and state['phase'] == 'RECOVERING'


def test_revision_and_old_session_require_explicit_replay():
    state, _ = step(None, '2026-10-13', 98, 100)
    with pytest.raises(ValueError, match='Revised'):
        step(state, '2026-10-13', 97, 100)
    with pytest.raises(ValueError, match='Out-of-order'):
        step(state, '2026-10-12', 97, 100)


def test_resolution_then_new_episode_can_upgrade_again():
    state, _ = step(None, '2026-10-12', 98, 100)
    state, _ = step(state, '2026-10-13', 99, 98, False)
    state, _ = step(state, '2026-10-14', 100, 99, False)
    state, events = step(state, '2026-10-15', 97, 100)
    assert state['level'] == 2 and events[0]['transition'] == 'OPEN'
    assert ':2026-10-15:' in events[0]['event_id']


def test_mixed_history_and_changed_rule_need_explicit_replay():
    state, _ = step(None, '2026-10-12', 98, 100)
    with pytest.raises(ValueError, match='Previous close'):
        step(state, '2026-10-13', 99, 97)
    with pytest.raises(ValueError, match='mix assets or rules'):
        step(state, '2026-10-13', 99, 98, rule_version='DIFFERENT')
