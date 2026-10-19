"""Read-only US risk view: independent market facts and release vintages."""
from __future__ import annotations
from copy import deepcopy
from datetime import date
from decimal import Decimal
import math
from zoneinfo import ZoneInfo

from aegis.domain.macro_release import release_views, utc_time
from aegis.domain.macro_changes import movement
from aegis.domain.inflation_pace import inflation_pace
from aegis.domain.policy_release import policy_view

MACRO_ORDER = ['CPI', 'US10Y', 'US30Y', 'BRENT', 'US2Y', 'DXY']
MARKETS = {'SPX': {'quote': 'SPX', 'daily_floor': 1.},
           'NDX': {'quote': 'NDX', 'daily_floor': 1.5},
           'SOX': {'quote': 'SOXX', 'daily_floor': None}}


def _received(row, as_of):
    return utc_time(row['received_at']) <= as_of and (not row.get('first_seen_at') or utc_time(row['first_seen_at']) <= as_of)


def _macro_view(code, rows, as_of, expected_session, expected_daily_session):
    candidates = [deepcopy(x) for x in rows if x['metric'] == code and _received(x, as_of)
                  and date.fromisoformat(x['observation_date']) <= as_of.date()
                  and (not x.get('source_at') or utc_time(x['source_at']) <= as_of)]
    candidates = [x for x in candidates if math.isfinite(float(x['value']))]
    if not candidates:
        return {'code': code, 'latest': None, 'change': None, 'status': 'MISSING'}
    latest = max(candidates, key=lambda x: (x['observation_date'], utc_time(x['source_at']) if x.get('source_at') else utc_time(x['observation_date']+'T00:00:00+00:00'), utc_time(x['received_at'])))
    # Never subtract another instrument, source or frequency's baseline.
    history = sorted([x for x in candidates if x['source'] == latest['source']
                      and x['provider_identity'] == latest['provider_identity']
                      and x['frequency'] == latest['frequency']
                      and x['observation_date'] < latest['observation_date']],
                     key=lambda x: (x['observation_date'], utc_time(x['received_at'])))
    baseline = latest.get('baseline_value', latest.get('previous_close'))
    baseline_kind = latest.get('baseline_kind') or 'previous_close'
    if latest.get('previous_settlement') is not None:
        baseline = latest['previous_settlement']; baseline_kind = 'previous_settlement'
    if baseline is None and history:
        baseline = history[-1]['value']; baseline_kind = 'previous_source_observation'
    change = None
    published_change = latest.get('published_day_change_pp')
    if code in ('US2Y','US10Y','US30Y') and published_change is not None and math.isfinite(float(published_change)):
        change = {'value': float(Decimal(str(published_change))*100), 'unit': 'bp',
                  'baseline_kind': 'published_day_change', 'baseline': None}
    elif baseline is not None:
        a, b = Decimal(str(latest['value'])), Decimal(str(baseline))
        if code in ['US2Y', 'US10Y', 'US30Y']:
            value = float((a-b)*100); unit = 'bp'
        elif b > 0:
            value = float((a/b-1)*100); unit = 'percent'
        else:
            value = None; unit = 'percent'
        if value is not None:
            change = {'value': value, 'unit': unit, 'baseline_kind': baseline_kind,
                      'baseline': float(baseline)}
    delay = (latest.get('raw_payload') or {}).get('declared_delay_minutes')
    if type(delay) is int and delay >= 0:
        latest['declared_delay_minutes'] = delay
    target_session = expected_daily_session if latest['frequency'] == 'daily' else expected_session
    status = ('CURRENT_SESSION' if latest['observation_date'] == target_session else
              'AFTER_CASH_REFERENCE' if latest['frequency'] == 'quote' and latest['observation_date'] > target_session else
              'IN_PROGRESS_DAILY_REFERENCE' if latest['observation_date'] > target_session else 'OLDER_OBSERVATION')
    return {'code': code, 'latest': latest, 'change': change,'movement':movement(code,change), 'status': status, 'expected_observation_date': target_session}


def employment_view(views,as_of):
    views=[r for r in views if r['metric'] in ('NFP_PAYROLL_CHANGE_SA','UNEMPLOYMENT_RATE_SA')]
    past=[r for r in views if utc_time(r['scheduled_at'])<=as_of]
    confirmed=[r['scheduled_at'] for r in past if r['actual'] is not None]
    latest=max(confirmed or [r['scheduled_at'] for r in past],default=None)
    # Combined publications retain every month in history. The card shows the
    # newest reference month of each metric, independent of input order.
    current=[]
    for metric in ('NFP_PAYROLL_CHANGE_SA','UNEMPLOYMENT_RATE_SA'):
        rows=[r for r in past if r['scheduled_at']==latest and r['metric']==metric]
        if rows:current.append(max(rows,key=lambda r:r.get('reference_period') or ''))
    upcoming=sorted([r for r in views if utc_time(r['scheduled_at'])>as_of],key=lambda r:(r['scheduled_at'],r['metric']))
    return {'releases':current,'status':'AVAILABLE' if len(current)==2 and all(r['actual'] is not None for r in current) else 'PARTIAL' if current else 'MISSING',
            'upcoming':upcoming,'history':past}


def compose_overview(*, as_of, expected_session, release_journal, quotes,
                     daily_states, macro_observations, source_errors=None, expected_daily_session=None):
    """Compose independently usable facts; never infer a global NORMAL score.

    Quotes describe their own instruments and sessions; a newer ETF quote does
    not finalize the older cash-index daily state or advance its recovery.
    """
    as_of = utc_time(as_of)
    expected_daily_session = expected_daily_session or expected_session
    if date.fromisoformat(expected_session) > as_of.date():
        raise ValueError('Expected session cannot be in the future')
    releases = release_views(release_journal, as_of)
    employment=employment_view(releases,as_of)
    releases=[x for x in releases if x['metric'].startswith('CPI_')]
    past = [x for x in releases if utc_time(x['scheduled_at']) <= as_of]
    confirmed_times = [x['scheduled_at'] for x in past if x['actual'] is not None]
    selected_time = max(confirmed_times or [x['scheduled_at'] for x in past], default=None)
    # A due-but-unpublished event never erases the last actual CPI release.
    # Once any new actual arrives, show that event's own partial four-metric grid.
    current = {}
    for row in past:
        if row['scheduled_at'] != selected_time:continue
        old = current.get(row['metric'])
        if old is None or (row.get('reference_period') or '') > (old.get('reference_period') or ''):
            current[row['metric']] = row
    pending = [x for x in past if x['actual'] is None and x['scheduled_at'] >= selected_time] if selected_time else []
    upcoming = sorted([x for x in releases if utc_time(x['scheduled_at']) > as_of],
                      key=lambda x: (x['scheduled_at'], x['metric']))
    channels = []
    errors = deepcopy(source_errors or {})
    for asset, config in MARKETS.items():
        states = [deepcopy(x) for x in daily_states if x['asset'] == asset
                  and x['session'] <= expected_daily_session and _received(x, as_of)]
        daily = max(states, key=lambda x: (x['session'], utc_time(x['received_at']))) if states else None
        source_quote = quotes.get(config['quote'])
        quote = None
        try:
            if source_quote and _received(source_quote, as_of) and utc_time(source_quote['source_at']) <= as_of:
                if source_quote['symbol'] != config['quote']:
                    raise ValueError('Quote instrument differs from channel')
                quote = deepcopy(source_quote)
                value = float(quote['value'])
                prior = float(quote['previous_close']) if quote.get('previous_close') is not None else None
                if not math.isfinite(value) or value <= 0 or (prior is not None and (not math.isfinite(prior) or prior <= 0)):
                    raise ValueError('Invalid quote price/baseline')
                expected_unit = 'index_points' if config['quote'] == asset else 'usd_per_share'
                if quote.get('unit') != expected_unit:
                    raise ValueError('Quote unit differs from instrument')
                quote['value'] = value; quote['previous_close'] = prior
        except (ValueError, KeyError, TypeError) as exc:
            quote = None; errors['quote:'+asset] = str(exc)
        if quote:
            quote['change_pct'] = (quote['value']/quote['previous_close']-1)*100 if quote['previous_close'] is not None else None
            quote['source_session'] = utc_time(quote['source_at']).astimezone(
                ZoneInfo('America/New_York')).date().isoformat()
        floor = config['daily_floor']
        channel = {'asset': asset, 'daily_state': daily, 'quote': quote,
                   'quote_daily_floor': floor,
                   'quote_daily_pressure': bool(quote['change_pct'] <= -floor + 1e-12) if quote and floor and quote['change_pct'] is not None else None,
                   'quote_acute_pressure': bool(quote['change_pct'] <= -2*floor + 1e-12) if quote and floor and quote['change_pct'] is not None else None,
                   'quote_is_same_cash_index': config['quote'] == asset,
                   'has_current_session_quote': bool(quote and quote['source_session'] == expected_session)}
        # SOXX is an independently named ETF observation, never a fake SOX bar.
        channels.append(channel)
    periods = {x['reference_period'] for x in current.values()}
    release_times = {x['scheduled_at'] for x in current.values()}
    cpi_complete = (len(current) == 4 and all(x['actual'] is not None for x in current.values())
                    and len(periods) == 1 and None not in periods and len(release_times) == 1)
    macros = [{'code': 'CPI', 'releases': [current[k] for k in sorted(current)],
               'inflation_pace': inflation_pace(release_journal, current, as_of),
               'status': 'AVAILABLE' if cpi_complete else 'PARTIAL' if current else 'MISSING'}]
    macros += [_macro_view(code, macro_observations, as_of, expected_session, expected_daily_session) for code in MACRO_ORDER[1:]]
    coverage = {x['code']: (x['status'] == 'AVAILABLE' and not any(r['scheduled_at'] > selected_time for r in pending)) if x['code'] == 'CPI' else x['status'] in ('CURRENT_SESSION', 'AFTER_CASH_REFERENCE') for x in macros}
    pressure = [x['asset'] for x in channels if x['has_current_session_quote'] and x['quote_daily_pressure']]
    has_current = any(x['has_current_session_quote'] for x in channels)
    has_comparable = any(x['has_current_session_quote'] and x['quote_daily_pressure'] is not None for x in channels)
    scope = ('BROAD_INDEX_PRESSURE' if 'SPX' in pressure else 'TECH_INDEX_PRESSURE' if 'NDX' in pressure
             else 'NO_CURRENT_FLOOR_CROSSING' if has_comparable else 'NO_CURRENT_COMPARABLE_CASH_QUOTES' if has_current else 'NO_CURRENT_QUOTES')
    return {'mode': 'SHADOW_READ_ONLY', 'as_of': as_of.isoformat(), 'expected_session': expected_session,
            'market_channels': channels, 'macro_factors': macros, 'upcoming_releases': upcoming,
            'pending_releases': pending, 'cpi_release_history': past,
            'market_pressure_scope': scope, 'current_price_pressure_channels': pressure,
            'current_macro_coverage': coverage, 'all_six_macro_current': all(coverage.values()),
            'source_errors': errors, 'forecast_probabilities': None,
            'employment':employment, 'policy':policy_view(release_journal, as_of),
            'notification_policy': 'Retain OPEN/UPGRADE evidence; this composition sends no messages.'}
