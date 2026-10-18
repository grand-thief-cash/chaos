"""Completed-session pressure lifecycle; intraday polls cannot advance recovery."""
from __future__ import annotations

from copy import deepcopy
from datetime import date
import hashlib
import json
import math


def _positive(value):
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError('Expected a finite positive price or threshold')
    return value


def advance_daily(previous, *, asset, session, close, previous_close, signal,
                  daily_trigger, finalized, rule_version='R26_HYBRID_HALF'):
    """Return a new snapshot and transition events; never mutate prior snapshots.

    The caller supplies consecutive available finalized cash-session closes and
    the independently calculated causal raw signal. Missing sessions do not
    become artificial quiet days. Revisions require explicit replay, not a
    second application of the same trading session.
    """
    if finalized is not True:
        raise ValueError('Recovery requires a finalized cash session')
    if date.fromisoformat(session).isoformat() != session:
        raise ValueError('Expected an ISO cash-session date')
    if type(signal) is not bool:
        raise ValueError('An explicit boolean raw signal is required')
    close = _positive(close)
    previous_close = _positive(previous_close)
    daily_trigger = _positive(daily_trigger)
    sample = dict(asset=asset, session=session, close=close,
                  previous_close=previous_close, signal=signal,
                  daily_trigger=daily_trigger, rule_version=rule_version)
    signature = hashlib.sha256(json.dumps(sample, sort_keys=True).encode()).hexdigest()
    state = deepcopy(previous) if previous else {
        'asset': asset, 'rule_version': rule_version, 'daily_trigger': daily_trigger,
        'last_session': None,
        'active': False, 'level': 0, 'phase': 'INACTIVE', 'episode_id': None,
        'anchor': None, 'low': None, 'quiet_sessions': 0,
    }
    if (state['asset'] != asset or state['rule_version'] != rule_version
            or state['daily_trigger'] != daily_trigger):
        raise ValueError('Cannot mix assets or rules in one lifecycle')
    if state['last_session']:
        if session < state['last_session']:
            raise ValueError('Out-of-order session requires explicit replay')
        if session == state['last_session']:
            if signature != state['input_signature']:
                raise ValueError('Revised session requires explicit replay')
            return state, []
        if previous_close != state['close']:
            raise ValueError('Previous close differs from the processed session; explicit replay required')

    opened = upgraded = resolved = False
    old_low = state['low']
    if not state['active'] and signal:
        state.update(active=True, level=1, anchor=previous_close, low=close,
                     quiet_sessions=0, episode_id=f'{asset}:{session}:{rule_version}')
        opened = True
    elif state['active']:
        state['low'] = min(state['low'], close)
        state['quiet_sessions'] = 0 if signal else state['quiet_sessions'] + 1
        recovered = state['low'] + .5 * max(0., state['anchor'] - state['low'])
        if state['quiet_sessions'] >= 2 and close >= recovered:
            state.update(active=False, level=0, quiet_sessions=0)
            resolved = True

    daily_return_pct = (close / previous_close - 1.) * 100.
    acute_shock = daily_return_pct <= -2. * daily_trigger + 1e-12
    if state['active']:
        if acute_shock and state['level'] < 2:
            state['level'] = 2
            upgraded = not opened
        new_low = old_low is None or close <= old_low
        state['phase'] = 'PRESSURE' if signal or new_low else 'RECOVERING'
    else:
        state['phase'] = 'INACTIVE'
    state.update(last_session=session, input_signature=signature,
                 close=close, daily_return_pct=daily_return_pct,
                 raw=signal, acute_shock=acute_shock)
    events = []
    for kind, occurred in [('OPEN', opened), ('UPGRADE', upgraded), ('RESOLVE', resolved)]:
        if occurred:
            events.append({
                'event_id': f"{state['episode_id']}:{kind}",
                'evaluation_id': f'DAILY_CLOSE:{session}',
                'asset': asset, 'source_session': session, 'transition': kind,
                'rule_version': rule_version, 'evidence': deepcopy(state),
            })
    return state, events
