import sys
from pathlib import Path
import pytest
pd=pytest.importorskip('pandas');np=pytest.importorskip('numpy')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from experiment_pre_cpi_uncertainty import prior_uncertainty,prior_close_sigma,forecast_year,window_target


def test_current_cpi_surprise_cannot_enter_its_pre_announcement_uncertainty():
    idx=pd.date_range('2019-01-01',periods=36,freq='MS')
    e=pd.DataFrame({'headline_surprise':.1,'core_surprise':.2},index=idx)
    changed=e.copy();changed.iloc[20:]=20.
    a=prior_uncertainty(e);b=prior_uncertainty(changed)
    pd.testing.assert_series_equal(a.iloc[:21],b.iloc[:21])
    assert a.iloc[21]!=b.iloc[21]
    assert a.iloc[:12].isna().all() and pd.notna(a.iloc[12])


def test_pre_release_sigma_uses_only_strictly_earlier_equity_close():
    idx=pd.bdate_range('2021-01-01',periods=400)
    prices=pd.Series(100*np.exp(np.cumsum(.001+.01*np.sin(np.arange(400)))),index=idx)
    changed=prices.copy();changed.iloc[200:]*=.5
    a=prior_close_sigma(prices,idx);b=prior_close_sigma(changed,idx)
    pd.testing.assert_series_equal(a.iloc[:201],b.iloc[:201])
    assert a.iloc[201]!=b.iloc[201]


def synthetic_frame():
    idx=pd.bdate_range('2022-01-03','2023-12-29')
    cpi=np.arange(len(idx))%21==10
    return pd.DataFrame({'is_cpi':cpi,'sigma':.02,'uncertainty':np.where(cpi,.2,np.nan),
                         'minimum_return':np.where(cpi,-.02,-.005)},index=idx)


def test_test_year_losses_cannot_recalibrate_training_quantiles():
    f=synthetic_frame();changed=f.copy();changed.loc['2023','minimum_return']=-.9
    _,a,fit_a=forecast_year(f,2023);_,b,fit_b=forecast_year(changed,2023)
    pd.testing.assert_frame_equal(a,b)
    assert fit_a==fit_b and fit_a['training_end'].startswith('2022')


def test_identical_uncertainty_collapses_to_uniform_cpi_baseline():
    _,pred,_=forecast_year(synthetic_frame(),2023)
    np.testing.assert_allclose(pred.CPI_UNCERTAINTY,pred.CPI_UNIFORM)


def test_no_adverse_event_window_has_zero_loss_not_a_positive_risk_loss():
    release=pd.Timestamp('2023-01-12 08:30',tz='America/New_York').tz_convert('UTC')
    idx=pd.date_range(release-pd.Timedelta(minutes=5),release+pd.Timedelta(minutes=90),freq='min')
    bars=pd.DataFrame({'close':100.},index=idx);bars.loc[release:,'close']=101.
    result=window_target(bars,release)
    assert result['minimum_return']==0 and result['window_return']==pytest.approx(.01)
