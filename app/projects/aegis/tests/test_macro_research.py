"""Research correctness tests: time alignment, labels, inclusivity, small samples."""
import sys
from pathlib import Path
import pytest

pd=pytest.importorskip('pandas')
pytest.importorskip('scipy')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from evaluate_us_macro_signals import period_change,delayed,forward_labels,stats,block_lift_ci,bh_adjust
from compare_us_macro_models import fit_predict
import numpy as np

def test_ten_basis_points_is_inclusive_despite_binary_floats():
    s=pd.Series([4.10,4.20])
    assert period_change(s,1,True).iloc[-1]==10

def test_percent_and_basis_points_have_distinct_units():
    assert period_change(pd.Series([80.,84.]),1).iloc[-1]==5
    assert period_change(pd.Series([4.,4.2]),1,True).iloc[-1]==20

def test_publication_lag_cannot_see_todays_or_future_observation():
    calendar=pd.bdate_range('2024-01-08',periods=5)
    s=pd.Series([10.,20.,30.],index=[calendar[0],calendar[2],calendar[4]])
    d=delayed(s,calendar,1)
    assert pd.isna(d.iloc[0])
    assert d.iloc[2]==10 and d.iloc[3]==20 and d.iloc[4]==20

def test_missing_source_is_not_forward_filled_forever():
    calendar=pd.bdate_range('2024-01-08',periods=10)
    s=pd.Series([1.],index=[calendar[0]])
    assert pd.isna(delayed(s,calendar,0).iloc[4])

def test_labels_exclude_current_day_and_purge_incomplete_tail():
    prices=pd.Series([100.,90.,89.,88.,95.,96.,97.])
    labels=forward_labels(prices,5,-3)
    assert labels.iloc[0]==1 and labels.iloc[1]==0
    assert labels.iloc[-5:].isna().all()

def test_split_does_not_borrow_future_labels_from_next_year():
    prices=pd.Series([100.,100.,100.,100.,100.,100.,70.],index=pd.bdate_range('2023-12-22',periods=7))
    train=prices[prices.index.year==2023]
    assert forward_labels(train).iloc[-1:].isna().all()

def test_no_alert_means_unknown_precision_not_zero_success():
    m=stats(pd.Series([0.,0.,0.]),pd.Series([0.,1.,0.]))
    assert m['precision'] is None and m['alert_days']==0 and m['missed_event_days']==1

def test_missing_feature_days_are_excluded_from_both_signal_and_baseline():
    m=stats(pd.Series([1.,float('nan'),0.]),pd.Series([1.,1.,0.]))
    assert m['valid_days']==2 and m['baseline']==.5 and m['hits']==1

def test_sparse_bootstrap_does_not_publish_zero_width_certainty():
    s=pd.Series([1.,1.]+[0.]*98); y=pd.Series([0.]*95+[1.]*5)
    assert block_lift_ci(s,y)==[None,None]

def test_multiple_comparison_adjustment_is_monotonic_and_handles_no_result():
    q=bh_adjust([.01,.04,.03,None])
    assert q[0]==pytest.approx(.03) and q[1]==pytest.approx(.04)
    assert q[2]==pytest.approx(.04) and q[3] is None

def test_test_values_do_not_change_training_scaling_or_model():
    x=np.array([[0.],[1.],[2.],[3.],[4.],[5.]])
    y=np.array([0.,0.,0.,1.,0.,1.])
    before,_=fit_predict(x,y,np.array([[6.]]))
    after,_=fit_predict(x,y,np.array([[6000000.]]))
    np.testing.assert_allclose(before,after)
