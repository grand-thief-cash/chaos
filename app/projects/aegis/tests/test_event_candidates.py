from datetime import datetime,timezone,timedelta
import pytest
import httpx
from aegis.domain.event_candidates import candidates
from aegis.application.us_event_worker import USFactEventWorker

AT='2026-10-16T15:00:00Z'


def quote(metric='SPX',value=98):
    return dict(observation_id=metric+'q',metric=metric,frequency='quote',value=value,baseline_value=100,baseline_kind='previous_close',
        observation_date='2026-10-16',source_at=AT,first_seen_at=AT,received_at=AT)


def release(metric='CPI_HEADLINE_MOM_SA',scheduled='2026-10-16T15:10:00Z',actual=None,consensus=.2,observed=AT,oid='r'):
    return dict(observation_id=oid,event_key=metric+'|'+scheduled,metric=metric,source='baidu',scheduled_at=scheduled,
        actual=actual,consensus=consensus,previous=.1,reference_period='2026-09',first_seen_at=observed,received_at=observed)


def test_quote_pressure_independent_of_cpi_and_etfs_and_baseline_missing():
    inputs=[quote(),quote('NDX',98.4),quote('SOXX',94),{**quote(),'observation_id':'no-prior','baseline_value':None}]
    result=candidates(inputs,[],AT)
    assert len(result)==2 and {r['observation_id'] for r in result}=={'SPXq','NDXq'}


def test_weekend_or_preopen_quotes_do_not_broadcast_last_session_archives():
    assert candidates([quote()],[],'2026-10-18T04:00:00Z')==[]
    assert candidates([quote()],[],'2026-10-16T12:00:00Z')==[]


def test_cpi_prepare_one_per_event_across_metrics_and_independent_of_market_hours():
    result=candidates([], [release(),release('CPI_CORE_MOM_SA')],AT)
    assert len(result)==1 and result[0]['kind']=='CPI_PREPARE'


def test_zero_actual_kept_and_late_ingested_forecast_not_preconsensus():
    planned='2026-10-16T14:30:00Z'
    prior=release(scheduled=planned,observed='2026-10-16T14:20:00Z',oid='prior')
    actual=release(scheduled=planned,actual=0,observed='2026-10-16T14:31:00Z',oid='actual')
    result=candidates([],[prior,actual],AT)
    assert result[0]['observation_id']=='actual' and result[0]['consensus_observation_id']=='prior'
    prior['received_at']='2026-10-16T14:32:00Z'
    assert candidates([],[prior,actual],AT)[0]['consensus_observation_id'] is None


def test_old_actual_archive_is_not_live_notice_but_true_new_source_update_can_be_selected():
    a=release(scheduled='2026-10-14T12:30:00Z',actual=.2,observed='2026-10-14T12:31:00Z',oid='old')
    assert candidates([],[a],AT)==[]
    b={**a,'observation_id':'revision','actual':.3,'first_seen_at':AT,'received_at':AT}
    assert candidates([],[a,b],AT)[0]['observation_id']=='revision'


def test_combined_payroll_months_both_selected_without_guessing_monthless_forecast():
    planned='2026-10-16T14:30:00Z'
    a=release('NFP_PAYROLL_CHANGE_SA',planned,-105,None,'2026-10-16T14:31:00Z','older')
    a['reference_period']='2026-08'
    b={**a,'reference_period':'2026-09','actual':64,'observation_id':'newer'}
    prior={**a,'reference_period':None,'actual':None,'consensus':90,'observation_id':'prior',
           'first_seen_at':'2026-10-16T14:20:00Z','received_at':'2026-10-16T14:20:00Z'}
    result=candidates([],[prior,b,a],AT)
    assert {r['observation_id'] for r in result}=={'older','newer'}
    assert all(r['kind']=='ECON_ACTUAL' and r['consensus_observation_id'] is None for r in result)


@pytest.mark.asyncio
async def test_worker_keeps_stock_inputs_on_cpi_failure_and_success_cache_does_not_replace_server_dedup():
    posted=[]
    def handler(request):
        if request.method=='POST':posted.append(request.content);return httpx.Response(200,json={'inserted':1,'data':[]})
        if 'releases' in request.url.path:return httpx.Response(503)
        return httpx.Response(200,json={'data':[quote()],'has_more':False})
    worker=USFactEventWorker('http://source',transport=httpx.MockTransport(handler))
    first=await worker.tick(AT);second=await worker.tick(AT)
    assert first['inserted']==1 and len(posted)==1 and 'cpi_releases' in second['errors']
