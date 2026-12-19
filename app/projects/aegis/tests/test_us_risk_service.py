import httpx
import pytest
from aegis.application.us_risk_service import USRiskService
from aegis.api import create_app
from aegis.config import AppConfig, DomesticMarketConfig, IndexConfig

ASOF='2026-10-18T04:00:00+00:00'


def price(metric='SPX', value=98., baseline=100.):
    return dict(metric=metric, source='tencent', provider_identity='.INX' if metric=='SPX' else '.NDX',
                frequency='quote', observation_date='2026-10-16', source_at='2026-10-16T20:00:00Z',
                first_seen_at=ASOF,received_at=ASOF,value=value,unit='index_points',
                baseline_value=baseline,baseline_kind='previous_close' if baseline is not None else '',baseline_date=None)


def transport(rows, *, fail_cpi=False):
    def handler(request):
        if '/daily-states/' in request.url.path or request.url.path.endswith('/notices') or request.url.path.endswith('/events'):
            return httpx.Response(200,json={'data':[],'has_more':False})
        if 'releases' in request.url.path:
            return httpx.Response(503) if fail_cpi else httpx.Response(200,json={'data':[],'has_more':False})
        return httpx.Response(200,json={'data':rows,'has_more':False})
    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_runtime_partial_source_does_not_suppress_independent_stock_pressure():
    service=USRiskService('http://inputs',transport=transport([price()],fail_cpi=True))
    result=await service.overview(ASOF)
    assert result['mode']=='RUNTIME_OBSERVATIONS' and result['market_pressure_scope']=='BROAD_INDEX_PRESSURE'
    assert len(result['macro_factors'])==6 and result['source_errors']['cpi_releases']=='HTTPStatusError'
    assert result['lifecycle_status']=='NOT_INITIALIZED'
    assert result['market_channels'][0]['daily_state'] is None


@pytest.mark.asyncio
async def test_missing_baseline_retains_price_without_claiming_no_floor_crossing():
    result=await USRiskService('http://inputs',transport=transport([price(baseline=None)])).overview(ASOF)
    assert result['market_channels'][0]['quote']['value']==98
    assert result['market_channels'][0]['quote']['change_pct'] is None
    assert result['market_pressure_scope']=='NO_CURRENT_COMPARABLE_CASH_QUOTES'


@pytest.mark.asyncio
async def test_signed_rates_use_bp_and_daily_freshness_uses_completed_session():
    at='2026-10-12T14:00:00+00:00'
    row=dict(metric='US2Y',source='eastmoney',provider_identity='EMG00001306',frequency='daily',
             observation_date='2026-10-09',source_at=None,first_seen_at='2026-10-10T12:00:00Z',received_at='2026-10-10T12:00:00Z',
             value=-.1,unit='percent',baseline_value=0.,baseline_kind='previous_source_observation',baseline_date='2026-10-08')
    old_quote=price();old_quote.update(source_at='2026-10-09T20:00:00Z',observation_date='2026-10-09',first_seen_at='2026-10-10T12:00:00Z',received_at='2026-10-10T12:00:00Z')
    result=await USRiskService('http://inputs',transport=transport([row,old_quote])).overview(at)
    yield_row=next(r for r in result['macro_factors'] if r['code']=='US2Y')
    assert yield_row['change']['value']==-10 and yield_row['change']['unit']=='bp'
    assert yield_row['status']=='CURRENT_SESSION' and yield_row['expected_observation_date']=='2026-10-09'
    assert not result['market_channels'][0]['has_current_session_quote']


@pytest.mark.asyncio
async def test_finalized_daily_does_not_include_in_progress_session():
    row=price();row.update(source='fred',frequency='daily',source_at=None,observation_date='2026-10-12',first_seen_at='2026-10-12T14:00:00Z',received_at='2026-10-12T14:00:00Z')
    result=await USRiskService('http://inputs',transport=transport([row])).overview('2026-10-12T14:00:00+00:00')
    assert not result['completed_market_observations'] and len(result['pending_daily_observations'])==1


@pytest.mark.asyncio
async def test_cpi_pagination_uses_frozen_asof_and_retains_all_pages():
    requests=[]
    def handler(request):
        if '/daily-states/' in request.url.path or request.url.path.endswith('/notices') or request.url.path.endswith('/events'):
            return httpx.Response(200,json={'data':[],'has_more':False})
        if 'releases' not in request.url.path:
            return httpx.Response(200,json={'data':[price()],'has_more':False})
        requests.append(dict(request.url.params))
        if 'offset' not in request.url.params:
            return httpx.Response(200,json={'data':[],'has_more':True,'as_of':ASOF,'next_offset':1})
        return httpx.Response(200,json={'data':[],'has_more':False})
    await USRiskService('http://inputs',transport=httpx.MockTransport(handler)).overview(ASOF)
    assert len(requests)==2 and requests[1]['offset']=='1' and requests[1]['as_of']==ASOF


@pytest.mark.asyncio
async def test_actual_new_route_and_old_macro_route_remain_registered():
    cfg=AppConfig(domestic_market=DomesticMarketConfig(indices=[IndexConfig(exchange='SH',symbol='000300',name='CSI300')]))
    app=create_app(cfg)
    app.state.us_risk_service=USRiskService('http://inputs',transport=transport([price()]))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://aegis') as client:
        response=await client.get('/api/v1/risk/us/overview',params={'as_of':ASOF})
        future=await client.get('/api/v1/risk/us/overview',params={'as_of':'2099-01-01T00:00:00Z'})
    assert response.status_code==200 and response.json()['input_access_mode']=='READ_ONLY_GET'
    assert future.status_code==422
    assert '/api/v1/risk/macro/overview' in {r.path for r in app.routes}


@pytest.mark.asyncio
async def test_weekly_context_is_opt_in_cached_and_does_not_freeze_latest_endpoint(monkeypatch):
    from datetime import datetime, timezone

    # Exercise the live cache path without depending on the host's trading day.
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 10, 21, 16, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr('aegis.application.us_risk_service.datetime', FixedClock)
    session = '2026-10-21'
    anchor = '2026-10-16'
    latest=price('BRENT',110.,100.)
    latest.update(metric='BRENT',source='eastmoney',provider_identity='112.B00Y',unit='usd_per_barrel',
        observation_date=session,source_at=session+'T12:00:00Z',first_seen_at=session+'T12:00:00Z',received_at=session+'T12:00:00Z')
    baseline={**latest,'value':100.,'observation_date':anchor,'source_at':anchor+'T12:00:00Z',
              'first_seen_at':anchor+'T12:00:00Z','received_at':anchor+'T12:00:00Z'}
    history=[]
    def handler(request):
        assert request.method=='GET'
        if request.url.path.endswith('/observations'):
            if request.url.params['metric'] == 'VIX':
                return httpx.Response(200, json={'data': [], 'has_more': False})
            history.append(dict(request.url.params))
            return httpx.Response(200,json={'data':[baseline],'has_more':False})
        if request.url.path.endswith('/observations/latest'):
            return httpx.Response(200,json={'data':[latest],'has_more':False})
        return httpx.Response(200,json={'data':[],'has_more':False})
    service=USRiskService('http://inputs',transport=httpx.MockTransport(handler))
    ordinary=await service.overview()
    assert 'macro_contexts' not in ordinary and not history
    first=await service.overview(include_macro_context=True)
    latest['value']=120.
    second=await service.overview(include_macro_context=True)
    assert [q['metric'] for q in history] == ['BRENT']
    assert second['risk_signal'] == first['risk_signal']
    assert next(c for c in first['macro_contexts'] if c['code']=='BRENT')['weekly']['value']==10
    assert next(c for c in second['macro_contexts'] if c['code']=='BRENT')['weekly']['value']==20
    assert all(c['status']=='MISSING_CURRENT' for c in second['macro_contexts'] if c['code']!='BRENT')


@pytest.mark.asyncio
async def test_context_failure_preserves_independent_current_market_facts():
    rows=[price(),dict(metric='BRENT',source='eastmoney',provider_identity='112.B00Y',frequency='quote',
        observation_date='2026-10-16',source_at='2026-10-16T20:00:00Z',first_seen_at=ASOF,received_at=ASOF,
        value=110.,unit='usd_per_barrel',baseline_value=100.,baseline_kind='previous_settlement')]
    def handler(request):
        assert request.method=='GET'
        if request.url.path.endswith('/observations'):return httpx.Response(503)
        if request.url.path.endswith('/observations/latest'):return httpx.Response(200,json={'data':rows,'has_more':False})
        return httpx.Response(200,json={'data':[],'has_more':False})
    result=await USRiskService('http://inputs',transport=httpx.MockTransport(handler)).overview(ASOF,include_macro_context=True)
    assert result['market_pressure_scope']=='BROAD_INDEX_PRESSURE'
    assert next(c for c in result['macro_contexts'] if c['code']=='BRENT')['status']=='UNAVAILABLE'


@pytest.mark.asyncio
async def test_monday_preopen_does_not_label_last_fridays_daily_comparison_as_this_week():
    row=dict(metric='US30Y',source='eastmoney',provider_identity='EMG00001312',frequency='daily',
        observation_date='2026-10-16',source_at=None,first_seen_at='2026-10-17T12:00:00Z',
        received_at='2026-10-17T12:00:00Z',value=5.43,unit='percent',baseline_value=5.43,baseline_kind='previous_source_observation')
    old={**row,'observation_date':'2026-10-09','value':5.6}
    def handler(request):
        if request.url.path.endswith('/observations/latest'):return httpx.Response(200,json={'data':[row],'has_more':False})
        if request.url.path.endswith('/observations'):return httpx.Response(200,json={'data':[old,row],'has_more':False})
        return httpx.Response(200,json={'data':[],'has_more':False})
    result=await USRiskService('http://inputs',transport=httpx.MockTransport(handler)).overview('2026-10-19T13:25:00Z',include_macro_context=True)
    assert result['expected_session']=='2026-10-16'
    assert result['macro_context_session']=='2026-10-19'
    tenor=next(c for c in result['macro_contexts'] if c['code']=='US30Y')
    assert tenor['status']=='OLDER_OBSERVATION' and tenor['weekly'] is None
