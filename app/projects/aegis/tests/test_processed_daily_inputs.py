from copy import deepcopy
import pytest
from aegis.domain.processed_daily_inputs import validate_processed_inputs
from aegis.domain.daily_pressure import vix_input

def row(identity,day='2026-10-15',value=100,metric='SPX',source='fred',provider='SP500'):
    return dict(observation_id=identity,metric=metric,source=source,provider_identity=provider,frequency='daily',unit='index_points',observation_date=day,value=value)

def checkpoint(rows,vix=None):
    return dict(recent_closes=[dict(session=r['observation_date'],value=r['value'],observation_id=r['observation_id']) for r in rows],vix_input=vix)

def test_metadata_only_new_version_preserves_original_checkpoint_and_evidence():
    original=row('old');updated={**original,'observation_id':'enriched','baseline_value':99,'baseline_kind':'previous_source_observation'}
    state=checkpoint([original]);saved=deepcopy(state)
    validate_processed_inputs(state,[updated],[original,updated])
    assert state==saved and state['recent_closes'][0]['observation_id']=='old'

@pytest.mark.parametrize('change',[{'value':99},{'source':'other'},{'provider_identity':'ETF'},{'unit':'usd_per_share'},{'observation_date':'2026-10-16'}])
def test_actual_close_or_identity_change_requires_explicit_replay(change):
    original=row('old');updated={**original,'observation_id':'revision',**change}
    with pytest.raises(ValueError,match='explicit replay'):
        validate_processed_inputs(checkpoint([original]),[updated],[original,updated])

def test_missing_original_or_completed_bar_does_not_become_accepted_metadata():
    original=row('old');updated={**original,'observation_id':'new'}
    for bars,raw in [([updated],[updated]),([],[original])]:
        with pytest.raises(ValueError,match='explicit replay'):validate_processed_inputs(checkpoint([original]),bars,raw)

def test_vix_baseline_metadata_versions_are_equivalent_but_absolute_revisions_are_not():
    bars=[row('a','2026-10-14'),row('b','2026-10-15')]
    old=[row('v1','2026-10-13',20,'VIX','cboe','VIX'),row('v2','2026-10-14',21,'VIX','cboe','VIX')]
    enriched=[{**r,'observation_id':r['observation_id']+'new','baseline_value':19} for r in old]
    state=checkpoint(bars,vix_input(old,'2026-10-14'));before=deepcopy(state)
    validate_processed_inputs(state,bars,bars,vix_bars=enriched,vix_observations=old+enriched)
    assert state==before
    changed=[{**r,'value':r['value']+1} for r in enriched]
    with pytest.raises(ValueError,match='Revised VIX'):
        validate_processed_inputs(state,bars,bars,vix_bars=changed,vix_observations=old+changed)

def test_late_vix_addition_and_source_switch_require_replay():
    bars=[row('a','2026-10-14'),row('b','2026-10-15')]
    vix=[row('v1','2026-10-13',20,'VIX','cboe','VIX'),row('v2','2026-10-14',21,'VIX','cboe','VIX')]
    with pytest.raises(ValueError,match='Revised VIX'):
        validate_processed_inputs(checkpoint(bars),bars,bars,vix_bars=vix,vix_observations=vix)
    other=[{**r,'observation_id':r['observation_id']+'fred','source':'fred','provider_identity':'VIXCLS'} for r in vix]
    with pytest.raises(ValueError,match='Revised VIX'):
        validate_processed_inputs(checkpoint(bars,vix_input(vix,'2026-10-14')),bars,bars,vix_bars=other,vix_observations=vix+other)
