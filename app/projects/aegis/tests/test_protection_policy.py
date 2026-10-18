from pathlib import Path
import numpy as np
import pandas as pd
import pytest
from aegis.research.protection_policy import policy_weights,volatility_scales,conditional_static_net,comparison,inference,holm_adjust

def prices(n=300):
    index=pd.bdate_range('2018-01-01',periods=n)
    returns=np.where(np.arange(n)%2,.012,-.01)
    return pd.Series(100*np.cumprod(1+returns),index=index)

def test_staged_reentry_changes_allocations_not_input_phases():
    p=prices();phase=pd.Series('INACTIVE',index=p.index)
    phase.iloc[-3:]=['PRESSURE','RECOVERING','INACTIVE'];saved=phase.copy()
    weights,_=policy_weights(p,phase)
    assert weights.STAGED_R26.iloc[-3:].tolist()==[.5,.75,1.]
    assert weights.R26_HALF.iloc[-3:].tolist()==[.5,.5,1.]
    pd.testing.assert_series_equal(phase,saved)

def test_future_prices_do_not_change_frozen_training_or_prior_decisions():
    p=prices(600);phase=pd.Series('INACTIVE',index=p.index)
    before,targets=policy_weights(p,phase);changed=p.copy();changed.loc['2020-01-01':]*=.5
    after,new_targets=policy_weights(changed,phase)
    assert new_targets==targets
    pd.testing.assert_frame_equal(before.loc[:'2019-12-31'],after.loc[:'2019-12-31'])

def test_downside_scale_ignores_positive_magnitude_while_total_does_not():
    index=pd.bdate_range('2018-01-01',periods=100)
    small=np.where(np.arange(100)%2,.01,-.01);large=np.where(np.arange(100)%2,.05,-.01)
    total_a,down_a=volatility_scales(pd.Series(np.cumprod(1+small),index=index))
    total_b,down_b=volatility_scales(pd.Series(np.cumprod(1+large),index=index))
    np.testing.assert_allclose(down_a.dropna(),down_b.dropna(),rtol=0,atol=1e-14)
    assert total_b.iloc[-1]>2*total_a.iloc[-1]

def test_flat_training_or_positive_returns_have_no_nonfinite_exposure():
    p=prices();p[:]=100.;phase=pd.Series('INACTIVE',index=p.index)
    weights,_=policy_weights(p,phase)
    assert weights[['TOTAL20_Q75','DOWNSIDE20_Q75']].iloc[20:].eq(1).all().all()

def test_prior_mean_excludes_current_signal():
    p=prices();phase=pd.Series('PRESSURE',index=p.index);phase.iloc[60]='RECOVERING'
    w,_=policy_weights(p,phase)
    assert w.STAGED_R26_PRIOR_MEAN.iloc[60]==.5
    assert w.STAGED_R26_PRIOR_MEAN.iloc[61]==pytest.approx((60*.5+.75)/61)

def test_static_target_pays_for_drift_rebalancing_and_proportional_cost():
    frame={'r':np.array([0.]),'cash':np.array([0.]),'r_prev':np.array([.1]),'cash_prev':np.array([0.])}
    net,turn=conditional_static_net(frame,.5,25)
    assert turn[0]==pytest.approx(.5*1.1/1.05-.5)
    assert net[0]==pytest.approx(-turn[0]*.0025)

def test_matching_oracle_constant_weight_cannot_create_bootstrap_advantage():
    n=42;frame={'r':np.linspace(-.03,.04,n),'cash':np.full(n,.0001),'r_prev':np.linspace(.01,-.02,n),'cash_prev':np.full(n,.0001)}
    net,_=conditional_static_net(frame,.5,10)
    frame.update(STAGED_R26_net=net,STAGED_R26_held=np.full(n,.5))
    result=inference([frame,frame],'STAGED_R26','ORACLE_MEAN',10,7,100,1)
    assert abs(result['ce_gain_annual'])<1e-12 and result['one_sided_p']==1
    assert np.allclose(result['ci95'],0,atol=1e-12)
    assert result['joint_dates']==n and result['oracle_mean_reestimated_per_draw']

def test_holm_family_adjustment_and_input_validation():
    assert holm_adjust([.01,.04,.03])==pytest.approx([.03,.06,.06])
    with pytest.raises(ValueError):holm_adjust([1.2])
    p=prices();phase=pd.Series('unknown',index=p.index)
    with pytest.raises(ValueError):policy_weights(p,phase)
