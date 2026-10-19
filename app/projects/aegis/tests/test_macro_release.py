from datetime import datetime,timezone
from copy import deepcopy
import pytest
from aegis.domain.macro_release import observation,parse_baidu,parse_forexfactory,append_vintages,release_view,percentage

AT='2026-10-14T12:30:00+00:00'


def obs(actual=None,consensus=.2,received='2026-10-14T12:29:00+00:00'):
    return observation('CPI_CORE_MOM_SA',AT,received,'baidu',actual,consensus,.3,'2026-09')


def test_identity_does_not_confuse_nsa_monthly_or_index_with_sa_monthly():
    row={'region':'美国','date':'2026-10-14','time':'20:30','pubVal':'0.3','indicateVal':'0.2','formerVal':'0.3'}
    payload={'ResultCode':0,'Result':{'calendarInfo':[{'list':[
        {**row,'title':'美国9月核心CPI月率季调后(%)'},
        {**row,'title':'美国9月CPI月率未季调(%)'},
        {**row,'title':'美国9月核心CPI读数季调后'}]}]}}
    parsed=parse_baidu(payload,'2026-10-14T12:30:03+00:00')
    assert len(parsed)==1 and parsed[0]['metric']=='CPI_CORE_MOM_SA'
    assert parsed[0]['scheduled_at']==AT and parsed[0]['reference_period']=='2026-09'


def test_zero_and_negative_actuals_are_valid_percentages():
    assert percentage('0%')==0. and percentage('-0.1')==-.1
    assert percentage('--') is None
    with pytest.raises(ValueError):percentage('NaN')


def test_export_is_forecast_only_and_winter_offset_is_preserved():
    f=parse_forexfactory([{'country':'USD','title':'Core CPI m/m','date':'2026-11-10T08:30:00-05:00',
        'forecast':'0%','previous':'0.3%','actual':'9.9%'}],'2026-11-09T12:00:00+00:00')[0]
    assert f['scheduled_at']=='2026-11-10T13:30:00+00:00' and f['actual'] is None
    assert f['consensus']==0. and f['reference_period'] is None


def test_unchanged_poll_does_not_advance_first_seen_or_quiet_time():
    a=obs();b={**a,'received_at':'2026-10-14T12:29:30+00:00'}
    history=append_vintages([], [a]);new=append_vintages(history,[b])
    assert new==history and len(new)==1


def test_post_release_consensus_cannot_be_backfilled_into_the_past():
    a=obs(.3,.2,'2026-10-14T12:30:03+00:00')
    h=append_vintages([], [a]);v=release_view(h,a['event_key'],'2026-10-14T12:31:00+00:00')
    assert v['actual']==.3 and v['pre_release_consensus'] is None and v['surprise_pp'] is None
    assert v['published_consensus']==.2


def test_strict_pre_release_cutoff_and_negative_surprise():
    a=obs(None,.2);b=obs(0.,.9,'2026-10-14T12:30:00+00:00')
    h=append_vintages([], [a,b]);v=release_view(h,a['event_key'],'2026-10-14T12:31:00+00:00')
    assert v['pre_release_consensus']==.2 and v['surprise_pp']==-.2


def test_revision_and_reversion_preserve_original_asof_assessment():
    a=obs();b=obs(.3,.2,'2026-10-14T12:30:03+00:00')
    c=obs(.4,.2,'2026-10-14T12:35:00+00:00');d=obs(.3,.2,'2026-10-14T12:40:00+00:00')
    first=append_vintages([], [a,b]);saved=deepcopy(first)
    later=append_vintages(first,[c,d])
    assert first==saved and len(later)==4
    assert release_view(later,a['event_key'],'2026-10-14T12:31:00+00:00')['actual']==.3
    assert release_view(later,a['event_key'],'2026-10-14T12:41:00+00:00')['actual_revision_count']==2
    assert release_view(later,a['event_key'],'2026-10-14T12:41:00+00:00')['actual_first_seen_at']==b['received_at']


def test_values_present_before_schedule_are_not_announced_as_released():
    a=obs(.3);h=append_vintages([], [a])
    assert release_view(h,a['event_key'],'2026-10-14T12:29:30+00:00')['state']=='SCHEDULED'


def test_same_zero_before_and_after_schedule_needs_a_new_post_schedule_capture():
    a=obs(0.);b={**a,'received_at':'2026-10-14T12:30:03+00:00'}
    h=append_vintages([], [a,b])
    v=release_view(h,a['event_key'],'2026-10-14T12:31:00+00:00')
    assert len(h)==2 and v['actual']==0.
    assert v['actual_first_seen_at']==b['received_at']


def test_capture_before_schedule_but_ingested_after_cannot_be_prior_consensus():
    prior=append_vintages([], [obs(None,.2)])[0]
    prior['received_at']='2026-10-14T12:30:10+00:00'
    actual=append_vintages([], [obs(.3,.2,'2026-10-14T12:30:03+00:00')])[0]
    actual['received_at']='2026-10-14T12:30:11+00:00'
    v=release_view([prior,actual],prior['event_key'],'2026-10-14T12:31:00+00:00')
    assert v['published_consensus']==.2 and v['pre_release_consensus'] is None
    assert v['actual_available_at']=='2026-10-14T12:30:11+00:00'


def test_asof_excludes_a_capture_not_yet_ingested():
    row=append_vintages([], [obs(.3,.2,'2026-10-14T12:30:03+00:00')])[0]
    row['received_at']='2026-10-14T12:31:00+00:00'
    assert release_view([row],row['event_key'],'2026-10-14T12:30:30+00:00') is None


def test_late_ingestion_cannot_confirm_a_prefilled_actual():
    row=append_vintages([], [obs(0.)])[0]
    row['received_at']='2026-10-14T12:31:00+00:00'
    v=release_view([row],row['event_key'],'2026-10-14T12:32:00+00:00')
    assert v['state']=='SCHEDULED' and v['actual'] is None


def test_combined_months_are_not_revisions_and_unassigned_forecast_is_not_surprise():
    from aegis.domain.macro_release import release_views
    forecast=observation('NFP_PAYROLL_CHANGE_SA',AT,'2026-10-14T12:29:00+00:00',
                         'forexfactory',None,90,133)
    older={**obs(-105,None,'2026-10-14T12:30:03+00:00'),'metric':'NFP_PAYROLL_CHANGE_SA',
           'event_key':forecast['event_key'],'reference_period':'2026-08','source':'eastmoney'}
    newer={**older,'reference_period':'2026-09','actual':64}
    h=append_vintages([], [forecast,newer,older]);again=append_vintages(h,[older,newer])
    assert len(h)==3 and again==h
    views=release_views(h,'2026-10-14T12:31:00+00:00')
    assert len(views)==2 and [v['actual'] for v in views]==[-105,64]
    assert all(v['actual_revision_count']==0 and v['surprise_value'] is None for v in views)
    current=release_view(h,forecast['event_key'],'2026-10-14T12:31:00+00:00')
    assert current['actual']==64 and current['reference_period']=='2026-09'


def test_known_month_forecast_and_revision_stay_with_their_month():
    from aegis.domain.macro_release import release_views
    prior={**obs(),'reference_period':'2026-08'}
    older={**obs(.3,.2,'2026-10-14T12:30:03+00:00'),'reference_period':'2026-08'}
    newer=obs(.6,None,'2026-10-14T12:30:03+00:00')
    revision={**older,'actual':.4,'received_at':'2026-10-14T12:35:00+00:00'}
    h=append_vintages([], [prior,older,newer,revision])
    views=release_views(list(reversed(h)),'2026-10-14T12:36:00+00:00')
    a,b=views
    assert a['reference_period']=='2026-08' and a['surprise_value']==.2 and a['actual_revision_count']==1
    assert b['reference_period']=='2026-09' and b['surprise_value'] is None and b['actual_revision_count']==0
