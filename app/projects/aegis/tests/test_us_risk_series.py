import httpx
import pytest
from aegis.application.us_risk_service import USRiskService
from aegis.application.us_risk_series import series
from aegis.api import create_app
from aegis.config import AppConfig,DomesticMarketConfig,IndexConfig

AT='2026-10-18T04:00:00Z'


def row(day='2026-10-16',value=5.09,**kw):
    return dict(metric='US10Y',frequency='daily',observation_date=day,source_at=None,
        source='fred',provider_identity='DGS10',unit='percent',value=value,observation_id='a',
        first_seen_at='2026-10-17T00:00:00Z',received_at='2026-10-17T01:00:00Z',**kw)


def service(rows):
    return USRiskService('http://source',transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'data':rows,'has_more':False})))


@pytest.mark.asyncio
async def test_yield_values_stay_signed_and_source_series_never_spliced():
    data=[row(value=0),row('2026-10-15',-.1),{**row(value=5.1),'source':'eastmoney','provider_identity':'EMG00001310','observation_id':'em'}]
    result=await series(service(data),'US10Y','daily',30,AT)
    assert len(result['streams'])==2 and all(s['unit']=='percent' for s in result['streams'])
    fred=next(s for s in result['streams'] if s['source']=='fred')
    assert [p['value'] for p in fred['points']]==[-.1,0]
    assert all(p['source_at'] is None for p in fred['points'])


@pytest.mark.asyncio
async def test_latest_available_revision_without_received_time_lookahead():
    a=row();b={**a,'observation_id':'b','value':6,'first_seen_at':'2026-10-18T02:00:00Z','received_at':'2026-10-18T05:00:00Z'}
    x=await series(service([a,b]),'US10Y','daily',30,AT)
    assert x['streams'][0]['points'][0]['value']==5.09
    x=await series(service([a,b]),'US10Y','daily',30,'2026-10-18T06:00:00Z')
    assert x['streams'][0]['points'][0]['value']==6


@pytest.mark.asyncio
async def test_cpi_history_not_counterfeited_and_quote_identity_retained():
    q={**row(),'metric':'BRENT','frequency':'quote','source':'eastmoney','provider_identity':'112.B00Y','unit':'usd_per_barrel','source_at':'2026-10-16T20:00:00Z','value':109.95}
    result=await series(service([q]),'BRENT','quote',7,AT)
    stream=result['streams'][0]
    assert stream['provider_identity']=='112.B00Y' and stream['points'][0]['source_at']==q['source_at']
    with pytest.raises(ValueError):await series(service([]),'CPI','daily',30,AT)


@pytest.mark.asyncio
async def test_current_incomplete_or_holiday_cash_bars_not_finalized_in_chart():
    rows=[{**row(),'metric':'NDX','provider_identity':'NASDAQ100','unit':'index_points','observation_date':d,
           'received_at':'2026-10-12T12:00:00Z','first_seen_at':'2026-10-12T12:00:00Z'} for d in ('2026-10-09','2026-10-10','2026-10-12')]
    result=await series(service(rows),'NDX','daily',30,'2026-10-12T14:00:00Z')
    assert [p['date'] for p in result['streams'][0]['points']]==['2026-10-09']


@pytest.mark.asyncio
async def test_chart_pagination_has_one_asof_and_no_implicit_fill():
    requests=[]
    def handler(r):
        requests.append(dict(r.url.params))
        if 'offset' not in r.url.params:return httpx.Response(200,json={'data':[row('2026-10-13')],'has_more':True,'as_of':AT,'next_offset':1})
        return httpx.Response(200,json={'data':[row('2026-10-16')],'has_more':False})
    svc=USRiskService('http://source',transport=httpx.MockTransport(handler))
    result=await series(svc,'US10Y','daily',30,AT)
    assert len(requests)==2 and requests[1]['as_of']==AT and requests[1]['offset']=='1'
    assert [p['date'] for p in result['streams'][0]['points']]==['2026-10-13','2026-10-16']


@pytest.mark.asyncio
async def test_actual_chart_route_validation_and_upstream_failure_status():
    app=create_app(AppConfig(domestic_market=DomesticMarketConfig(indices=[IndexConfig(exchange='SH',symbol='000300',name='CSI300')])))
    app.state.us_risk_service=service([row()])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://aegis') as c:
        good=await c.get('/api/v1/risk/us/series',params={'metric':'US10Y','as_of':AT})
        bad=await c.get('/api/v1/risk/us/series',params={'metric':'CPI'})
        future=await c.get('/api/v1/risk/us/series',params={'metric':'SPX','as_of':'2099-01-01T00:00:00Z'})
        assert good.status_code==200 and bad.status_code==422 and future.status_code==422
        app.state.us_risk_service=USRiskService('http://source',transport=httpx.MockTransport(lambda r:httpx.Response(503)))
        failed=await c.get('/api/v1/risk/us/series',params={'metric':'SPX'})
        assert failed.status_code==503
