from copy import deepcopy
from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from audit_macro_notice_inputs import audit, eligibility, movement

def row(**changes):
    r={'observation_id':'x','metric':'US10Y','source':20,'provider_identity':'US10YT','frequency':'quote',
       'observation_date':'2026-10-19','source_at':'2026-10-19T12:00:00Z','first_seen_at':'2026-10-19T14:30:00Z','received_at':'2026-10-19T14:30:01Z',
       'value':'-0.1','unit':'percent','baseline_value':None,'published_day_change_pp':'0.1'}
    return {**r,**changes}

def payload(rows):
    return {'transaction_read_only':'on','captured_at':'2026-10-19T15:20:31Z','window_start':'2026-10-16T15:20:31Z','observations':rows,'notices':[]}

def test_delayed_yield_is_a_valid_move_but_clock_ineligible_at_first_receipt():
    r=row()
    assert movement(r)['change']==10 and movement(r)['level']==1
    assert eligibility(r)['clock_reason']=='source_age_over_90min'
    report,facts=audit(payload([r]))
    assert report['source_date_today_band_qualified_rows']==1
    assert report['source_date_today_band_qualified_clock_eligible_rows']==0
    assert report['actual_macro_notice_count_in_capture_window']==0

def test_unit_and_published_change_are_not_inferred_from_price_direction():
    assert movement(row(value='-0.2',published_day_change_pp='-0.2'))['change']==-20
    assert movement(row(published_day_change_pp=None,value='0',baseline_value='-0.1'))['change']==10
    assert not movement(row(unit='index_points'))['available']
    assert not movement(row(published_day_change_pp=None,baseline_value=None))['available']

def test_oil_baseline_and_magnitude_do_not_imply_a_price_prediction():
    r=row(metric='BRENT',unit='usd_per_barrel',value='103',baseline_value='100',published_day_change_pp=None)
    assert movement(r)['change']==3 and movement(r)['level']==1
    assert movement({**r,'value':'95'})['level']==2
    assert not movement({**r,'value':'-1'})['available']

def test_source_clock_must_precede_receipt_and_use_new_york_source_date():
    assert eligibility(row(source_at='2026-10-19T14:31:00Z'))['clock_reason']=='source_clock_after_receipt'
    r=row(source_at='2026-10-19T03:55:00Z',first_seen_at='2026-10-19T04:05:00Z',received_at='2026-10-19T04:05:01Z',observation_date='2026-10-18')
    assert eligibility(r)['clock_reason']=='other_source_date'
    assert eligibility(row(source_at=None))['clock_reason']=='missing_source_clock'

def test_date_only_daily_is_not_assigned_a_quote_clock_or_age():
    r=row(frequency='daily',source_at=None,observation_date='2026-10-16')
    assert eligibility(r)['clock_eligible'] and eligibility(r)['source_age_seconds_at_receipt'] is None
    assert eligibility({**r,'received_at':'2026-10-18T14:30:00Z','first_seen_at':'2026-10-18T14:29:00Z'})['clock_reason']=='weekend_receipt'
    assert eligibility({**r,'observation_date':'2026-10-01'})['clock_reason']=='daily_older_than_5_calendar_days'

def test_duplicate_receipts_and_future_snapshot_data_are_not_silently_counted():
    with pytest.raises(ValueError,match='Duplicate'):audit(payload([row(),row()]))
    with pytest.raises(ValueError,match='after snapshot'):audit(payload([row(received_at='2026-10-19T16:00:00Z')]))
    with pytest.raises(ValueError,match='read-only'):audit({**payload([row()]),'transaction_read_only':'off'})

def test_invalid_numbers_and_naive_clocks_are_rejected():
    with pytest.raises(ValueError,match='Non-finite'):movement(row(value='NaN'))
    with pytest.raises(ValueError,match='timezone'):eligibility(row(source_at='2026-10-19T12:00:00'))

def test_latest_source_clock_wins_over_later_receipt_of_older_source_fact():
    newer=row(observation_id='newer',source_at='2026-10-19T14:00:00Z')
    older=row(observation_id='older',source_at='2026-10-19T13:00:00Z',first_seen_at='2026-10-19T15:00:00Z',received_at='2026-10-19T15:00:01Z')
    p=payload([newer,older]);unchanged=deepcopy(p)
    report,_=audit(p)
    assert report['streams'][0]['latest_observation_id']=='newer'
    assert p==unchanged
