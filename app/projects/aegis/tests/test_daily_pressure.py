import json
from datetime import date, timedelta
import pytest
from aegis.domain.daily_pressure import advance,canonical_daily,vix_input
from aegis.domain.us_cash_calendar import is_cash_session


def bars(n=90):
    day=date(2025,1,2);result=[]
    while len(result)<n:
        if is_cash_session(day):
            i=len(result)
            result.append(dict(metric='SPX',source='fred',provider_identity='SP500',frequency='daily',
                unit='index_points',observation_id=f'{i:064x}',observation_date=day.isoformat(),
                first_seen_at='2026-10-18T00:00:00Z',received_at='2026-10-18T00:00:00Z',source_at=None,
                value=100+(i%2)*.1))
        day+=timedelta(days=1)
    return result


def replay(rows,checkpoint=None):
    events=[]
    for bar in rows:
        checkpoint,new=advance(checkpoint,bar,asset='SPX');events+=new
    return checkpoint,events


def test_json_restart_and_unchanged_tick_equal_uninterrupted_calculation():
    rows=bars();rows[75]['value']=98.9;rows[76]['value']=95
    full,events=replay(rows)
    part,first=replay(rows[:76]);part=json.loads(json.dumps(part))
    resumed,rest=replay(rows[76:],part)
    assert resumed==full and first+rest==events
    same,new=advance(full,rows[-1],asset='SPX')
    assert same==full and new==[]
    assert sum(e['transition']=='UPGRADE' for e in events)==1


def test_gaps_revisions_quotes_and_etfs_cannot_advance_completed_state():
    rows=bars();state,_=replay(rows[:70])
    with pytest.raises(ValueError,match='Missing cash session'):advance(state,rows[71],asset='SPX')
    changed={**rows[69],'observation_id':'f'*64}
    with pytest.raises(ValueError,match='explicit replay'):advance(state,changed,asset='SPX')
    with pytest.raises(ValueError,match='identity'):advance(state,{**rows[70],'frequency':'quote'},asset='SPX')
    with pytest.raises(ValueError,match='identity'):advance(state,{**rows[70],'metric':'SPY'},asset='SPX')
    assert state['session']==rows[69]['observation_date']


def test_canonical_versions_have_real_receipt_and_completed_session_limits():
    rows=bars(3)
    revised={**rows[0],'value':90,'observation_id':'e'*64,'first_seen_at':'2026-10-18T03:00:00Z','received_at':'2026-10-18T04:00:00Z'}
    at='2026-10-18T03:30:00Z'
    selected=canonical_daily(rows+[revised], 'SPX',completed_session=rows[1]['observation_date'],as_of=at)
    assert len(selected)==2 and selected[0]['value']==100
    assert canonical_daily(rows+[revised], 'SPX',completed_session=rows[1]['observation_date'],as_of='2026-10-18T05:00:00Z')[0]['value']==90


def test_sandy_closure_and_non_cash_observations_are_excluded():
    rows=bars(1)
    closed={**rows[0],'observation_date':'2012-10-29'}
    assert not is_cash_session(date(2012,10,29)) and not is_cash_session(date(2012,10,30))
    assert canonical_daily([closed],'SPX',completed_session='2026-10-16',as_of='2026-10-18T05:00:00Z')==[]


def test_vix_uses_prior_session_with_registered_tolerance_and_no_future():
    rows=[dict(observation_date=d,observation_id=str(i),value=v) for i,(d,v) in enumerate([('2026-10-08',15),('2026-10-09',18),('2026-10-12',30)])]
    x=vix_input(rows,'2026-10-09')
    assert x['change']==3 and x['observation_ids']==['0','1']
    assert vix_input(rows,'2026-10-16') is None


def test_first_loss_after_zero_prior_variance_keeps_reference_signal_without_nonfinite_json():
    rows=bars(70)
    for row in rows:row['value']=100.
    rows[-1]['value']=99.9
    state,events=replay(rows)
    assert state['lifecycle']['active'] and events[-1]['transition']=='OPEN'
    assert state['prior_sigma']==0 and state['cusum_before_reset'] is None
    json.dumps(state,allow_nan=False)
