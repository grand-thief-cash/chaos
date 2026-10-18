import sys
from pathlib import Path
import numpy as np
import pytest
pd=pytest.importorskip('pandas')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from experiment_short_implied_event_risk import prior_source,fit_event_year


def test_pre_release_scale_uses_prior_cash_date_not_current_close():
    days=pd.to_datetime(['2024-04-08','2024-04-09','2024-04-10'])
    v=pd.Series([10.,11.,99.],index=days)
    a=prior_source(v,days,days[-1:],1)
    assert a.value.iloc[0]==11. and a.source_date.iloc[0]==days[1]
    assert prior_source(v,days,days[-1:],2).value.iloc[0]==10.


def test_missing_previous_observation_is_not_backfilled():
    days=pd.bdate_range('2024-04-08',periods=4)
    v=pd.Series([10.,11.,12.],index=days[[0,2,3]])
    assert pd.isna(prior_source(v,days,days[2:],1).value.iloc[0])


def test_yearly_event_fit_ignores_test_outcomes_and_shares_dates():
    days=pd.to_datetime([f'2022-{n:02d}-10' for n in range(1,13)]+['2023-01-10'])
    f=pd.DataFrame({'is_cpi':True,'minimum_return':-.01,'EWMA_EVENT':.01,
        'VIX30_EVENT':.02,'VIX9D_EVENT':.03},index=days)
    _,pred,fit=fit_event_year(f,2023)
    f.loc['2023','minimum_return']=-.99
    _,other,_=fit_event_year(f,2023)
    pd.testing.assert_frame_equal(pred,other)
    assert fit['training_last']=='2022-12-10'
    f.loc['2022-01-10','VIX9D_EVENT']=np.nan
    assert fit_event_year(f,2023)[2]['train_events']==11
