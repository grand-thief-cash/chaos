import sys
from pathlib import Path
import numpy as np
import pytest
pd=pytest.importorskip('pandas')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from experiment_equal_weight_divergence import divergence_features


def test_equal_cap_common_rise_has_zero_divergence():
    days=pd.bdate_range('2020-01-01',periods=30)
    cap=pd.Series(np.arange(100.,130.),index=days)
    x=divergence_features(cap*2,cap,days).dropna()
    assert (x==0).all().all()


def test_equal_divergence_is_lagged_one_session_and_tracks_both_directions():
    days=pd.bdate_range('2020-01-01',periods=30)
    cap=pd.Series(100.,index=days);equal=cap.copy()
    equal.iloc[25]=90.
    x=divergence_features(equal,cap,days)
    assert x.equal_relative5.iloc[25]==0.
    assert x.equal_relative5.iloc[26]==pytest.approx(-10.)
    assert x.equal_absolute5.iloc[26]==pytest.approx(10.)


def test_missing_source_date_is_not_compressed_out_or_forward_filled():
    days=pd.bdate_range('2020-01-01',periods=35)
    cap=pd.Series(100.,index=days);equal=cap.copy().drop(days[25])
    x=divergence_features(equal,cap,days)
    assert x.equal_relative5.iloc[26:32].isna().all()
    assert x.equal_relative5.iloc[32]==0.
