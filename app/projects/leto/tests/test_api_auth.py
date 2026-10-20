"""Check admission boundaries without a database or provider."""
from uuid import uuid4
from fastapi.testclient import TestClient
from leto.api import create_app
from leto.config import Config
from test_contracts import request


class AdmissionStore:
    def __init__(self,config): self.config=config;self.calls=[]
    def recover(self): pass
    def submit(self,caller,payload,key,pdf):
        self.calls.append((caller,payload,key));return str(uuid4()),True
    def get(self,run_id,caller,**kwargs): return {'run_id':run_id,'status':'QUEUED'}


def test_admission_rejects_impersonation_endpoint_injection_and_remote_schema(monkeypatch):
    config=Config.model_validate({'max_body_bytes':2048,'endpoints':{'local':{'provider':'test','base_url':'http://provider',
      'model':'fixed','credentials':[{'id':'slot'}]}},'callers':{'atlas':{'token_env':'ATLAS_TOKEN',
      'models':['local'],'operation_prefixes':['atlas.']}}})
    monkeypatch.setenv('LETO_ADMIN_TOKEN','admin')
    monkeypatch.setenv('ATLAS_TOKEN','caller')
    store=AdmissionStore(config)
    payload=request(delivery='async').model_dump()
    headers={'Authorization':'Bearer caller','Idempotency-Key':'logical-request'}
    with TestClient(create_app(config,store=store,start_workers=False)) as c:
        assert c.post('/v1/runs',json=payload).status_code==401
        assert c.post('/v1/runs',json=payload,headers={'Authorization':'Bearer admin'}).status_code==401
        assert c.post('/v1/runs',json=payload,headers={'Authorization':'Bearer caller'}).status_code==400
        for change in [{'caller_id':'artemis'},{'base_url':'http://private-network'},
          {'instructions':{'response_mode':'json_schema','response_schema':{'$ref':'http://private/schema'}}}]:
            assert c.post('/v1/runs',json={**payload,**change},headers=headers).status_code==422
        assert c.post('/v1/runs',json={**payload,'operation':{'name':'artemis.review'}},headers=headers).status_code==403
        assert c.post('/v1/runs',json={**payload,'model_preferences':{'preferred':['forbidden']}},headers=headers).status_code==403
        assert c.post('/v1/runs',content=b'x'*2049,headers=headers).status_code==413
        assert c.get('/admin/api/models',headers=headers).status_code==403
        assert len(store.calls)==0
        accepted=c.post('/v1/runs',json=payload,headers=headers)
        assert accepted.status_code==202 and store.calls[0][0]=='atlas'
        assert 'secret_env' not in c.get('/admin/api/models',headers={'Authorization':'Bearer admin'}).text
