import sys
from pathlib import Path
import numpy as np
import pytest
pd = pytest.importorskip('pandas')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from experiment_macro_changes import changes, magnitude_levels, episode_events, prior_percentile


def test_rates_use_basis_points_including_zero_and_negative_yields():
    dates = pd.bdate_range('2024-01-01', periods=4)
    x = changes(pd.Series([-.1, 0, .1, .3], index=dates), 1, 'bp')
    assert x['change'].iloc[1:].tolist() == pytest.approx([10, 10, 20])
    assert magnitude_levels(x['change'], 10, 20).iloc[1:].tolist() == [1, 1, 2]


def test_price_percent_change_does_not_mix_units_or_accept_invalid_denominator():
    dates = pd.bdate_range('2024-01-01', periods=4)
    x = changes(pd.Series([100, 103, 0, 110], index=dates), 1, 'percent')
    assert x['change'].iloc[1] == pytest.approx(3)
    assert x['change'].iloc[2:].isna().all()


def test_observed_window_preserves_elapsed_days_and_excludes_long_gaps():
    dates = pd.to_datetime(['2024-01-01', '2024-01-02', '2024-02-01'])
    x = changes(pd.Series([4., 4.1, 4.3], index=dates), 1, 'bp')
    assert x['elapsed_calendar_days'].iloc[-1] == 30
    assert x['gap_excluded'].iloc[-1] and pd.isna(x['change'].iloc[-1])


def test_five_observations_are_not_called_five_calendar_days():
    dates = pd.bdate_range('2024-01-01', periods=6)
    x = changes(pd.Series(np.arange(100., 106.), index=dates), 5, 'percent')
    assert x['change'].iloc[-1] == pytest.approx(5)
    assert x['elapsed_calendar_days'].iloc[-1] == 7


def test_persistent_move_deduplicates_upgrades_and_reversals_are_separate():
    dates = pd.bdate_range('2024-01-01', periods=8)
    values = pd.Series([26., 27., 51., 52., 45., -30., -55., 0.], index=dates)
    events, episodes = episode_events(values, magnitude_levels(values, 25, 50))
    assert [e['transition'] for e in events] == ['OPEN', 'UPGRADE', 'OPEN', 'UPGRADE']
    assert [e['direction'] for e in events] == [1, 1, -1, -1]
    assert len(episodes) == 2 and episodes[0]['observations'] == 5


def test_data_gap_is_not_reported_as_an_economic_recovery():
    dates = pd.bdate_range('2024-01-01', periods=3)
    values = pd.Series([30., np.nan, 30.], index=dates)
    events, episodes = episode_events(values, magnitude_levels(values, 25, 50))
    assert len(events) == 2 and episodes[0]['end_reason'] == 'DATA_GAP'


def test_current_outlier_does_not_rewrite_its_own_prior_context():
    dates = pd.bdate_range('2020-01-01', periods=128)
    values = pd.Series(1., index=dates)
    values.iloc[-1] = 1000.
    context = prior_percentile(values)
    assert context['prior_abs_q99'].iloc[-1] == 1
    assert context.iloc[:126].isna().all().all()


def test_duplicate_source_dates_fail_instead_of_silently_choosing_a_revision():
    series = pd.Series([4., 4.2], index=pd.to_datetime(['2024-01-01', '2024-01-01']))
    with pytest.raises(ValueError, match='unique'):
        changes(series, 1, 'bp')


def test_declared_common_period_excludes_older_source_records_before_changes(tmp_path):
    import json
    from experiment_macro_changes import run
    cache = tmp_path / 'cache'
    cache.mkdir()
    (cache / 'DGS2.json').write_text(json.dumps({'rows': [
        {'date': '2009-12-31', 'value': 0.}, {'date': '2010-01-04', 'value': 4.},
        {'date': '2010-01-05', 'value': 4.1}, {'date': '2010-01-06', 'value': 4.2}]}))
    spec = {'analysis_start': '2010-01-01', 'sources': {'US2Y': 'DGS2'},
            'fixed_candidates': {'US2Y': {'unit': 'bp', 'daily': [10, 20], 'five_observations': [25, 50]}}}
    registration = tmp_path / 'spec.json'
    registration.write_text(json.dumps(spec))
    output = tmp_path / 'result'
    run(cache, registration, output)
    result = json.loads((output / 'results.json').read_text())['metrics']['US2Y']
    assert result['first'] == '2010-01-04'
    assert result['windows']['daily']['full']['observations'] == 2
    assert result['windows']['daily']['full']['large_days'] == 0
