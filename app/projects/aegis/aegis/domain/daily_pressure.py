"""Incremental, restartable implementation of the frozen R26 daily rule."""
from copy import deepcopy
from datetime import date
import hashlib
import json
import math

from aegis.domain.pressure_lifecycle import advance_daily
from aegis.domain.us_cash_calendar import is_cash_session, previous_cash_session

RULE_VERSION = 'R33_DAILY_R26_V1'
FLOORS = {'SPX': 1., 'NDX': 1.5, 'SOX': 3.}
VIX_Q95 = 2.39  # Frozen pre-2019 training value; no rolling/test-year refit.


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def vix_input(rows, prior_session):
    """Prior-session aligned change, with the registered three-day tolerance."""
    if not prior_session:
        return None
    prior = date.fromisoformat(prior_session)
    usable = [r for r in rows if r['observation_date'] <= prior_session]
    if len(usable) < 2 or (prior-date.fromisoformat(usable[-1]['observation_date'])).days > 3:
        return None
    a, b = usable[-2:]
    return {'change': float(b['value'])-float(a['value']),
            'observation_ids': [a['observation_id'], b['observation_id']],
            'source_session': b['observation_date']}


def advance(previous, bar, *, asset, vix=None, enforce_calendar=True):
    """Return JSON-safe checkpoint/events; callers supply only completed bars.

    Missing cash sessions never become quiet days. Caller must filter source
    versions by availability before this function. No source timestamp is
    invented for date-precision closes.
    """
    if asset not in FLOORS or bar['metric'] != asset or bar['frequency'] != 'daily' or bar['unit'] != 'index_points':
        raise ValueError('Daily cash-index identity required')
    session = bar['observation_date']
    day = date.fromisoformat(session)
    if day.isoformat() != session or (enforce_calendar and not is_cash_session(day)):
        raise ValueError('Expected cash session')
    if bar['source'] != 'fred' or bar['provider_identity'] != {'SPX':'SP500','NDX':'NASDAQ100','SOX':'NASDAQSOX'}[asset]:
        raise ValueError('Cannot mix daily index sources or identities')
    close = float(bar['value'])
    if not math.isfinite(close) or close <= 0:
        raise ValueError('Invalid daily close')
    state = deepcopy(previous) if previous else {
        'asset':asset, 'rule_version':RULE_VERSION, 'source':bar['source'],
        'provider_identity':bar['provider_identity'], 'session':None,
        'variance':None, 'return_count':0, 'cusum':0., 'recent_closes':[],
        'lifecycle':None, 'chain_hash':digest([]),
    }
    if state['rule_version'] != RULE_VERSION or state['asset'] != asset or state['provider_identity'] != bar['provider_identity']:
        raise ValueError('Changed rule or source requires explicit replay')
    refs = {'bar':bar['observation_id'], 'vix':vix}
    signature = digest(refs)
    if state['session']:
        if session == state['session']:
            if signature != state['input_signature']:
                raise ValueError('Revised inputs require explicit replay')
            return state, []
        if session < state['session']:
            raise ValueError('Out-of-order session requires explicit replay')
        if enforce_calendar and previous_cash_session(day).isoformat() != state['session']:
            raise ValueError('Missing cash session; recovery cannot advance')
    recent = state['recent_closes']
    prior_close = recent[-1]['value'] if recent else close
    ret = close/prior_close-1.
    sigma = math.sqrt(state['variance']) if state['return_count'] >= 60 else None
    cusum_before_reset = state['cusum']
    base = False
    if sigma is not None and sigma > 0:
        cusum_before_reset = max(0., state['cusum']-ret/sigma-.25)
        base = cusum_before_reset >= 2. or ret*100 <= -FLOORS[asset]
        state['cusum'] = 0. if base else cusum_before_reset
    elif sigma == 0.:
        # The reference z is negative infinity on a loss after a flat history.
        # Preserve its trigger without storing nonfinite JSON statistics.
        base = ret < 0
        cusum_before_reset = None if base else 0.
        state['cusum'] = 0.
    five = close/recent[-5]['value']-1. if len(recent) >= 5 else None
    addon = bool(asset == 'NDX' and vix and vix['change'] >= VIX_Q95-1e-12 and five is not None and five < 0)
    raw = bool(base or addon)
    lifecycle, events = advance_daily(state['lifecycle'], asset=asset, session=session,
        close=close, previous_close=prior_close, signal=raw,
        daily_trigger=FLOORS[asset], finalized=True)
    if recent:
        state['variance'] = ret*ret if state['variance'] is None else .94*state['variance']+.06*ret*ret
        state['return_count'] += 1
    state.update(session=session, lifecycle=lifecycle, prior_sigma=sigma,
        cusum_before_reset=cusum_before_reset, base_signal=base, vix_signal=addon,
        vix_input=vix, five_session_return_pct=five*100 if five is not None else None,
        warmup=state['return_count'] <= 60,
        recent_closes=(recent+[{'session':session,'value':close,'observation_id':bar['observation_id']}])[-6:],
        input_signature=signature, chain_hash=digest([state['chain_hash'], signature]))
    return state, events


def canonical_daily(rows, metric, *, completed_session, as_of, cash_only=True):
    """Select real source versions once, with independent publication clocks."""
    from aegis.domain.macro_release import utc_time
    at=utc_time(as_of)
    identity={'SPX':'SP500','NDX':'NASDAQ100','SOX':'NASDAQSOX','VIX':'VIX'}[metric]
    source='cboe' if metric == 'VIX' and any(r['metric']=='VIX' and r['source']=='cboe' and r['frequency']=='daily' and r['observation_date']<=completed_session and utc_time(r['received_at'])<=at and utc_time(r['first_seen_at'])<=at for r in rows) else 'fred'
    if metric == 'VIX' and source == 'fred':identity='VIXCLS'
    chosen={}
    for row in rows:
        if row['metric']!=metric or row['frequency']!='daily' or row['source']!=source or row['provider_identity']!=identity or row['unit']!='index_points':continue
        session=row['observation_date']
        if session>completed_session or utc_time(row['received_at'])>at or utc_time(row['first_seen_at'])>at:continue
        if row.get('source_at') is not None:raise ValueError('Daily source precision changed')
        if cash_only and not is_cash_session(date.fromisoformat(session)):continue
        old=chosen.get(session)
        if old is None or (utc_time(row['first_seen_at']),row['observation_id'])>(utc_time(old['first_seen_at']),old['observation_id']):chosen[session]=dict(row)
    return [chosen[s] for s in sorted(chosen)]
