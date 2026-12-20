from datetime import date,datetime,timezone
from types import SimpleNamespace
from urllib.parse import parse_qs,urlsplit
import json
from artemis.consts import DeptServices
from artemis.services import us_risk_sources as sources
from artemis.engines.task_engine.download import us_risk as task

NOW=datetime(2026,10,18,6,tzinfo=timezone.utc)
class Response:
    status_code=200;headers={}
    def __init__(self,text):self.content=text.encode()
    def raise_for_status(self):pass

def test_recent_requests_bounded_fred_range_and_keeps_real_prior_context():
    calls=[]
    def get(url,**kwargs):
        calls.append(url)
        if 'fredgraph' in url:
            series=parse_qs(urlsplit(url).query)['id'][0]
            return Response('observation_date,'+series+'\n2026-09-17,99\n2026-09-18,100\n2026-10-16,101\n')
        return Response('DATE,OPEN,HIGH,LOW,CLOSE\n01/02/2020,1,1,1,1\n09/17/2026,19,19,19,19\n09/18/2026,20,20,20,20\n10/16/2026,21,21,21,21\n')
    rows,stats=sources.collect('recent',start_date='2026-09-18',get=get,clock=lambda:NOW)
    assert not stats['source_errors'] and len(calls)==7
    assert all('cosd=2026-09-11' in url for url in calls if 'fredgraph' in url)
    assert all(r['observation_date']>='2026-09-18' for r in rows)
    first=next(r for r in rows if r['metric']=='SPX' and r['observation_date']=='2026-09-18')
    assert first['baseline_value']==99 and first['baseline_date']=='2026-09-17'
    assert next(r for r in rows if r['metric']=='VIX' and r['observation_date']=='2026-09-18')['baseline_value']==19

def test_recent_task_uses_checkpoint_gap_without_redownloading_since_2010(monkeypatch):
    monkeypatch.setenv("ARTEMIS_HY_INTERNAL_USE", "0")
    monkeypatch.setenv("ARTEMIS_TIINGO_PERSONAL", "disabled")
    starts=[]
    monkeypatch.setattr(task,'utc_now',lambda:NOW)
    def collect(scope,**kwargs):starts.append((scope,kwargs['start_date']));return [dict(metric='SPX')],{}
    monkeypatch.setattr(task,'collect',collect)
    class Client:
        days=['2026-10-16']*3
        def get(self,path):
            assert path=='/api/v2/us-risk/daily-states/latest'
            return SimpleNamespace(raise_for_status=lambda:None,json=lambda:{'data':[
                dict(asset=a,source_session=d,rule_version='R33_DAILY_R26_V1') for a,d in zip(('SPX','NDX','SOX'),self.days)]})
    client=Client();ctx=SimpleNamespace(params={'scope':'recent'},stats={},dept_http={DeptServices.PHOENIXA:client})
    task.USRiskRefresh().execute(ctx);assert starts[-1]==('recent','2026-09-18')
    client.days=['2026-07-01']*3;task.USRiskRefresh().execute(ctx);assert starts[-1]==('recent','2026-06-13')
    client.days=[];task.USRiskRefresh().execute(ctx);assert starts[-1][1]==(NOW.date()-sources.timedelta(days=550)).isoformat()
