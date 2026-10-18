import httpx
import pytest
from aegis.application.us_risk_service import USRiskService
from aegis.api import create_app
from aegis.config import AppConfig, DomesticMarketConfig, IndexConfig

AT = '2026-10-18T04:00:00+00:00'

@pytest.mark.asyncio
async def test_notice_feed_reads_only_two_journals_with_frozen_pagination():
    requests = []
    def handler(request):
        requests.append(request)
        path = request.url.path
        assert path in ('/api/v2/us-risk/notices', '/api/v2/us-risk/events')
        assert request.method == 'GET' and request.url.params['as_of'] == AT
        if path.endswith('/events') and 'offset' not in request.url.params:
            return httpx.Response(200, json={'data':[{'notice_id':'new','received_at':AT}],
                                           'has_more':True,'next_offset':1,'as_of':AT})
        return httpx.Response(200,json={'data':[],'has_more':False})
    result = await USRiskService('http://inputs',transport=httpx.MockTransport(handler)).notice_feed(AT)
    assert len(requests) == 3 and requests[-1].url.params['offset'] == '1'
    assert result['notices'][0]['notice_id'] == 'new' and not result['source_errors']

@pytest.mark.asyncio
async def test_failed_event_journal_does_not_erase_daily_notice():
    def handler(request):
        if request.url.path.endswith('/events'):
            return httpx.Response(503)
        return httpx.Response(200,json={'data':[{'notice_id':'daily','received_at':AT}],'has_more':False})
    result = await USRiskService('http://inputs',transport=httpx.MockTransport(handler)).notice_feed(AT)
    assert result['notices'][0]['notice_id'] == 'daily'
    assert result['source_errors'] == {'event_notices':'HTTPStatusError'}

@pytest.mark.asyncio
async def test_actual_notice_route_is_read_only_uncached_and_rejects_future():
    cfg = AppConfig(domestic_market=DomesticMarketConfig(indices=[IndexConfig(exchange='SH',symbol='000300',name='CSI300')]))
    app = create_app(cfg)
    def handler(request):
        return httpx.Response(200,json={'data':[],'has_more':False})
    app.state.us_risk_service = USRiskService('http://inputs',transport=httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://aegis') as client:
        response = await client.get('/api/v1/risk/us/notices',params={'as_of':AT})
        future = await client.get('/api/v1/risk/us/notices',params={'as_of':'2099-01-01T00:00:00Z'})
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert response.json()['input_access_mode'] == 'READ_ONLY_GET' and future.status_code == 422
