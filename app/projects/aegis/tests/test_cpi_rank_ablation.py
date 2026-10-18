import sys
from pathlib import Path
import numpy as np
import pandas as pd
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from experiment_cpi_rank_ablation import fixed_rank_forecast,vector_outcome,comparison_stat,protective_inference
from experiment_pre_cpi_protection import sleeve_outcome


def events():
    return pd.DataFrame({'sigma':.01,'minimum_return':-.005},
        index=pd.date_range('2018-01-01','2021-12-01',freq='MS'))


def test_fixed_alpha_uses_the_same_prior_rank_but_never_adapts_alpha():
    frame=events();frame.loc['2020-01-01','minimum_return']=-.2
    f=fixed_rank_forecast(frame).set_index('date')
    assert f.loc['2020-01-01','quantile05']==pytest.approx(-.005)
    assert f.loc['2020-02-01','quantile05']==pytest.approx(-.2)
    assert (f.alpha==.05).all()


def test_current_and_future_losses_cannot_change_current_fixed_bound():
    frame=events();a=fixed_rank_forecast(frame)
    frame.loc['2020-06-01':,'minimum_return']=-.4
    b=fixed_rank_forecast(frame)
    np.testing.assert_array_equal(a.loc[a.date<='2020-06-01','quantile05'],b.loc[b.date<='2020-06-01','quantile05'])


def test_vectorized_cost_and_path_formula_matches_existing_audited_sleeve():
    r=np.array([.01,-.03,0.]);m=np.array([-.005,-.05,-.01]);w=np.array([.2,.7,1.])
    for cost in [0,10,25]:
        got=vector_outcome(r,m,w,cost)
        for i in range(3):
            expected=sleeve_outcome(r[i],m[i],w[i],cost)
            for key in got:assert got[key][i]==pytest.approx(expected[key])


def test_oracle_control_is_rematched_inside_each_resample():
    frame=pd.DataFrame({'raw_return':[-.04,-.04], 'minimum_return':[-.06,-.06],
                        'aci_weight':[.2,.8],'prior_weight':[.5,.5]})
    got=comparison_stat(frame,np.array([0,0,0,0]),10,'ORACLE_MEAN')
    assert got['candidate_mean_weight']==got['control_mean_weight']==.2
    assert got['excess_delta']==got['return_delta']==0.


def test_budget_loss_test_direction_and_units_are_explicit():
    frame=pd.DataFrame({'raw_return':[-.04]*20,'minimum_return':[-.06]*20,
                        'aci_weight':[.5]*20,'prior_weight':[.8]*20})
    got=protective_inference(frame,10,'PRIOR_MEAN',3,iterations=100)
    assert got['excess_delta']<0 and got['excess_delta_block95'][1]<0
    assert got['one_sided_lower_excess_p']<.02 and got['block_events']==3
    assert got['return_delta']>0


def test_duplicate_events_are_not_reused_as_more_evidence():
    frame=events()
    with pytest.raises(ValueError,match='Duplicate'):
        fixed_rank_forecast(pd.concat([frame,frame.iloc[:1]]))
