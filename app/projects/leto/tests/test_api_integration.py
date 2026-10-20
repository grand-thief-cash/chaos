import json
import uuid
import httpx
import pytest
from pydantic import SecretStr
from fastapi.testclient import TestClient
from leto.api import create_app
from leto.provider import Provider
from leto.catalog import ProviderCatalog
from leto.config import Credential
from test_store_integration import store
from test_contracts import request


def test_provider_configuration_is_file_backed_redacted_and_blocks_busy_edits(store,tmp_path,monkeypatch):
    monkeypatch.setenv('TEST_TOKEN','caller-test')
    catalog=ProviderCatalog(store.config,tmp_path/'catalog'/'providers.yaml')
    with TestClient(create_app(store.config,store=store,start_workers=False,catalog=catalog)) as client:
        original=client.get('/admin/api/providers').json()
        change={'revision':original['revision'],'providers':original['providers']}
        change['providers'][0]['keys'].append({'id':'second-slot','secret':'do-not-echo-secret'})
        change['providers'][0]['authentication']='bearer'
        change['providers'][0]['keys'][0]['secret']='first-key'
        saved=client.put('/admin/api/providers',json=change)
        assert saved.status_code==200,saved.text
        assert 'do-not-echo-secret' not in saved.text and 'first-key' not in saved.text
        result=saved.json();assert result['revision']==result['applied_revision']
        assert len(store.config.endpoints['local'].credentials)==2
        queued=client.post('/v1/runs',json=request(delivery='async').model_dump(),headers={
            'Authorization':'Bearer caller-test','Idempotency-Key':str(uuid.uuid4())}).json()
        edit={'revision':result['revision'],'providers':result['providers']}
        before=catalog.path.read_bytes()
        assert client.put('/admin/api/providers',json=edit).json()['code']=='RUNTIME_BUSY'
        assert catalog.path.read_bytes()==before
        client.post('/admin/api/runs/'+queued['run_id']+'/cancel')
        edit['providers'][0]['models'][0]['options']={'maximum_output_tokens':'do-not-echo-secret'}
        invalid=client.put('/admin/api/providers',json=edit)
        assert invalid.status_code==422 and 'do-not-echo-secret' not in invalid.text


@pytest.mark.parametrize('status',[401,402,403,429])
def test_pool_tries_another_key_when_one_is_rejected_or_rate_limited(store,monkeypatch,status):
    monkeypatch.setenv('TEST_TOKEN','caller-test')
    endpoint=store.config.endpoints['local']
    endpoint.credentials=[Credential(id='test-slot',secret_value=SecretStr('bad-key'),rpm=200),
        Credential(id='test-slot-other',secret_value=SecretStr('good-key'),rpm=200)]
    seen=[]
    def model(req):
        seen.append(req.headers['Authorization'])
        if req.headers['Authorization']=='Bearer bad-key':return httpx.Response(status)
        return httpx.Response(200,json={'model':'actual-model','choices':[{'message':{'content':'{"value":42}'}}],
            'usage':{'prompt_tokens':2,'completion_tokens':3}})
    with TestClient(create_app(store.config,store=store,provider=Provider(transport=httpx.MockTransport(model)))) as client:
        response=client.post('/v1/runs',json=request(max_attempts=2).model_dump(),headers={
            'Authorization':'Bearer caller-test','Idempotency-Key':str(uuid.uuid4())})
        assert response.status_code==200,response.text
        assert seen==['Bearer bad-key','Bearer good-key']
        assert len(response.json()['attempts'])==2


def test_pool_waits_for_another_key_when_first_budget_is_exhausted(store,monkeypatch):
    monkeypatch.setenv('TEST_TOKEN','caller-test')
    store.config.endpoints['local'].credentials=[Credential(id='test-slot',daily_tokens=1),
        Credential(id='test-slot-other',secret_value=SecretStr('good-key'),rpm=200)]
    original=store.acquire_attempt;waits=[0]
    def acquire(run,name,credential,*args):
        if credential.id=='test-slot-other' and waits[0]==0:
            waits[0]+=1;return None
        return original(run,name,credential,*args)
    monkeypatch.setattr(store,'acquire_attempt',acquire)
    def model(req):
        assert req.headers['Authorization']=='Bearer good-key'
        return httpx.Response(200,json={'model':'actual','choices':[{'message':{'content':'{"value":42}'}}],
            'usage':{'prompt_tokens':2,'completion_tokens':3}})
    with TestClient(create_app(store.config,store=store,provider=Provider(transport=httpx.MockTransport(model)))) as client:
        response=client.post('/v1/runs',json=request(max_attempts=1).model_dump(),headers={
            'Authorization':'Bearer caller-test','Idempotency-Key':str(uuid.uuid4())})
        assert response.status_code==200,response.text
        assert waits[0]==1


def test_management_without_login_preserves_redaction_and_caller_auth(store,monkeypatch):
    monkeypatch.delenv('LETO_ADMIN_TOKEN',raising=False)
    monkeypatch.setenv('TEST_TOKEN','caller-test')
    with TestClient(create_app(store.config,store=store,start_workers=False)) as client:
        assert client.get('/').status_code==404
        assert client.get('/assets/app.js').status_code==404
        callers=client.get('/admin/api/callers')
        assert callers.status_code==200
        assert callers.json()[0]['name']=='test'
        assert 'token_env' not in callers.text and 'caller-test' not in callers.text
        payload=request(delivery='async',client_reference='management-check').model_dump()
        assert client.post('/v1/runs',json=payload).status_code==401
        response=client.post('/v1/runs',json=payload,headers={
            'Authorization':'Bearer caller-test','Idempotency-Key':str(uuid.uuid4())})
        assert response.status_code==202
        run_id=response.json()['run_id']
        listed=client.get('/admin/api/runs',params={'caller':'test','status':'QUEUED','client_reference':'management-check'})
        assert listed.status_code==200 and [r['run_id'] for r in listed.json()]==[run_id]
        detail=client.get('/admin/api/runs/'+run_id)
        assert detail.status_code==200 and detail.json()['result'] is None
        assert 'payload' not in detail.json() and 'instructions' not in detail.json()
        assert client.get('/admin/api/summary').json()['environment']=='development'
        assert client.post('/v1/runs/'+run_id+'/cancel').status_code==401
        assert client.post('/admin/api/runs/'+run_id+'/cancel').json()['status']=='CANCELLED'
        assert client.get('/admin/api/runs/'+run_id).json()['status']=='CANCELLED'


def test_sync_repair_idempotency_auth_and_sse(store,monkeypatch):
    monkeypatch.setenv('TEST_TOKEN','caller-test')
    count=[0]
    def model(r):
        count[0]+=1
        payload=json.loads(r.content)
        content='not JSON' if count[0]==1 else '{"value":42}'
        if count[0]>1: assert 'Do not add facts' in payload['messages'][0]['content']
        return httpx.Response(200,json={'model':'actual-model','choices':[{'message':{'content':content}}],
          'usage':{'prompt_tokens':10,'completion_tokens':5}})
    app=create_app(store.config,store=store,provider=Provider(transport=httpx.MockTransport(model)))
    with TestClient(app) as c:
        payload=request(repair_format=True,max_attempts=2).model_dump()
        key=str(uuid.uuid4())
        headers={'Authorization':'Bearer caller-test','Idempotency-Key':key}
        assert c.post('/v1/runs',json=payload).status_code==401
        assert c.get('/admin/api/models').status_code==200
        wrong={**payload,'operation':{'name':'artemis.forbidden'}}
        assert c.post('/v1/runs',headers=headers,json=wrong).status_code==403
        response=c.post('/v1/runs',headers=headers,json=payload)
        assert response.status_code==200,response.text
        result=response.json()
        assert result['model_execution']['actual_model']=='actual-model'
        assert result['model_execution']['format_repaired'] is True
        assert len(result['attempts'])==2 and result['usage']['input_tokens']==20
        assert result['usage']['estimated_cost'] is None
        assert count[0]==2
        duplicate=c.post('/v1/runs',headers=headers,json=payload)
        assert duplicate.json()['run_id']==result['run_id'] and count[0]==2
        changed={**payload,'temperature':.5}
        assert c.post('/v1/runs',headers=headers,json=changed).status_code==409
        run_id=result['run_id']
        events=c.get('/v1/runs/'+run_id+'/events',headers=headers)
        assert 'run.completed' in events.text
        ids=[int(line[4:]) for line in events.text.splitlines() if line.startswith('id: ')]
        assert ids==sorted(set(ids))
        replay=c.get('/v1/runs/'+run_id+'/events',headers={**headers,'Last-Event-ID':str(ids[-1])})
        assert 'run.accepted' not in replay.text
        admin=c.get('/admin/api/runs/'+run_id,headers={}).json()
        assert admin['result'] is None and 'payload' not in admin


def test_multipart_pdf_and_size_bound(store,monkeypatch):
    monkeypatch.setenv('TEST_TOKEN','caller-test')
    store.config.endpoints['local'].pdf_direct=True
    store.config.max_body_bytes=4096
    def model(r):
        body=json.loads(r.content)
        attachment=body['messages'][-1]['content'][1]
        assert attachment['type']=='file' and attachment['file']['file_data'].startswith('data:application/pdf;base64,')
        return httpx.Response(200,json={'model':'pdf-model','choices':[{'message':{'content':'{"ok":true}'}}]})
    with TestClient(create_app(store.config,store=store,provider=Provider(transport=httpx.MockTransport(model)))) as c:
        headers={'Authorization':'Bearer caller-test','Idempotency-Key':str(uuid.uuid4())}
        assert c.post('/v1/runs',headers=headers,content=b'x'*5000).status_code==413
        payload=request(input={'type':'pdf_upload'}).model_dump()
        result=c.post('/v1/runs',headers=headers,data={'metadata':json.dumps(payload)},files={'document':('test.pdf',b'%PDF-1.7\nprepared','application/pdf')})
        assert result.status_code==200,result.text
        assert result.json()['model_execution']['actual_model']=='pdf-model'


def test_map_merge_counts_each_stage(store,monkeypatch):
    monkeypatch.setenv('TEST_TOKEN','caller-test')
    count=[0]
    def model(r):
        count[0]+=1
        return httpx.Response(200,json={'model':'actual','choices':[{'message':{'content':'{"value":1}'}}],
          'usage':{'prompt_tokens':8,'completion_tokens':3}})
    payload=request(input={'type':'text_chunks','chunks':['first page','second page']},
      instructions={'merge_prompt':'Merge only the provided parts'},max_attempts=3).model_dump()
    with TestClient(create_app(store.config,store=store,provider=Provider(transport=httpx.MockTransport(model)))) as c:
        result=c.post('/v1/runs',headers={'Authorization':'Bearer caller-test','Idempotency-Key':str(uuid.uuid4())},json=payload)
        assert result.status_code==200,result.text
        stages=[a['stage'] for a in result.json()['attempts']]
        assert stages==['map.1','map.2','merge'] and count[0]==3
        assert result.json()['usage']['output_tokens']==9


def test_sync_budget_rejection_preserves_429_contract_and_run_id(store,monkeypatch):
    monkeypatch.setenv('TEST_TOKEN','caller-test')
    store.config.callers['test'].daily_tokens=1
    def model(r): raise AssertionError('budget-rejected request must not call provider')
    with TestClient(create_app(store.config,store=store,provider=Provider(transport=httpx.MockTransport(model)))) as c:
        result=c.post('/v1/runs',headers={'Authorization':'Bearer caller-test','Idempotency-Key':str(uuid.uuid4())},json=request().model_dump())
        assert result.status_code==429,result.text
        assert result.json()['code']=='CALLER_BUDGET_EXHAUSTED' and result.json()['run_id']
        assert result.json()['retryable'] and result.json()['retry_after_seconds']==5
