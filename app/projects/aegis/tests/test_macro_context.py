from copy import deepcopy
import pytest

from aegis.domain.macro_context import weekly_context

AT = '2026-10-24T05:00:00Z'


def row(value, day, *, metric='BRENT', source='eastmoney', identity='112.B00Y', frequency='quote'):
    return dict(metric=metric, source=source, provider_identity=identity, frequency=frequency,
        observation_date=day, source_at=day+'T20:00:00Z' if frequency=='quote' else None,
        first_seen_at=AT, received_at=AT, value=value,
        unit='percent' if metric.startswith('US') else 'index_points' if metric=='DXY' else 'usd_per_barrel',
        observation_id=day+source)


def context(latest, rows, **kwargs):
    return weekly_context(latest, rows, as_of=AT, session='2026-10-23', **kwargs)


def test_friday_to_current_week_compares_last_observed_quotes_not_sunday_or_last_five_rows():
    prior = row(109.95, '2026-10-16')
    old = deepcopy(prior); old.update(value=108., source_at='2026-10-16T18:00:00Z')
    sunday = row(107.75, '2026-10-18')
    result = context(row(117.38, '2026-10-23'), [sunday, prior, old])
    week = result['weekly']
    assert result['status']=='AVAILABLE'
    assert week['value']==pytest.approx(6.757617098681219)
    assert week['start_date']=='2026-10-16' and week['basis']=='LAST_OBSERVED_QUOTE'
    assert week['baseline_observation_id']==prior['observation_id']


def test_rates_use_bp_and_negative_or_zero_rates_remain_valid():
    baseline = row(-.1, '2026-10-16', metric='US2Y', identity='DGS2', frequency='daily')
    latest = row(.1, '2026-10-23', metric='US2Y', identity='DGS2', frequency='daily')
    assert context(latest, [baseline])['weekly']['value']==20
    assert context(latest, [baseline])['weekly']['unit']=='bp'


@pytest.mark.parametrize('change', [dict(source='fred'), dict(provider_identity='EIA_SPOT'),
    dict(frequency='daily', source_at=None), dict(unit='percent'), dict(value=0), dict(value=float('nan')),
    dict(received_at='2026-10-25T00:00:00Z'), dict(first_seen_at='2026-10-25T00:00:00Z'),
    dict(source_at='2026-10-25T00:00:00Z')])
def test_incomparable_or_unavailable_anchor_never_becomes_weekly_change(change):
    anchor = row(100, '2026-10-16'); anchor.update(change)
    assert context(row(110, '2026-10-23'), [anchor])['status']=='MISSING_BASELINE'


def test_holiday_thursday_anchor_is_explicit_but_a_week_old_anchor_is_rejected():
    latest = row(110, '2026-10-23')
    week = context(latest, [row(100, '2026-10-15')])['weekly']
    assert week['start_date']=='2026-10-15' and week['value']==10
    assert context(latest, [row(100, '2026-10-14')])['weekly'] is None


def test_incomplete_history_or_old_current_value_never_looks_like_zero_change():
    assert context(row(110, '2026-10-23'), [], complete=False)['status']=='INCOMPLETE_HISTORY'
    assert context(row(100, '2026-10-16'), [])['status']=='OLDER_OBSERVATION'
    assert context(row(0, '2026-10-23'), [])['status']=='INVALID_CURRENT'


def test_later_revision_is_not_available_to_an_earlier_asof():
    original = row(100, '2026-10-16')
    revised = deepcopy(original); revised.update(value=200, received_at='2026-10-25T00:00:00Z')
    assert context(row(110, '2026-10-23'), [original, revised])['weekly']['value']==10
