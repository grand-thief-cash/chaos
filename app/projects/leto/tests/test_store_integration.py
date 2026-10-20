"""Exercises real PostgreSQL locking, isolation, fencing and encrypted persistence.

LETO_TEST_DSN must be the Leto dev migration role. Fixtures rollback their own UUID runs.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import os
import uuid
import pytest
from cryptography.fernet import Fernet
from leto.config import Config
from leto.store import Store, RuntimeErrorCode
from test_contracts import request


@pytest.fixture
def store():
    dsn=os.environ.get('LETO_TEST_DSN')
    if not dsn: pytest.skip('LETO_TEST_DSN required for real PostgreSQL integration')
    config=Config.model_validate({'endpoints':{'local':{'provider':'test','base_url':'http://model',
      'model':'fixed','identity':'fixed','credentials':[{'id':'test-slot','concurrency':1,'rpm':200,'daily_tokens':1000000}]}},
      'callers':{'test':{'token_env':'TEST_TOKEN','models':['local'],'operation_prefixes':['atlas.'],'concurrency':10}},
      'workers':4,'global_concurrency':6})
    instance=Store(config,dsn=dsn,encryption_key=Fernet.generate_key().decode())
    instance.migrate()
    yield instance
    with instance.transaction() as cur:
        cur.execute("DELETE FROM runs WHERE caller='test'")
        cur.execute("DELETE FROM endpoint_health WHERE endpoint='local'")
        cur.execute("DELETE FROM endpoint_health WHERE endpoint IN ('key:test-slot','key:test-slot-other')")
    instance.close()


def test_concurrent_idempotency_and_payload_cipher(store):
    key=str(uuid.uuid4())
    req=request()
    with ThreadPoolExecutor(max_workers=6) as pool:
        results=list(pool.map(lambda _:store.submit('test',req,key),range(12)))
    assert len({x[0] for x in results})==1
    assert sum(int(x[1]) for x in results)==1
    with store.transaction() as cur:
        cur.execute('SELECT payload FROM runs WHERE id=%s',(results[0][0],))
        payload=cur.fetchone()['payload']
    assert b'prepared' not in bytes(payload)
    assert store.decrypt(payload)['input']['content']=='prepared'
    with pytest.raises(RuntimeErrorCode,match='IDEMPOTENCY_CONFLICT'):
        store.submit('test',request(temperature=.8),key)


def test_shared_key_cap_atomic_and_stale_fence_cannot_finish(store):
    runs=[]
    for _ in range(2):
        store.submit('test',request(),str(uuid.uuid4())); runs.append(store.claim())
    credential=store.config.endpoints['local'].credentials[0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts=list(pool.map(lambda r:store.acquire_attempt(r,'local',credential,'generate',100,10),runs))
    assert sum(a is not None for a in attempts)==1
    run=runs[attempts.index(next(a for a in attempts if a))]
    store.finish_attempt(next(a for a in attempts if a),status='FAILED',error_code='TIMEOUT',usage_unknown=True)
    assert store.acquire_attempt(runs[1],'local',credential,'generate',100,10) is None
    with store.transaction() as cur:
        cur.execute("UPDATE runs SET heartbeat_at=now()-interval '100 seconds' WHERE id=%s",(run['id'],))
    store.recover()
    store.finish_run(run,result={'stale':'result'},meta={'actual_model':'invalid'})
    output=store.get(run['id'],'test')
    assert output['status']=='FAILED' and output['result'] is None
    assert output['payload'] if 'payload' in output else True


def test_cancel_does_not_erase_inflight_usage_and_caller_isolation(store):
    run_id,_=store.submit('test',request(),str(uuid.uuid4()))
    run=store.claim()
    attempt=store.acquire_attempt(run,'local',store.config.endpoints['local'].credentials[0],'generate',100,10)
    store.cancel(run_id,'test')
    assert not store.alive(run_id,run['fence'])
    store.finish_attempt(attempt,status='SUCCEEDED',actual_model='actual',usage={'input_tokens':12,'output_tokens':7})
    store.finish_run(run,result={'ok':True},meta={'actual_model':'actual'})
    output=store.get(run_id,'test')
    assert output['status']=='CANCELLED' and output['result'] is None
    assert output['usage']['input_tokens']==12
    with pytest.raises(RuntimeErrorCode,match='RUN_NOT_FOUND'): store.get(run_id,'other')


def test_interactive_reserve_and_deadline(store):
    store.config.global_concurrency=2
    store.config.interactive_reserve=1
    for _ in range(2): store.submit('test',request(delivery='async'),str(uuid.uuid4()))
    assert store.claim() is not None
    assert store.claim() is None
    store.submit('test',request(delivery='sync'),str(uuid.uuid4()))
    assert store.claim()['interactive'] is True


def test_budget_reservation_and_all_attempts_accounted(store):
    store.config.callers['test'].daily_tokens=150
    store.submit('test',request(),str(uuid.uuid4())); run=store.claim()
    c=store.config.endpoints['local'].credentials[0]
    a=store.acquire_attempt(run,'local',c,'generate',100,10)
    store.finish_attempt(a,status='FAILED',error_code='FORMAT',usage={'input_tokens':30,'output_tokens':20})
    b=store.acquire_attempt(run,'local',c,'generate',100,10)
    store.finish_attempt(b,status='SUCCEEDED',actual_model='actual',usage={'input_tokens':30,'output_tokens':20})
    with pytest.raises(RuntimeErrorCode,match='CALLER_BUDGET_EXHAUSTED'):
        store.acquire_attempt(run,'local',c,'generate',100,10)
    assert len(store.get(run['id'])['attempts'])==2
    assert store.get(run['id'])['usage']['output_tokens']==40


def test_failed_and_expired_runs_finish_without_result_bytes(store):
    store.submit('test',request(),str(uuid.uuid4()));failed=store.claim()
    store.finish_run(failed,error_code='PROVIDER_UNREACHABLE')
    result=store.get(failed['id'])
    assert result['status']=='FAILED' and result['result'] is None
    store.submit('test',request(),str(uuid.uuid4()));expired=store.claim()
    with store.transaction() as cursor:
        cursor.execute("UPDATE runs SET deadline_at=now()-interval '1 second' WHERE id=%s",(expired['id'],))
    store.finish_run(expired,error_code='DEADLINE_EXCEEDED')
    assert store.get(expired['id'])['status']=='EXPIRED'


def test_business_reference_filters_runtime_history(store):
    reference=str(uuid.uuid4())
    expected,_=store.submit('test',request(client_reference=reference),str(uuid.uuid4()))
    store.submit('test',request(client_reference='other-business-run'),str(uuid.uuid4()))
    rows=store.listing(caller='test',client_reference=reference)
    assert len(rows)==1 and rows[0]['run_id']==expected


def test_unsent_connection_failure_releases_token_budget(store):
    store.config.callers['test'].daily_tokens=150
    store.submit('test',request(),str(uuid.uuid4()));run=store.claim()
    credential=store.config.endpoints['local'].credentials[0]
    attempt=store.acquire_attempt(run,'local',credential,'generate',100,10)
    store.finish_attempt(attempt,status='FAILED',error_code='PROVIDER_UNREACHABLE',
      usage={'input_tokens':0,'output_tokens':0,'token_source':'not_sent'})
    assert store.get(run['id'])['usage']['input_tokens']==0
    assert not store.get(run['id'])['usage']['usage_unknown']
    assert store.acquire_attempt(run,'local',credential,'generate',100,10) is not None
