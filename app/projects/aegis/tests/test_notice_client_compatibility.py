import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock

import httpx
import pytest
from aegis.api import create_app
from aegis.config import AppConfig,DomesticMarketConfig,IndexConfig


@pytest.mark.parametrize('path',['overview','notices'])
def test_old_and_new_clients_receive_only_the_notice_shapes_they_can_render(path):
    async def check():
        app=create_app(AppConfig(macro_phoenixa_url='http://127.0.0.1:1',domestic_market=DomesticMarketConfig(
            indices=[IndexConfig(exchange='SH',symbol='000300',name='CSI300')])))
        kinds=[None,'INTRADAY','CPI_RELEASE','MACRO_CHANGE','ECON_PREPARE','ECON_RELEASE','ECON_UPDATE']
        notices=[{'notice_id':str(i),'kind':kind} for i,kind in enumerate(kinds)]
        payload={'notices':notices,'as_of':'2026-10-19T00:00:00Z','source_errors':{'retained':'test-source'}}
        original=deepcopy(payload)
        app.state.us_risk_service.overview=AsyncMock(return_value=payload)
        app.state.us_risk_service.notice_feed=AsyncMock(return_value=payload)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://test') as client:
            old=await client.get('/api/v1/risk/us/'+path)
            new=await client.get('/api/v1/risk/us/'+path,params={'macro_events':'true'})
            old_again=await client.get('/api/v1/risk/us/'+path)
        assert old.status_code==new.status_code==200
        assert [n['kind'] for n in old.json()['notices']]==[None,'INTRADAY','CPI_RELEASE']
        assert new.json()['notices']==notices
        assert old_again.json()['notices']==old.json()['notices']
        assert payload['notices']==original['notices'] and payload['source_errors']==original['source_errors']
        assert new.json()['source_errors']=={'retained':'test-source'}
        if path=='notices':assert old.headers['Cache-Control']==new.headers['Cache-Control']=='no-store'
    asyncio.run(check())
