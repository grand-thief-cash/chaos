from copy import deepcopy
from aegis.application.us_risk_overview import compose_overview

def ft_row(change=-.017):
    return {'metric':'US10Y','source':'ft','provider_identity':'US10YT','frequency':'quote',
        'observation_date':'2026-10-16','source_at':'2026-10-16T21:05:00Z',
        'received_at':'2026-10-18T11:30:00Z','value':5.08,'unit':'percent',
        'published_day_change_pp':change,'baseline_value':None,
        'raw_payload':{'declared_delay_minutes':20}}

def macro(rows):
    view=compose_overview(as_of='2026-10-18T12:00:00Z',expected_session='2026-10-16',release_journal=[],
        quotes={},daily_states=[],macro_observations=rows)
    return next(x for x in view['macro_factors'] if x['code']=='US10Y')

def test_published_pp_to_bp_without_inventing_previous_close():
    row=ft_row();saved=deepcopy(row)
    view=macro([row])
    assert view['change']=={'value':-1.7,'unit':'bp','baseline_kind':'published_day_change','baseline':None}
    assert view['latest']['declared_delay_minutes']==20 and row==saved

def test_zero_change_remains_a_fact_and_other_sources_are_not_subtracted():
    assert macro([ft_row(0)])['change']['value']==0
    daily={'metric':'US10Y','source':'fred','provider_identity':'DGS10','frequency':'daily',
        'observation_date':'2026-10-16','received_at':'2026-10-18T11:30:00Z','value':5.09,'unit':'percent'}
    result=macro([daily,ft_row(None)])
    assert result['latest']['source']=='ft' and result['change'] is None
    assert macro([daily])['latest']['source']=='fred'
