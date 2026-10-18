"""Correctness checks for frozen market/risk experiments, not in-sample fit tests."""
import sys
from pathlib import Path
import pytest
pd=pytest.importorskip('pandas')
np=pytest.importorskip('numpy')
pytest.importorskip('scipy')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from experiment_market_transmission import own_features,binary_detector
from experiment_risk_budget import simulate,performance,desired_weights
from experiment_tail_risk import forecasts
from validate_tail_risk import episode_report
from experiment_pressure_states import pressure
from experiment_train_selected_pressure import simulate_states
from experiment_cumulative_pressure import states as cumulative_states
from experiment_native_implied_risk import hold_states
from audit_pressure_state_lifecycle import audit
from experiment_price_recovery import recovery_states
from experiment_credit_real_rates import mechanism_features,split_frames,paired_inference
from experiment_cpi_event_timing import parse_nowcast_archive,event_outcomes
from experiment_cpi_calendar_risk import risk_scale,event_multiplier

def synthetic():
    idx=pd.bdate_range('2010-01-01',periods=800)
    p=pd.Series(100*np.exp(np.cumsum(.0002+.01*np.sin(np.arange(800)*.35))),index=idx)
    return p,pd.Series(20.+np.sin(np.arange(800)*.25),index=idx)

def test_own_features_only_use_prices_through_the_day():
    p,_=synthetic();q=p.copy();q.iloc[500:]*=4
    pd.testing.assert_frame_equal(own_features(p).iloc[:500],own_features(q).iloc[:500])

def test_test_data_cannot_change_detector_training_thresholds():
    p,v=synthetic();x=own_features(p);x['vix_level']=v
    for k in [1,5]:x[f'vix_change_{k}']=v.diff(k)
    train=x.iloc[:500].dropna();test=x.iloc[500:]
    a,ta=binary_detector(train,test,True)
    modified=test.copy()*1000
    b,tb=binary_detector(train,modified,True)
    assert ta==tb
    assert a.iloc[-1]!=b.iloc[-1]

def test_close_signal_cannot_capture_same_or_next_session_return():
    idx=pd.RangeIndex(8);r=pd.Series([0.,0.,.2,.1,0.,0.,0.,0.],index=idx);cash=r*0
    desired=pd.DataFrame({'x':[1.,1.,0.,0.,0.,0.,0.,0.]},index=idx)
    net,held,_=simulate(r,cash,desired,cost_bps=0,delay=2)
    assert held.x.iloc[2]==1 and held.x.iloc[3]==1 and held.x.iloc[4]==0
    assert net.x.iloc[2]==pytest.approx(.2) and net.x.iloc[3]==pytest.approx(.1)

def test_constant_fraction_requires_drift_rebalancing():
    idx=pd.RangeIndex(8);r=pd.Series([0.,0.,.1,0.,0.,0.,0.,0.]);cash=r*0
    desired=pd.DataFrame({'x':.5},index=idx)
    _,_,turn=simulate(r,cash,desired,cost_bps=5)
    assert turn.x.iloc[3]==pytest.approx(abs(.5-.5*1.1/1.05))

def test_higher_transaction_cost_never_increases_same_path_return():
    p,_=synthetic();r=p.pct_change();cash=pd.Series(0.,index=p.index)
    d=pd.DataFrame({'x':np.where(np.arange(len(p))%5==0,.5,1.)},index=p.index)
    low,_,_=simulate(r,cash,d,0);high,_,_=simulate(r,cash,d,25)
    assert ((high-low).dropna().to_numpy()<=1e-12).all()

def test_all_budget_exposures_are_long_only_and_never_leveraged():
    p,v=synthetic();w=desired_weights(p,v,str(p.index[499].date()))
    vals=w.to_numpy();assert np.nanmin(vals)>=0 and np.nanmax(vals)<=1

def test_first_period_loss_counts_in_drawdown():
    r=pd.Series([-.1,0.,0.]);zero=r*0
    m=performance(r,zero,pd.Series(1.,index=r.index),zero)
    assert m['max_drawdown']==pytest.approx(-.1)

def test_volatility_forecasts_cannot_see_future_price_or_vix_shocks():
    p,v=synthetic();q=p.copy();q.iloc[500:]*=2;u=v.copy();u.iloc[500:]+=30
    _,before=forecasts(p,v);_,after=forecasts(q,u)
    pd.testing.assert_frame_equal(before.iloc[:500],after.iloc[:500])
    assert before.VIX_CALIBRATED.iloc[500]==after.VIX_CALIBRATED.iloc[500]

def test_episode_detection_reports_lead_and_excludes_missing_observation_windows():
    idx=pd.bdate_range('2024-01-02',periods=40)
    p=pd.Series([100.]*30+[99.,98.,97.,96.,95.,94.,95.,96.,97.,98.],index=idx)
    alerts=pd.Series(False,index=idx);alerts.iloc[31]=True
    complete=episode_report(p,alerts,-.04)
    assert complete['episodes']==1 and complete['caught_by_breach']==1
    assert complete['median_lead_sessions']==2
    coverage=pd.Series(True,index=idx);coverage.iloc[31]=False
    missing=episode_report(p,alerts,-.04,coverage=coverage)
    assert missing['episodes']==0 and len(missing['excluded_incomplete_windows'])==1

def test_pressure_state_only_opens_once_and_clears_after_two_quiet_sessions():
    p=pd.Series([100.]*6+[98.,98.,98.,99.,100.,100.,100.])
    s=pressure(p,1.,20.)
    assert s.opened.sum()==1 and s.resolved.sum()==1
    assert s.level.iloc[6]>0 and s.level.iloc[7]>0 and s.level.iloc[8]==0

def test_pressure_state_does_not_change_past_when_future_prices_change():
    p,_=synthetic();q=p.copy();q.iloc[600:]*=.5
    pd.testing.assert_frame_equal(pressure(p,1.,2.).iloc[:600],pressure(q,1.,2.).iloc[:600])

def test_parameter_changes_cannot_rewrite_previous_pressure_states():
    p,_=synthetic();idx=p.index[300:]
    params=pd.DataFrame({'daily':1.,'five':2.},index=idx)
    changed=params.copy();changed.iloc[200:]=100.
    pd.testing.assert_frame_equal(simulate_states(p,params).iloc[:200],simulate_states(p,changed).iloc[:200])

def test_cumulative_pressure_is_causal():
    p,_=synthetic();q=p.copy();q.iloc[600:]*=.5
    pd.testing.assert_frame_equal(cumulative_states(p,2.,1.5,True).iloc[:600],cumulative_states(q,2.,1.5,True).iloc[:600])

def test_cumulative_state_expires_after_three_sessions_without_new_signal():
    p,_=synthetic();p=p.iloc[:600]
    values=np.r_[p.to_numpy(),np.repeat(p.iloc[-1]*.9,5)]
    s=cumulative_states(pd.Series(values),999.,1.,True)
    assert s.level.iloc[600:604].tolist()==[1,1,1,0]

def test_implied_addon_state_deduplicates_and_expires_causally():
    raw=pd.Series([False,True,True,False,False,False])
    s=hold_states(raw)
    assert s.opened.sum()==1 and s.level.tolist()==[0,1,1,1,1,0]

def test_future_addon_signals_do_not_rewrite_prior_state():
    raw=pd.Series([False,True,False,False,False,False])
    changed=raw.copy();changed.iloc[4:]=True
    pd.testing.assert_frame_equal(hold_states(raw).iloc[:4],hold_states(changed).iloc[:4])

def test_expired_warning_is_not_a_current_or_continuous_early_warning():
    idx=pd.bdate_range('2024-01-02',periods=15)
    raw=pd.Series(False,index=idx);raw.iloc[3]=True
    st=hold_states(raw)
    events=[{'breach_date':str(idx[10].date()),'peak_date':str(idx[0].date()),'lead_sessions':None}]
    result=audit(events,st)
    assert result['ever_warned_since_peak']==1
    assert result['active_at_breach']==0 and result['continuous_lead1']==0
    assert result['expired_before_breach']==1

def test_price_recovery_does_not_expire_unrecovered_pressure_on_day_three():
    p=pd.Series([100.,98.,97.,96.,97.,98.,98.])
    raw=pd.Series([False,True,False,False,False,False,False])
    s=recovery_states(p,raw,.5)
    assert s.level.tolist()==[0,1,1,1,1,0,0]
    assert s.opened.sum()==1 and s.resolved.sum()==1

def test_price_recovery_uses_no_future_trough_or_rebound():
    p,_=synthetic();raw=p.pct_change()<=-.005
    q=p.copy();q.iloc[600:]*=.5
    pd.testing.assert_frame_equal(recovery_states(p,raw).iloc[:600],recovery_states(q,raw).iloc[:600])


def test_mechanism_features_use_source_deltas_basis_points_and_publication_lag(tmp_path):
    import json
    idx=pd.bdate_range('2024-01-02',periods=12)
    for name,base in [('BAA10Y',1.),('DFII10',-.5),('T10YIE',2.)]:
        rows=[{'date':str(d.date()),'value':base+i*.01} for i,d in enumerate(idx)]
        (tmp_path/(name+'.json')).write_text(json.dumps({'rows':rows}))
    f=mechanism_features(tmp_path,idx,lag=2)
    assert f.DFII10_level.iloc[2]==-.5
    assert f.BAA10Y_change5_bp.iloc[7]==5.
    assert f.T10YIE_change5_bp.iloc[6]!=f.T10YIE_change5_bp.iloc[6]
    p=tmp_path/'BAA10Y.json';obj=json.loads(p.read_text());obj['rows'][9]['value']=1000.
    p.write_text(json.dumps(obj));g=mechanism_features(tmp_path,idx,lag=2)
    pd.testing.assert_frame_equal(f.iloc[:11],g.iloc[:11])
    assert f.BAA10Y_level.iloc[11]!=g.BAA10Y_level.iloc[11]


def test_long_horizon_labels_cannot_cross_annual_fit_boundary():
    idx=pd.bdate_range('2018-01-02','2019-03-01')
    p=pd.Series(100.,index=idx);x=pd.DataFrame({'x':1.},index=idx)
    a,b=split_frames(p,x,2019,20,-6)
    q=p.copy();q.loc['2019':]=50.
    c,d=split_frames(q,x,2019,20,-6)
    pd.testing.assert_frame_equal(a,c)
    assert a.index[-1]==p.loc['2018'].index[-21]
    assert b.index[-1]==p.loc['2019'].index[-21]


def test_paired_loss_inference_preserves_improvement_sign_and_zero_null():
    zero=paired_inference(np.zeros(80),20,iterations=199)
    good=paired_inference(np.repeat(-.01,80),20,iterations=199)
    bad=paired_inference(np.repeat(.01,80),20,iterations=199)
    assert zero['one_sided_improvement_p']==1.
    assert good['one_sided_improvement_p']==.005
    assert good['block95'][1]<0
    assert bad['one_sided_improvement_p']==1. and bad['block95'][0]>0


def test_cpi_archive_uses_pre_release_forecast_and_preserves_zero_actual():
    labels=['12/31','01/02','CPI','01/03']
    chart={'chart':{'subcaption':'2019-12'},'categories':[{'category':[
        {'label':v,**({'vline':'true'} if v=='CPI' else {})} for v in labels]}], 'dataset':[]}
    for name,values in [('CPI Inflation',[.2,.2,99.]),('Core CPI Inflation',[.1,.1,99.]),
                        ('Actual CPI Inflation',['','',0.]),('Actual Core CPI Inflation',['','',.3])]:
        chart['dataset'].append({'seriesname':name,'data':[{'value':v} for v in values]})
    frame,excluded=parse_nowcast_archive([chart])
    assert not excluded and frame.index[0]==pd.Timestamp('2020-01-03')
    assert frame.iloc[0].headline_forecast==.2 and frame.iloc[0].headline_actual==0.
    assert frame.iloc[0].core_forecast_asof=='2020-01-02'
    assert frame.iloc[0].core_surprise==.2
    chart['dataset'][2]['data']=[{'value':''} for _ in range(3)]
    empty,excluded=parse_nowcast_archive([chart])
    assert empty.empty and excluded[0]['count']==0


def test_event_day_loss_cannot_be_claimed_as_postclose_forecast_gain():
    idx=pd.bdate_range('2024-01-02',periods=40)
    p=pd.Series([100.]*25+[90.]*15,index=idx)
    events=pd.DataFrame({'core_surprise':[.1]},index=[idx[25]])
    f=event_outcomes(p,events,-3)
    assert f.EVENT_DAY.iloc[0]==pytest.approx(-10.)
    assert f.THROUGH_5.iloc[0]==pytest.approx(-10.)
    assert f.POST_CLOSE_5.iloc[0]==0 and f.tail5.iloc[0]==0


def test_event_day_risk_scale_does_not_use_the_event_day_return():
    p,_=synthetic();q=p.copy();q.iloc[500:]*=.5
    _,a=risk_scale(p);_,b=risk_scale(q)
    pd.testing.assert_series_equal(a.iloc[:501],b.iloc[:501])
    assert a.iloc[501]!=b.iloc[501]


def test_cpi_calendar_multiplier_shrinks_sparse_samples_without_narrowing_risk():
    z=pd.Series([1.,-1.,1.,-1.,4.]);flags=pd.Series([False]*4+[True])
    raw=event_multiplier(z,flags,0);shrunk=event_multiplier(z,flags,60)
    assert 1<shrunk<raw
    assert event_multiplier(z,flags&False,60)==1.
    assert event_multiplier(pd.Series([1.,-1.,1.,-1.,0.]),flags,60)==1.
