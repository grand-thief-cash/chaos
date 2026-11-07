import asyncio
from unittest.mock import AsyncMock
import httpx
import pytest
from aegis.application.pressure_history import snapshot,history
from aegis.application.us_risk_service import USRiskService

AT='2026-11-06T22:00:00Z'
def row(asset='SPX',active=True,phase='PRESSURE',received='2026-11-06T18:00:00Z'):
 return dict(asset=asset,rule_version='R33_DAILY_R26_V1',source_session='2026-11-05',received_at=received,evaluated_at=received,state_id=asset,payload={'warmup':False,'lifecycle':{'active':active,'phase':phase,'level':2 if active else 0,'close':90.,'anchor':100.}})

def test_history_keeps_availability_and_never_backdates_late_imports():
 s=snapshot([row(received='2026-11-07T00:00:00Z')],AT,'2026-11-06')
 assert s['degree'] is None and not s['assets']
 s=snapshot([row()],AT,'2026-11-04');assert not s['assets']

def test_recovery_and_drawdown_are_distinct_and_missing_is_not_normal():
 s=snapshot([row(phase='RECOVERING')],AT,'2026-11-06')
 assert s['degree']==1 and s['assets']['SPX']['drawdown_pct']==pytest.approx(-10.)
 assert snapshot([row(active=False)],AT,'2026-11-06')['degree'] is None
 rows=[row(a,active=False) for a in ('SPX','NDX','SOX')]
 assert snapshot(rows,AT,'2026-11-06')['degree']==0

@pytest.mark.asyncio
async def test_bounded_read_only_sampling_preserves_each_historical_asof():
 active=maximum=0;calls=[]
 async def handler(request):
  nonlocal active,maximum
  assert request.method=='GET' and request.url.path.endswith('/daily-states/latest')
  calls.append(request.url.params['as_of']);active+=1;maximum=max(maximum,active)
  await asyncio.sleep(.001);active-=1
  return httpx.Response(200,json={'data':[row()]})
 service=USRiskService('http://input',transport=httpx.MockTransport(handler));service.signal=AsyncMock(return_value={'level':'HIGH'})
 result=await history(service,30,AT)
 assert maximum<=4 and len(calls)>10 and len(set(calls))==len(calls)
 assert result['points'][-1]['degree']==3
 assert any(p['degree'] is None for p in result['points'][:-1])
 assert result['basis']=='ACTUAL_AS_OF_CHECKPOINTS'

@pytest.mark.asyncio
async def test_partial_history_failure_produces_gap_and_not_zero():
 def handler(request):return httpx.Response(503)
 service=USRiskService('http://input',transport=httpx.MockTransport(handler));service.signal=AsyncMock(return_value={'level':'UNKNOWN'})
 result=await history(service,7,AT)
 assert all(p['degree'] is None and not p['assets'] for p in result['points'])
 with pytest.raises(ValueError):await history(service,7,'2099-01-01T00:00:00Z')

@pytest.mark.asyncio
async def test_live_history_cache_avoids_repeating_checkpoint_reads():
 calls=[]
 def handler(request):calls.append(request);return httpx.Response(200,json={'data':[]})
 service=USRiskService('http://input',transport=httpx.MockTransport(handler));service.signal=AsyncMock(return_value={'level':'UNKNOWN'})
 first=await history(service,7);n=len(calls);second=await history(service,7)
 assert second==first and len(calls)==n


def test_history_overall_matches_live_severity_during_partial_recovery():
 a=row('SOX',phase='RECOVERING');b=row('SPX');b['payload']['lifecycle']['level']=1
 assert snapshot([a,b],AT,'2026-11-06')['degree']==3
