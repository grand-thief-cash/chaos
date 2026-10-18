from datetime import datetime, timezone
import pytest
from aegis.domain.macro_changes import movement
from aegis.domain.event_candidates import candidates
from aegis.domain.macro_release import release_view
from aegis.application.us_risk_overview import compose_overview

AT='2026-10-16T15:00:00Z'


def release(metric, scheduled, actual, oid):
    return {'metric':metric,'event_key':metric+'|'+scheduled,'observation_id':oid,'source':'baidu',
            'scheduled_at':scheduled,'first_seen_at':AT,'received_at':AT,'actual':actual,
            'consensus':None,'previous':0,'reference_period':'2026-09'}


def test_macro_candidate_is_independent_of_market_hours_and_release_failure():
    at='2026-10-16T11:00:00Z'
    row={'metric':'US10Y','observation_id':'rate','source_at':at,'first_seen_at':at,'received_at':at}
    assert candidates([row],[],at)==[{'kind':'MACRO_CHANGE','observation_id':'rate','evaluated_at':'2026-10-16T11:00:00+00:00','ruleset_version':'MACRO_CHANGES_V1'}]


@pytest.mark.parametrize('change,level,direction',[(10,1,'UP'),(-20,2,'DOWN'),(0,0,'UNCHANGED')])
def test_rate_movement_levels_keep_direction_and_unit(change,level,direction):
    row=movement('US10Y',{'value':change,'unit':'bp'})
    assert row['level']==level and row['direction']==direction
    assert movement('US10Y',{'value':change,'unit':'percent'}) is None


def test_employment_actual_units_do_not_turn_count_surprise_into_percentage_points():
    scheduled='2026-10-16T14:30:00Z'
    row=release('NFP_PAYROLL_CHANGE_SA',scheduled,29,'actual')
    prior={**row,'observation_id':'prior','actual':None,'consensus':90,'first_seen_at':'2026-10-16T14:20:00Z','received_at':'2026-10-16T14:20:00Z'}
    view=release_view([prior,row],row['event_key'],AT)
    assert view['surprise_value']==-61 and view['surprise_unit']=='thousand_persons' and view['surprise_pp'] is None


def test_cpi_and_employment_latest_are_independent_in_candidates_and_overview():
    cpi=release('CPI_HEADLINE_YOY_NSA','2026-10-14T12:30:00Z',3.7,'cpi')
    nfp=release('NFP_PAYROLL_CHANGE_SA','2026-10-16T14:30:00Z',29,'nfp')
    out=compose_overview(as_of=AT,expected_session='2026-10-16',release_journal=[cpi,nfp],quotes={},daily_states=[],macro_observations=[])
    assert out['macro_factors'][0]['releases'][0]['metric']=='CPI_HEADLINE_YOY_NSA'
    assert out['employment']['releases'][0]['metric']=='NFP_PAYROLL_CHANGE_SA'
    assert [r['kind'] for r in candidates([],[cpi,nfp],AT)]==['ECON_ACTUAL']


def test_same_time_cpi_and_employment_preparations_are_separate():
    rows=[release('CPI_HEADLINE_YOY_NSA','2026-10-16T15:10:00Z',None,'cpi'),
          release('NFP_PAYROLL_CHANGE_SA','2026-10-16T15:10:00Z',None,'nfp')]
    assert {r['kind'] for r in candidates([],rows,AT)}=={'CPI_PREPARE','ECON_PREPARE'}


def test_previous_payroll_revision_is_an_update_even_if_current_payroll_is_unchanged():
    initial=release('NFP_PAYROLL_CHANGE_SA','2026-10-14T12:30:00Z',29,'first')
    initial.update(first_seen_at='2026-10-14T12:31:00Z',received_at='2026-10-14T12:31:00Z',previous=133)
    revision={**initial,'observation_id':'revision','previous':134,'first_seen_at':AT,'received_at':AT}
    view=release_view([initial,revision],initial['event_key'],AT)
    assert view['actual_revision_count']==0 and view['previous_revision_count']==1
    assert candidates([],[initial,revision],AT)[0]['observation_id']=='revision'
