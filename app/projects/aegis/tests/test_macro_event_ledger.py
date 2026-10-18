from datetime import date,timedelta
import importlib.util
import json
from pathlib import Path

import pytest

spec=importlib.util.spec_from_file_location('macro_event_ledger',Path(__file__).resolve().parents[1]/'tools/experiment_macro_event_ledger.py')
ledger=importlib.util.module_from_spec(spec);spec.loader.exec_module(ledger)


def test_yield_change_uses_basis_points_and_does_not_compute_yield_return():
    points=[(date(2026,1,2),4.),(date(2026,1,5),4.1)]
    row=ledger.macro_changes(points,'US10Y',1,{'unit':'bp','daily':[10,20]},date(2026,1,1),date(2026,1,6))[-1]
    assert row['change']==pytest.approx(10.) and row['level']==1 and row['elapsed_calendar_days']==3


def test_five_source_observations_and_calendar_holes_are_explicit():
    points=[(date(2026,1,2)+timedelta(days=i),100+i) for i in range(6)]
    cfg={'unit':'percent','five_observations':[2,3]}
    row=ledger.macro_changes(points,'DXY',5,cfg,date(2026,1,1),date(2026,2,1))[-1]
    assert row['source_observations_in_window']==5 and row['change']==pytest.approx(5.)
    points[-1]=(date(2026,1,30),105)
    row=ledger.macro_changes(points,'DXY',5,cfg,date(2026,1,1),date(2026,2,1))[-1]
    assert row['elapsed_calendar_days']==28 and row['change'] is None and row['level'] is None


def test_current_macro_outlier_cannot_change_its_own_prior_scale():
    points=[(date(2025,1,1)+timedelta(days=i),4.+i*.01) for i in range(130)]
    points[-1]=(points[-1][0],90.)
    row=ledger.macro_changes(points,'US10Y',1,{'unit':'bp','daily':[10,20]},date(2025,1,1),date(2026,1,1))[-1]
    assert row['context']['prior_count']==128 and row['context']['prior_q95']==pytest.approx(1.)
    assert row['context']['prior_percentile']==100.


def test_missing_stock_event_day_is_never_shifted_to_later_close():
    points=[(date(2026,1,2),100.),(date(2026,1,5),95.)]
    result=ledger.stock_reactions(points,date(2026,1,3))
    assert not result['event_close_available'] and result['same_day_close_return_pct'] is None
    assert result['next_observed_session_close_return_pct'] is None


def test_forward_horizon_is_censored_not_zero_and_does_not_use_event_morning_baseline():
    points=[(date(2026,1,1)+timedelta(days=i),100.-i) for i in range(7)]
    result=ledger.stock_reactions(points,date(2026,1,2))
    assert result['same_day_close_return_pct']==pytest.approx(-1.)
    assert result['next5_observed_sessions_close_return_pct']==pytest.approx((94./99.-1)*100)
    assert result['minimum_close_next5_return_pct']==result['next5_observed_sessions_close_return_pct']
    tail=ledger.stock_reactions(points,date(2026,1,6))
    assert tail['next_observed_session_close_return_pct'] is not None and not tail['complete_next5']
    assert tail['next5_observed_sessions_close_return_pct'] is None


def test_core_nsa_uses_exact_twelve_month_index_and_decimal_half_up():
    values={date(2025,1,1):100.,date(2026,1,1):103.55,date(2025,12,1):102.}
    assert ledger.core_index_yoy(values,'2026-01')==3.6
    assert ledger.core_index_yoy(values,'2025-12') is None
    assert ledger.difference(3.7,3.4)==.3


def test_same_day_combined_report_and_future_row_do_not_enter_prior_context():
    rows=[]
    for i in range(27):
        ref=ledger.month_shift(date(2019,1,1),i);day=ledger.month_shift(ref,1)
        rows.append({'metric':'NFP','date':str(day),'reference_period':str(ref)[:7],
                     'value':1. if i<26 else 9999.,'difference_from_previous':1.})
    rows[25]['date']=rows[24]['date']
    ledger.add_release_context(rows,{'monthly_context':{'prior_observations':60,'minimum_prior_observations':24}})
    current=next(r for r in rows if r['reference_period']=='2021-02')
    assert current['value_context']['prior_count']==24 and current['value_context']['prior_q95']==1.
    assert len(rows)==27


def test_calendar_200_returning_other_years_is_not_historical_schedule_evidence(tmp_path):
    cache=tmp_path/'cache';cache.mkdir()
    (cache/'CPILFENS.json').write_text(json.dumps({'rows':[{'date':'2025-01-01','value':100}]}))
    _,_,coverage=ledger.release_observations(tmp_path,cache,{'series':[],
      'calendars':[{'year':2023,'release_id':10,'scheduled':{'2025-01-15':'2025-01-15T13:30:00Z'}}]}, {})
    assert coverage==[{'year':2023,'release_id':10,'matching_year_dates':0,'returned_other_year_dates':1}]


def test_source_duplicate_dates_are_not_silently_reduced_to_a_favorable_observation():
    with pytest.raises(ValueError):
        ledger.sorted_points([{'date':'2026-01-02','value':100},{'date':'2026-01-02','value':101}])


def test_accumulating_trend_adds_one_deduplicated_event_without_a_large_daily_change():
    points=[(date(2026,1,1)+timedelta(days=i),100*1.006**i) for i in range(9)]
    rows=ledger.macro_changes(points,'DXY',5,{'unit':'percent','daily':[1,1.5],'five_observations':[2,3]},date(2026,1,1),date(2026,2,1))
    events=[r for r in rows if r['candidate_transition']]
    assert len(events)==1 and events[0]['level']==2 and events[0]['no_single_day_watch_in_window']


def test_prior_episode_before_reporting_window_does_not_create_a_new_trend_alert():
    points=[(date(2026,1,1)+timedelta(days=i),100*1.006**i) for i in range(10)]
    rows=ledger.macro_changes(points,'DXY',5,{'unit':'percent','daily':[1,1.5],'five_observations':[2,3]},date(2026,1,8),date(2026,2,1))
    assert rows and all(r['level']==2 and r['candidate_transition'] is None for r in rows)


def test_absent_months_are_reported_without_creating_fictional_release_events():
    rows=[{'metric':'A','reference_period':'2025-09'}, {'metric':'A','reference_period':'2025-11'},
          {'metric':'B','reference_period':'2025-09'}, {'metric':'B','reference_period':'2025-10'}, {'metric':'B','reference_period':'2025-11'}]
    assert ledger.absent_release_periods(rows,['A','B'])=={'A':['2025-10'],'B':[]}
    assert len(rows)==5 and all('date' not in r for r in rows)


def test_three_month_inflation_compounds_actual_months_and_allows_deflation():
    result=ledger.three_month_inflation({'2026-07':.2,'2026-08':.4,'2026-09':.6},'2026-09')
    factor=1.002*1.004*1.006
    assert result['cumulative_percent']==pytest.approx((factor-1)*100)
    assert result['annualized_percent']==pytest.approx((factor**4-1)*100)
    assert result['monthly_mean_percent']==pytest.approx(.4)
    assert ledger.three_month_inflation({'2026-07':-.1,'2026-08':0,'2026-09':-.1},'2026-09')['annualized_percent']<0


def test_three_month_inflation_never_substitutes_three_noncontiguous_observations():
    result=ledger.three_month_inflation({'2025-09':.2,'2025-12':.1,'2026-01':.3},'2026-01')
    assert result['months']==['2025-11','2025-12','2026-01'] and result['annualized_percent'] is None
