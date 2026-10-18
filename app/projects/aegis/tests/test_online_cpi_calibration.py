import sys
from pathlib import Path
import numpy as np
import pandas as pd
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
from experiment_online_cpi_calibration import forecast, aci_bound, protection


def events():
    index = pd.date_range('2018-01-01', '2021-12-01', freq='MS')
    return pd.DataFrame({'sigma': .01, 'minimum_return': -.009}, index=index)


def test_current_and_future_outcomes_do_not_change_prepared_bounds():
    frame = events(); old = forecast(frame)
    frame.loc['2020-03-01':, 'minimum_return'] = -.2
    new = forecast(frame)
    before = old.date <= '2020-03-01'
    np.testing.assert_array_equal(old.loc[before, 'quantile05'], new.loc[before, 'quantile05'])


def test_annual_fit_is_frozen_but_online_alpha_updates_only_after_event():
    frame = events(); frame.loc['2020-01-01', 'minimum_return'] = -.2
    out = forecast(frame).set_index(['date', 'model'])
    first = out.loc[('2020-01-01', 'ACI_EXPANDING')]
    second = out.loc[('2020-02-01', 'ACI_EXPANDING')]
    assert first.alpha == .05 and first.exceeded
    assert second.alpha == pytest.approx(.05 + .005*(.05-1))
    assert out.loc[('2020-02-01', 'ANNUAL_EWMA')].training_n == 24
    assert out.loc[('2020-02-01', 'ONLINE_EXPANDING')].training_n == 25


def test_last24_counts_observed_events_without_filling_missing_months():
    frame = events().drop(pd.Timestamp('2019-04-01'))
    out = forecast(frame)
    row = out[(out.date == '2020-04-01') & (out.model == 'ONLINE_LAST24')].iloc[0]
    assert row.training_n == 24 and row.training_last == '2020-03-01'


def test_finite_sample_conformal_rank_and_uninformative_backstop_are_explicit():
    bound, backstop = aci_bound(np.arange(24), .01, .05)
    assert bound == pytest.approx(-.23) and not backstop
    bound, backstop = aci_bound(np.arange(8), .01, .05)
    assert bound == -1. and backstop
    bound, backstop = aci_bound(np.arange(24), .01, -.001)
    assert bound == -1. and backstop


def test_duplicate_events_and_impossible_outcomes_are_not_silently_reused():
    frame = events()
    with pytest.raises(ValueError, match='Duplicate'):
        forecast(pd.concat([frame, frame.iloc[:1]]))
    frame.iloc[-1, 1] = -1.1
    with pytest.raises(ValueError, match='natural'):
        forecast(frame)


def test_prior_exposure_control_keeps_same_first_event_and_never_uses_future():
    frame = events(); out = forecast(frame)
    trades = pd.DataFrame([{'date': '2020-01-01', 'model': 'UNHEDGED',
        'cost_bps_per_side': 0, 'raw_return': .001, 'minimum_return': -.002}])
    _, rows = protection(frame, out, trades)
    controls = rows[rows.model.str.endswith('_PRIOR_MEAN')]
    assert len(controls) == 16
    modified = out.copy(); modified.loc[modified.date > '2020-01-01', 'quantile05'] = -.5
    _, later = protection(frame, modified, trades)
    np.testing.assert_array_equal(controls.weight,
        later[later.model.str.endswith('_PRIOR_MEAN')].weight)
