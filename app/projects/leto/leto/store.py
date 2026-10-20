from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import uuid

from cryptography.fernet import Fernet
import psycopg2
from psycopg2 import sql
from psycopg2.extras import RealDictCursor, Json
from psycopg2.pool import ThreadedConnectionPool

from .config import Config, secret
from .contracts import RunRequest, digest


class RuntimeErrorCode(Exception):
    def __init__(self, code: str, http: int=502):
        self.code, self.http = code, http
        super().__init__(code)


class Store:
    """Transactions are short; no connection/row lock spans a provider call."""
    def __init__(self, config: Config, *, dsn: str | None=None, encryption_key: str | None=None):
        self.config = config
        self.cipher = Fernet(encryption_key or secret(config.encryption_key_env))
        try:
            self.pool = ThreadedConnectionPool(1, config.workers+6, dsn or secret(config.database_env),
                                             connect_timeout=10, options='-c statement_timeout=10000 -c lock_timeout=5000')
        except psycopg2.Error:
            raise RuntimeErrorCode('DATABASE_UNAVAILABLE',503) from None

    @contextmanager
    def transaction(self, *, lock=False):
        connection = self.pool.getconn()
        try:
            with connection:
                with connection.cursor(cursor_factory=RealDictCursor) as cursor:
                    cursor.execute(sql.SQL('SET LOCAL search_path TO {}, pg_catalog').format(sql.Identifier(self.config.schema_name)))
                    if lock:
                        cursor.execute('SELECT pg_advisory_xact_lock(hashtext(current_database()),hashtext(%s))',(self.config.schema_name,))
                    yield cursor
        finally:
            self.pool.putconn(connection)

    def migrate(self):
        with self.transaction(lock=True) as cursor:
            cursor.execute('SELECT 1 FROM pg_namespace WHERE nspname=%s',(self.config.schema_name,))
            if not cursor.fetchone(): raise RuntimeErrorCode('SCHEMA_MUST_BE_PROVISIONED',503)
            cursor.execute((Path(__file__).parents[1]/'migrations/001_runtime.sql').read_text())

    def encrypt(self,value):
        return self.cipher.encrypt(json.dumps(value,ensure_ascii=False).encode())

    def decrypt(self,value):
        return json.loads(self.cipher.decrypt(bytes(value)))

    @staticmethod
    def event(cursor, run_id, kind, data=None):
        cursor.execute('INSERT INTO run_events(run_id,kind,data) VALUES(%s,%s,%s)',(run_id,kind,Json(data or {})))

    def submit(self, caller: str, request: RunRequest, idempotency: str, pdf_b64: str | None=None):
        payload=request.model_dump()
        payload['_pdf_b64']=pdf_b64
        fingerprint=digest(payload)
        key=digest(idempotency)
        with self.transaction(lock=True) as cursor:
            cursor.execute('SELECT id,request_hash FROM runs WHERE caller=%s AND idempotency_hash=%s',(caller,key))
            existing=cursor.fetchone()
            if existing:
                if existing['request_hash']!=fingerprint: raise RuntimeErrorCode('IDEMPOTENCY_CONFLICT',409)
                return str(existing['id']),False
            cursor.execute("SELECT count(*) n FROM runs WHERE status='QUEUED'")
            if cursor.fetchone()['n']>=self.config.queue_limit: raise RuntimeErrorCode('QUEUE_FULL',429)
            cursor.execute("SELECT count(*) n FROM runs WHERE status='QUEUED' AND caller=%s",(caller,))
            if cursor.fetchone()['n']>=self.config.callers[caller].queue_limit: raise RuntimeErrorCode('CALLER_QUEUE_FULL',429)
            run_id=str(uuid.uuid4())
            cursor.execute('''INSERT INTO runs(id,caller,operation,operation_version,idempotency_hash,request_hash,
              input_hash,prompt_hash,schema_hash,client_reference,status,interactive,deadline_at,payload_expires_at,payload)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'QUEUED',%s,now()+(%s*interval '1 second'),
              now()+(%s*interval '1 second'),%s)''',
              (run_id,caller,request.operation.name,request.operation.version,key,fingerprint,
               request.input.sha256 or digest(request.input.model_dump()),digest(request.instructions.model_dump()),
               digest(request.instructions.response_schema) if request.instructions.response_schema else None,
               request.client_reference,request.delivery=='sync',request.deadline_seconds,
               self.config.payload_ttl_seconds,self.encrypt(payload)))
            self.event(cursor,run_id,'run.accepted')
            return run_id,True

    def claim(self):
        with self.transaction(lock=True) as cursor:
            cursor.execute("SELECT count(*) n,count(*) FILTER(WHERE NOT interactive) batch FROM runs WHERE status='RUNNING'")
            counts=cursor.fetchone()
            if counts['n']>=self.config.global_concurrency: return None
            allow_batch=counts['batch']<self.config.global_concurrency-self.config.interactive_reserve
            limits=json.dumps({k:v.concurrency for k,v in self.config.callers.items()})
            cursor.execute('''SELECT r.* FROM runs r WHERE r.status='QUEUED' AND r.deadline_at>now()
              AND r.payload_expires_at>now() AND (r.interactive OR %s)
              AND (SELECT count(*) FROM runs a WHERE a.caller=r.caller AND a.status='RUNNING')
                  < COALESCE((%s::jsonb->>r.caller)::integer,0)
              ORDER BY r.interactive DESC,
                (SELECT max(a.started_at) FROM runs a WHERE a.caller=r.caller) NULLS FIRST,r.created_at
              FOR UPDATE OF r SKIP LOCKED LIMIT 1''',(allow_batch,limits))
            row=cursor.fetchone()
            if not row: return None
            cursor.execute("UPDATE runs SET status='RUNNING',started_at=now(),heartbeat_at=now(),fence=fence+1 WHERE id=%s RETURNING fence",(row['id'],))
            row['fence']=cursor.fetchone()['fence']
            self.event(cursor,row['id'],'run.started')
            return row

    def has_active_runs(self):
        with self.transaction(lock=True) as cursor:
            cursor.execute("SELECT EXISTS(SELECT 1 FROM runs WHERE status IN ('QUEUED','RUNNING')) active")
            return cursor.fetchone()['active']

    def alive(self, run_id, fence):
        with self.transaction() as cursor:
            cursor.execute("UPDATE runs SET heartbeat_at=now() WHERE id=%s AND fence=%s AND status='RUNNING' AND NOT cancel_requested AND deadline_at>now() RETURNING id",(run_id,fence))
            return cursor.fetchone() is not None

    def heartbeat(self,run_id,fence):
        with self.transaction() as cursor:
            cursor.execute("UPDATE runs SET heartbeat_at=now() WHERE id=%s AND fence=%s AND status='RUNNING' RETURNING id",(run_id,fence))
            return cursor.fetchone() is not None

    def acquire_attempt(self, run, endpoint_name, credential, stage, reservation, timeout):
        endpoint=self.config.endpoints[endpoint_name]
        with self.transaction(lock=True) as cursor:
            cursor.execute("SELECT id FROM runs WHERE id=%s AND fence=%s AND status='RUNNING' AND NOT cancel_requested AND deadline_at>now()",(run['id'],run['fence']))
            if not cursor.fetchone(): raise RuntimeErrorCode('RUN_STOPPED',409)
            cursor.execute('SELECT bool_or(cooldown_until>now()) blocked FROM endpoint_health WHERE endpoint=ANY(%s)',([endpoint_name,'key:'+credential.id],))
            health=cursor.fetchone()
            if health and health['blocked']: return None
            cursor.execute('''SELECT count(*) FILTER(WHERE lease_until>now() AND (status='RUNNING' OR usage_unknown)) active,
              count(*) FILTER(WHERE started_at>now()-interval '60 seconds') rpm,
              COALESCE(sum(CASE WHEN token_source IN ('provider','not_sent') THEN input_tokens+output_tokens ELSE reserved_tokens END)
                FILTER(WHERE started_at>now()-interval '60 seconds'),0) tpm,
              COALESCE(sum(CASE WHEN token_source IN ('provider','not_sent') THEN input_tokens+output_tokens ELSE reserved_tokens END)
                FILTER(WHERE started_at>=date_trunc('day',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'),0) daily
              FROM attempts WHERE key_id=%s''',(credential.id,))
            usage=cursor.fetchone()
            if usage['active']>=credential.concurrency or usage['rpm']>=credential.rpm or usage['tpm']+reservation>credential.tpm:
                return None
            if usage['daily']+reservation>credential.daily_tokens: raise RuntimeErrorCode('KEY_BUDGET_EXHAUSTED',429)
            cursor.execute('''SELECT COALESCE(sum(CASE WHEN token_source IN ('provider','not_sent') THEN input_tokens+output_tokens
              ELSE reserved_tokens END),0) used FROM attempts WHERE caller=%s
              AND started_at>=date_trunc('day',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' ''',(run['caller'],))
            if cursor.fetchone()['used']+reservation>self.config.callers[run['caller']].daily_tokens:
                raise RuntimeErrorCode('CALLER_BUDGET_EXHAUSTED',429)
            attempt=str(uuid.uuid4())
            # A timed-out provider might still be executing. Hold its slot until the run's deadline plus a grace period.
            cursor.execute('''INSERT INTO attempts(id,run_id,caller,stage,selected_model,provider,key_id,status,reserved_tokens,lease_until)
              VALUES(%s,%s,%s,%s,%s,%s,%s,'RUNNING',%s,GREATEST(now()+(%s*interval '1 second'),
              (SELECT deadline_at+interval '60 seconds' FROM runs WHERE id=%s)))''',
              (attempt,run['id'],run['caller'],stage,endpoint_name,endpoint.provider,credential.id,reservation,timeout+60,run['id']))
            self.event(cursor,run['id'],'stage.started',{'stage':stage,'selected_model':endpoint_name,'attempt_id':attempt})
            return attempt

    def finish_attempt(self, attempt, *, status, actual_model=None, identity_source=None, usage=None,
                       error_code=None, provider_ms=0, usage_unknown=False, cooldown=0):
        usage=usage or {}
        source='not_sent' if usage.get('token_source')=='not_sent' else 'provider'
        usage={key:value if type(value) is int and value>=0 else None for key,value in usage.items()}
        known=all(type(usage.get(k)) is int and usage[k]>=0 for k in ['input_tokens','output_tokens'])
        with self.transaction(lock=True) as cursor:
            cursor.execute('''UPDATE attempts SET status=%s,actual_model=%s,identity_source=%s,completed_at=now(),
              input_tokens=%s,output_tokens=%s,token_source=%s,error_code=%s,provider_ms=%s,usage_unknown=%s,
              lease_until=CASE WHEN %s THEN lease_until ELSE now() END WHERE id=%s AND status='RUNNING'
              RETURNING run_id,selected_model,key_id''',(status,actual_model,identity_source,usage.get('input_tokens'),
              usage.get('output_tokens'),source if known else 'estimated',error_code,provider_ms,
              usage_unknown or not known,usage_unknown,attempt))
            row=cursor.fetchone()
            if not row: return
            self.event(cursor,row['run_id'],'stage.completed' if status=='SUCCEEDED' else 'stage.warning',
                       {'attempt_id':attempt,'actual_model':actual_model,'status':status,'error_code':error_code})
            scope='key:'+row['key_id'] if error_code in {'RATE_LIMITED','CREDENTIAL_REJECTED'} else row['selected_model']
            cursor.execute('''INSERT INTO endpoint_health(endpoint,failures,cooldown_until)
              VALUES(%s,%s,now()+(%s*interval '1 second')) ON CONFLICT(endpoint) DO UPDATE
              SET failures=CASE WHEN %s=0 THEN 0 ELSE endpoint_health.failures+1 END,
              cooldown_until=CASE WHEN %s=0 THEN NULL ELSE now()+(%s*interval '1 second') END''',
              (scope,0 if status=='SUCCEEDED' else 1,cooldown,cooldown,cooldown,cooldown))

    def finish_run(self, run, *, result=None, meta=None, error_code=None):
        with self.transaction() as cursor:
            cursor.execute('''UPDATE runs SET status=CASE WHEN cancel_requested THEN 'CANCELLED'
              WHEN deadline_at<=now() THEN 'EXPIRED' WHEN %s IS NOT NULL THEN 'FAILED' ELSE 'SUCCEEDED' END,
              result=CASE WHEN NOT cancel_requested AND deadline_at>now() AND %s IS NULL THEN %s::bytea END,
              result_meta=%s,error_code=%s,payload=NULL,completed_at=now()
              WHERE id=%s AND fence=%s AND status='RUNNING' RETURNING status''',
              (error_code,error_code,self.encrypt(result) if result is not None else None,Json(meta or {}),
               error_code,run['id'],run['fence']))
            row=cursor.fetchone()
            if row: self.event(cursor,run['id'],'run.completed',{'status':row['status']})

    def recover(self):
        with self.transaction(lock=True) as cursor:
            cursor.execute('''UPDATE runs SET status=CASE WHEN cancel_requested THEN 'CANCELLED' ELSE 'EXPIRED' END,
              payload=NULL,completed_at=now(),error_code='DEADLINE_EXCEEDED',fence=fence+1
              WHERE status='QUEUED' AND (deadline_at<=now() OR payload_expires_at<=now()) RETURNING id,status''')
            for row in cursor.fetchall(): self.event(cursor,row['id'],'run.completed',{'status':row['status']})
            # Never blindly retry an in-flight model call: its billing/outcome may be unknown.
            cursor.execute('''UPDATE runs SET status=CASE WHEN cancel_requested THEN 'CANCELLED' ELSE 'FAILED' END,
              error_code='WORKER_LOST_USAGE_UNKNOWN',payload=NULL,completed_at=now(),fence=fence+1
              WHERE status='RUNNING' AND heartbeat_at<now()-interval '90 seconds' RETURNING id,status''')
            for row in cursor.fetchall():
                cursor.execute("UPDATE attempts SET status='FAILED',usage_unknown=true,error_code='WORKER_LOST',completed_at=now() WHERE run_id=%s AND status='RUNNING'",(row['id'],))
                self.event(cursor,row['id'],'run.completed',{'status':row['status'],'error_code':'WORKER_LOST_USAGE_UNKNOWN'})
            cursor.execute("DELETE FROM run_events WHERE created_at<now()-interval '7 days'")
            cursor.execute("DELETE FROM runs WHERE completed_at<now()-interval '90 days'")

    def cancel(self,run_id, caller=None):
        with self.transaction() as cursor:
            cursor.execute('''UPDATE runs SET cancel_requested=true,status=CASE WHEN status='QUEUED' THEN 'CANCELLED' ELSE status END,
              payload=CASE WHEN status='QUEUED' THEN NULL ELSE payload END,
              completed_at=CASE WHEN status='QUEUED' THEN now() ELSE completed_at END
              WHERE id=%s AND (%s IS NULL OR caller=%s) RETURNING status''',(run_id,caller,caller))
            row=cursor.fetchone()
            if not row: raise RuntimeErrorCode('RUN_NOT_FOUND',404)
            self.event(cursor,run_id,'run.cancel_requested')
            cursor.execute('INSERT INTO admin_audit(actor,action,run_id) VALUES(%s,%s,%s)',(caller or 'admin','cancel',run_id))
            return row

    def get(self, run_id, caller=None, *, include_result=True):
        with self.transaction() as cursor:
            cursor.execute('SELECT * FROM runs WHERE id=%s AND (%s IS NULL OR caller=%s)',(run_id,caller,caller))
            row=cursor.fetchone()
            if not row: raise RuntimeErrorCode('RUN_NOT_FOUND',404)
            row=dict(row)
            cursor.execute('SELECT * FROM attempts WHERE run_id=%s ORDER BY started_at,id',(run_id,))
            attempts=[dict(a) for a in cursor.fetchall()]
        result=self.decrypt(row['result']) if row['result'] is not None and include_result else None
        for field in ['payload','result','fence','heartbeat_at','idempotency_hash','request_hash','payload_expires_at']:
            row.pop(field,None)
        row['run_id']=str(row.pop('id'))
        row['result']=result
        row['model_execution']=row.pop('result_meta') or {}
        row['attempts']=attempts
        all_known=bool(attempts) and all(a['token_source'] in {'provider','not_sent'} for a in attempts)
        row['usage']={'input_tokens':sum(a['input_tokens'] or 0 for a in attempts) if all_known else None,
          'output_tokens':sum(a['output_tokens'] or 0 for a in attempts) if all_known else None,
          'token_source':('provider' if any(a['token_source']=='provider' for a in attempts) else 'not_sent') if all_known else 'estimated',
          'reserved_tokens':sum(a['reserved_tokens'] for a in attempts),
          'usage_unknown':any(a['usage_unknown'] for a in attempts), 'estimated_cost':None}
        row['model_execution']['fallback_used']=len({a['selected_model'] for a in attempts})>1
        row['structural_validation']={'status':'PASSED' if row['status']=='SUCCEEDED' else 'NOT_COMPLETED',
          'schema_hash':row['schema_hash'],'format_repaired':row['model_execution'].get('format_repaired',False)}
        start=row['started_at'];done=row['completed_at'];created=row['created_at']
        row['timing']={'queued_at':created,'started_at':start,'completed_at':done,
          'queue_ms':int((start-created).total_seconds()*1000) if start else None,
          'provider_ms':sum(a['provider_ms'] or 0 for a in attempts),
          'total_ms':int((done-created).total_seconds()*1000) if done else None}
        return row

    def listing(self, *, caller=None, status=None, client_reference=None, limit=50):
        with self.transaction() as cursor:
            cursor.execute('''SELECT id FROM runs WHERE (%s IS NULL OR caller=%s) AND (%s IS NULL OR status=%s)
              AND (%s IS NULL OR client_reference=%s)
              ORDER BY created_at DESC LIMIT %s''',(caller,caller,status,status,client_reference,client_reference,limit))
            ids=[r['id'] for r in cursor.fetchall()]
        return [self.get(i,caller,include_result=False) for i in ids]

    def events(self,run_id,after=0):
        with self.transaction() as cursor:
            cursor.execute('SELECT id,kind,data,created_at FROM run_events WHERE run_id=%s AND id>%s ORDER BY id LIMIT 200',(run_id,after))
            return [dict(e) for e in cursor.fetchall()]

    def close(self): self.pool.closeall()
