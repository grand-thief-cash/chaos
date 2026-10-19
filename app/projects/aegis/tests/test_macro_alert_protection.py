from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from experiment_macro_alert_protection import macro_arrivals, desired_weights, MAIN, NO_OIL
from experiment_risk_budget import simulate
from aegis.research.protection_policy import comparison


def calendar(n=15):
    return pd.bdate_range('2026-01-05', periods=n)


def test_negative_and_zero_yields_use_bp_and_respect_assumed_availability():
    dates = calendar()
    values = pd.Series([-.1, 0, -.2], index=dates[:3])
    events, available, rows = macro_arrivals(values, dates, 1, {'unit': 'bp', 'low': 10, 'high': 20})
    assert [row['change'] for row in rows] == [None, 10., -20.]
    assert [row['level'] for row in rows] == [None, 1, 2]
    assert events.index[events].tolist() == dates[2:4].tolist()
    assert available.index[available].tolist() == dates[1:4].tolist()


def test_long_gap_is_not_a_daily_shock_and_future_history_cannot_create_prior_alerts():
    dates = calendar(25)
    values = pd.Series([4., 4.1, 5.], index=[dates[0], dates[1], dates[10]])
    events, _, rows = macro_arrivals(values, dates, 1, {'unit': 'bp', 'low': 10, 'high': 20})
    assert rows[-1]['elapsed_calendar_days'] > 7 and rows[-1]['change'] is None
    changed = values.copy(); changed.iloc[-1] = 500
    after, _, _ = macro_arrivals(changed, dates, 1, {'unit': 'bp', 'low': 10, 'high': 20})
    pd.testing.assert_series_equal(events.iloc[:10], after.iloc[:10])
    ancient = pd.concat([pd.Series([1., 2.], index=pd.to_datetime(['2000-01-01', '2000-01-02'])), values])
    older, _, _ = macro_arrivals(ancient, dates, 1, {'unit': 'bp', 'low': 10, 'high': 20})
    assert not older.iloc[:2].any()


def test_no_source_forward_fill_and_no_nonpositive_oil_percentage():
    dates = calendar()
    values = pd.Series([100., 103., -1., 2.], index=dates[:4])
    events, available, rows = macro_arrivals(values, dates, 1, {'unit': 'percent', 'low': 3, 'high': 5})
    assert events.sum() == 1 and events.iloc[2]
    assert rows[1]['change'] == 3 and rows[2]['change'] is None and rows[3]['change'] is None
    assert not available.iloc[5:].any()


def test_fixed_five_sessions_renew_without_counting_correlated_tenors():
    dates = calendar()
    events = pd.DataFrame(False, index=dates, columns=['US2Y', 'US10Y', 'US30Y', 'BRENT_SPOT', 'DXY'])
    events.loc[dates[1], ['US2Y', 'US10Y', 'US30Y']] = True
    original = desired_weights(events)
    assert original[MAIN].iloc[1:6].eq(.5).all() and original[MAIN].iloc[6] == 1
    events.loc[dates[4], 'BRENT_SPOT'] = True
    renewed = desired_weights(events)
    assert renewed[MAIN].iloc[1:9].eq(.5).all() and renewed[MAIN].iloc[9] == 1
    pd.testing.assert_series_equal(original[NO_OIL], renewed[NO_OIL])
    assert renewed[MAIN + '_PRIOR_MEAN'].iloc[1] == 1
    assert renewed[MAIN + '_PRIOR_MEAN'].iloc[2] == .75


def test_source_close_shock_cannot_protect_the_shock_day_or_next_two_returns():
    dates = calendar()
    values = pd.Series([4., 4.1], index=dates[:2])
    events, _, _ = macro_arrivals(values, dates, 1, {'unit': 'bp', 'low': 10, 'high': 20})
    panel = pd.DataFrame({'US10Y': events, 'BRENT_SPOT': False}, index=dates)
    weights = desired_weights(panel)
    returns = pd.Series(0., index=dates); returns.iloc[1:5] = -.1
    cash = pd.Series(0., index=dates)
    net, held, _ = simulate(returns, cash, weights, 0, 2)
    assert held[MAIN].iloc[2:4].eq(1).all()
    assert held[MAIN].iloc[4] == .5 and net[MAIN].iloc[4] == pytest.approx(-.05)
    np.testing.assert_allclose(net[MAIN].iloc[2:4], -.1, atol=1e-14)


def test_matched_constant_risk_has_no_artificial_timing_advantage_after_costs():
    from aegis.research.protection_policy import conditional_static_net
    frame = {'r': np.array([.01, -.02, .03]), 'cash': np.array([.0001] * 3),
             'r_prev': np.array([-.01, .01, -.02]), 'cash_prev': np.array([.0001] * 3)}
    net, _ = conditional_static_net(frame, .5, 25)
    frame.update({MAIN + '_net': net, MAIN + '_held': np.array([.5] * 3)})
    assert comparison([frame, frame], MAIN, 'ORACLE_MEAN', 25) == pytest.approx(0, abs=1e-14)


def test_duplicate_source_dates_are_rejected_without_silent_overwrite():
    dates = calendar()
    with pytest.raises(ValueError, match='Duplicate'):
        macro_arrivals(pd.Series([4., 4.2], index=[dates[0], dates[0]]), dates, 1, {'unit': 'bp', 'low': 10, 'high': 20})
