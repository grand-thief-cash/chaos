import sys
from pathlib import Path
import numpy as np
import pytest
pd=pytest.importorskip('pandas')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from experiment_pre_cpi_protection import exposure,sleeve_outcome,executable_window,prior_constant_weight,return_inference


def test_budget_caps_exposure_without_leverage_or_invalid_quantiles():
    assert exposure([-.005,-.02]).tolist()==[1.,.5]
    with pytest.raises(ValueError):exposure([0.])
    with pytest.raises(ValueError):exposure([np.nan])


def test_full_equity_has_no_artificial_transaction_cost():
    x=sleeve_outcome(.01,-.02,1.,25)
    assert x['net_return']==pytest.approx(.01)
    assert x['path_minimum_return']==pytest.approx(-.02)
    assert x['roundtrip_cost']==0.


def test_cash_sleeve_pays_both_sides_and_no_positive_stock_jump():
    x=sleeve_outcome(.05,0.,0.,10)
    assert x['net_return']==pytest.approx(-.002/1.001)
    assert x['path_minimum_return']==x['net_return']
    assert x['positive_jump_forgone']==pytest.approx(.05)


def test_path_loss_and_final_cost_are_both_counted():
    x=sleeve_outcome(-.01,-.03,.5,10)
    assert x['path_minimum_return']==pytest.approx(-.0155)
    assert x['excess_loss']==pytest.approx(.0055)
    assert x['net_return']==pytest.approx(-.005-.001/1.001)


def test_entry_and_exit_use_completed_bars():
    ix=pd.date_range('2024-04-10 12:22',periods=99,freq='min',tz='UTC')
    bars=pd.DataFrame({'close':100.},index=ix)
    bars.loc['2024-04-10 12:25','close']=120.
    bars.loc['2024-04-10 14:00','close']=200.
    x=executable_window(bars,pd.Timestamp('2024-04-10'))
    assert x['entry_reference']==100. and x['exit_reference']==100.
    bars=bars.drop(pd.date_range('2024-04-10 12:22',periods=3,freq='min',tz='UTC'))
    assert executable_window(bars,pd.Timestamp('2024-04-10')) is None


def test_prior_constant_control_cannot_read_test_year_losses(monkeypatch):
    import experiment_pre_cpi_protection as m
    frame=pd.DataFrame({'is_cpi':[True,True,True],'sigma':[.01,.02,.4],
        'uncertainty':[1.,1.,100.],'minimum_return':[-.01,-.02,-.9]},
        index=pd.to_datetime(['2022-01-01','2022-02-01','2023-01-01']))
    monkeypatch.setattr(m,'forecast_year',lambda f,y:(None,None,{
        'quantiles':{'CPI_UNCERTAINTY':-2.},'training_uncertainty_median':1.}))
    assert prior_constant_weight(frame,2023)==pytest.approx(.375)
    frame.loc['2023-01-01',['sigma','uncertainty','minimum_return']]=[1e6,1e6,-100.]
    assert prior_constant_weight(frame,2023)==pytest.approx(.375)


def test_return_inference_names_the_favorable_direction_correctly():
    x=return_inference(np.repeat(.01,30))
    assert x['block95'][0]>0
    assert x['one_sided_increase_p']<.01 and x['one_sided_decrease_p']>.99
