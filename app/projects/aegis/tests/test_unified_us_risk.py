from copy import deepcopy
import pytest
import httpx
from aegis.domain.unified_us_risk import summarize,volatility
from aegis.domain.macro_release import utc_time
from aegis.application.us_risk_service import USRiskService
from aegis.api import create_app
from aegis.config import AppConfig,DomesticMarketConfig,IndexConfig

AT='2026-11-06T16:00:00Z'
CAL={'completed_session':'2026-11-05','quote_session':'2026-11-06','stage':'OPEN'}
def channels(active=False,session='2026-11-05'):
 return [dict(asset=a,daily_state=dict(session=session,active=active,level=2 if active else 0,phase='PRESSURE' if active else 'INACTIVE',warmup=False),quote=None) for a in ('SPX','NDX','SOX')]
def vix(day='2026-11-05',value=28.18,source='cboe'):
 return dict(metric='VIX',frequency='daily',source=source,provider_identity='VIX' if source=='cboe' else 'VIXCLS',observation_date=day,value=value,unit='index_points',received_at='2026-11-06T12:00:00Z',first_seen_at='2026-11-06T12:00:00Z')

def test_stale_high_survives_bounce_and_displays_evidence_date():
 c=channels(True,'2026-11-04');original=deepcopy(c)
 s=summarize(c,CAL,AT,vix_rows=[vix()])
 assert s['level']=='HIGH' and s['data_status']=='DEGRADED'
 assert all(e['session']=='2026-11-04' for e in s['evidence'])
 assert s['forecast_probability'] is None and c==original

def test_missing_or_warmup_cannot_be_normal():
 assert summarize([],CAL,AT)['level']=='UNKNOWN'
 c=channels();c[0]['daily_state']['warmup']=True
 s=summarize(c,{**CAL,'stage':'CLOSED'},AT,vix_rows=[vix()])
 assert s['level']=='UNKNOWN' and 'SPX' in s['missing_assets']

def test_no_current_quote_degrades_open_market_but_not_closed_market():
 assert summarize(channels(),CAL,AT,vix_rows=[vix()])['level']=='UNKNOWN'
 assert summarize(channels(),{**CAL,'stage':'CLOSED'},AT,vix_rows=[vix()])['level']=='NORMAL'

def test_session_shock_remains_after_bounce_and_not_after_finalized_recovery():
 event=dict(kind='INTRADAY',asset='NDX',source_session='2026-11-06',received_at=AT,notice_id='shock',evidence={'level':2})
 s=summarize(channels(),CAL,AT,events=[event]);assert s['level']=='HIGH'
 s=summarize(channels(session='2026-11-06'),{**CAL,'completed_session':'2026-11-06','stage':'CLOSED'},AT,events=[event])
 assert not s['evidence']

def test_old_or_future_events_do_not_create_current_pressure():
 for day,received in [('2026-11-05',AT),('2026-11-06','2026-11-07T00:00:00Z')]:
  event=dict(kind='INTRADAY',asset='NDX',source_session=day,received_at=received,notice_id='x',evidence={'level':2})
  assert not summarize(channels(),CAL,AT,events=[event])['evidence']

def test_only_valid_fresh_quotes_can_create_live_pressure():
 c=channels();c[0].update(quote=dict(observation_date='2026-11-06',source_at='2026-11-06T15:59:00Z',received_at=AT,first_seen_at=AT,observation_id='q',change_pct=-2.1),has_current_session_quote=True,quote_daily_pressure=True,quote_acute_pressure=True)
 assert summarize(c,CAL,AT)['level']=='HIGH'
 c[0]['quote']['source_at']='2026-11-06T15:00:00Z'
 assert summarize(c,CAL,AT)['level']=='UNKNOWN'

def test_vix_same_source_baseline_and_future_exclusion():
 rows=[vix('2026-11-04',16.61),vix(),vix('2026-11-04',99,'fred')]
 s=volatility(rows,utc_time(AT),'2026-11-05');assert s['change_points']==pytest.approx(11.57)
 assert s['change_pct']==pytest.approx(11.57/16.61*100)
 rows[-1]=dict(vix(value=90),received_at='2026-11-07T00:00:00Z')
 assert volatility(rows,utc_time(AT),'2026-11-05')['latest']['value']==28.18

def test_newer_fred_vix_is_not_hidden_by_old_cboe():
 s=volatility([vix('2026-11-04',16.61),vix(source='fred')],utc_time(AT),'2026-11-05')
 assert s['status']=='CURRENT' and s['latest']['source']=='fred' and s['change_points'] is None

def test_vix_spike_does_not_invent_unvalidated_price_risk():
 s=summarize(channels(),{**CAL,'stage':'CLOSED'},AT,vix_rows=[vix(value=90)])
 assert s['level']=='NORMAL' and not s['evidence']

def test_recovering_keeps_risk_visible_and_input_errors_never_clear_high():
 c=channels(True)
 for x in c:x['daily_state']['phase']='RECOVERING'
 assert summarize(c,CAL,AT)['level']=='RECOVERING'
 c[0]['daily_state']['phase']='PRESSURE'
 assert summarize(c,CAL,AT,source_errors={'observations':'HTTPStatusError'})['level']=='HIGH'

@pytest.mark.asyncio
async def test_signal_route_get_only_no_store_future_rejected_and_partial_failure():
 def handler(request):
  assert request.method=='GET'
  if 'observations/latest' in request.url.path:return httpx.Response(503)
  return httpx.Response(200,json={'data':[],'has_more':False})
 cfg=AppConfig(domestic_market=DomesticMarketConfig(indices=[IndexConfig(exchange='SH',symbol='000300',name='CSI300')]))
 app=create_app(cfg);app.state.us_risk_service=USRiskService('http://inputs',transport=httpx.MockTransport(handler))
 async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://aegis') as c:
  response=await c.get('/api/v1/risk/us/signal',params={'as_of':AT})
  assert response.status_code==200 and response.headers['cache-control']=='no-store'
  assert response.json()['level']=='UNKNOWN' and response.json()['data_status']=='DEGRADED'
  old=await c.get('/api/v1/risk/us/notices',params={'as_of':AT})
  new=await c.get('/api/v1/risk/us/notices',params={'as_of':AT,'risk_signal':True})
  assert 'risk_signal' not in old.json() and new.json()['risk_signal']['level']=='UNKNOWN'
  assert (await c.get('/api/v1/risk/us/signal',params={'as_of':'2099-01-01T00:00:00Z'})).status_code==422


def test_pressure_evidence_reports_actual_decline_and_episode_drawdown():
 c=channels(True);c[0]['daily_state'].update(daily_return_pct=-4.35,close=95.,anchor=100.,episode_id='episode')
 e=summarize(c,CAL,AT)['evidence'][0]
 assert e['change_pct']==-4.35 and e['drawdown_pct']==pytest.approx(-5.) and e['episode_id']=='episode'

def test_independent_vix_direction_uses_existing_change_threshold():
 rising=volatility([vix('2026-11-04',16.61),vix()],utc_time(AT),'2026-11-05')
 falling=volatility([vix('2026-11-04',28.18),vix(value=25.64)],utc_time(AT),'2026-11-05')
 assert rising['signal']=='RISING_SHARPLY' and falling['signal']=='FALLING_SHARPLY'
