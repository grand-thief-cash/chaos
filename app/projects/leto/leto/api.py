from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
import hashlib
import hmac
import json
import time
from uuid import UUID

from fastapi import FastAPI, Request, Depends
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from .config import secret
from . import __version__
from .contracts import RunRequest
from .engine import Engine
from .store import RuntimeErrorCode, Store

TERMINAL={'SUCCEEDED','FAILED','CANCELLED','EXPIRED'}


class InputLimitMiddleware:
    """Bound ASGI body bytes, including chunked uploads, without consuming Request caches."""
    def __init__(self,app,max_body_bytes): self.app,self.max_body_bytes=app,max_body_bytes

    async def __call__(self,scope,receive,send):
        if scope['type']!='http': return await self.app(scope,receive,send)
        original=receive
        if scope['method'] in {'POST','PUT','PATCH'}:
            chunks=[];size=0
            while True:
                message=await original()
                if message['type']=='http.disconnect': return
                chunk=message.get('body',b'');size+=len(chunk)
                if size>self.max_body_bytes:
                    return await JSONResponse({'code':'INPUT_TOO_LARGE'},status_code=413)(scope,original,send)
                chunks.append(chunk)
                if not message.get('more_body',False): break
            body=b''.join(chunks);sent=False
            async def replay():
                nonlocal sent
                if not sent:
                    sent=True;return {'type':'http.request','body':body,'more_body':False}
                return await original()
            receive=replay
        async def secure_send(message):
            if message['type']=='http.response.start':
                headers=list(message.get('headers',[]))
                headers += [(b'cache-control',b'no-store'),(b'x-content-type-options',b'nosniff'),
                  (b'content-security-policy',b"default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'")]
                message={**message,'headers':headers}
            await send(message)
        return await self.app(scope,receive,secure_send)


def create_app(config, *, store=None, provider=None, start_workers=True, catalog=None):
    runtime=store or Store(config)
    engine=Engine(runtime,provider)
    configuration_lock=asyncio.Lock()
    callers={k:secret(v.token_env) for k,v in config.callers.items()}
    if len(set(callers.values()))!=len(callers):
        raise RuntimeError('caller tokens must be unique')

    @asynccontextmanager
    async def lifespan(app):
        await engine.db('recover')
        if start_workers: await engine.start()
        yield
        await engine.stop()
        if store is None: runtime.close()

    app=FastAPI(title='Leto Model Runtime',version=__version__,lifespan=lifespan)
    app.state.store=runtime
    app.state.engine=engine
    app.add_middleware(InputLimitMiddleware,max_body_bytes=config.max_body_bytes)

    @app.exception_handler(RuntimeErrorCode)
    async def runtime_error(request,exc):
        return JSONResponse({'code':exc.code,'retryable':exc.http in {429,503,504},
                             'retry_after_seconds':5 if exc.http==429 else None},status_code=exc.http)

    def bearer(request):
        value=request.headers.get('Authorization','')
        if not value.startswith('Bearer '): raise RuntimeErrorCode('UNAUTHORIZED',401)
        return value[7:]

    def caller(request: Request):
        token=bearer(request)
        for name,expected in callers.items():
            if hmac.compare_digest(token,expected): return name
        raise RuntimeErrorCode('UNAUTHORIZED',401)

    @app.get('/health/live')
    def live(): return {'service':'leto','status':'ok','version':__version__}

    @app.get('/health/ready')
    async def ready():
        try:
            def probe():
                with runtime.transaction() as cursor:
                    cursor.execute('SELECT max(version) version FROM schema_versions')
                    return cursor.fetchone()['version']
            version=await asyncio.to_thread(probe)
            if version!=1: raise RuntimeErrorCode('SCHEMA_NOT_READY',503)
        except Exception: return JSONResponse({'service':'leto','status':'unavailable'},status_code=503)
        return {'service':'leto','status':'ready','environment':config.environment}

    @app.post('/v1/runs')
    async def submit(request: Request, identity=Depends(caller)):
        key=request.headers.get('Idempotency-Key','')
        if not key or len(key)>200: raise RuntimeErrorCode('IDEMPOTENCY_KEY_REQUIRED',400)
        pdf=None
        try:
            if request.headers.get('Content-Type','').startswith('multipart/form-data'):
                form=await request.form(max_files=1,max_fields=2)
                raw=json.loads(str(form['metadata']))
                upload=form.get('document')
                if upload is None: raise ValueError('document required')
                pdf=await upload.read()
                if not pdf.startswith(b'%PDF-') or upload.content_type!='application/pdf': raise ValueError('invalid PDF transport')
                raw['input']['filename']=upload.filename or 'document.pdf'
                checksum=hashlib.sha256(pdf).hexdigest()
                if raw['input'].get('sha256') and raw['input']['sha256']!=checksum: raise ValueError('checksum mismatch')
                raw['input']['sha256']=checksum
                pdf=base64.b64encode(pdf).decode()
            else: raw=await request.json()
            payload=RunRequest.model_validate(raw)
            if (payload.input.type=='pdf_upload') != (pdf is not None): raise ValueError('PDF requires multipart')
        except (ValueError,KeyError,TypeError,ValidationError): raise RuntimeErrorCode('INVALID_REQUEST',422)
        async with configuration_lock:
            policy=config.callers[identity]
            if not any(payload.operation.name.startswith(prefix) for prefix in policy.operation_prefixes):
                raise RuntimeErrorCode('OPERATION_FORBIDDEN',403)
            if set(payload.model_preferences.preferred)-set(policy.models): raise RuntimeErrorCode('MODEL_FORBIDDEN',403)
            if payload.input.type=='pdf_upload' and not any(config.endpoints[n].pdf_direct for n in payload.model_preferences.preferred):
                raise RuntimeErrorCode('MODEL_CAPABILITY_MISMATCH',503)
            run_id,_=await engine.db('submit',identity,payload,key,pdf)
        if payload.delivery=='async':
            return JSONResponse({'run_id':run_id,'status':(await engine.db('get',run_id,identity,include_result=False))['status']},status_code=202)
        # The run's stored deadline wins on duplicate submissions; never convert sync to async implicitly.
        until=time.monotonic()+payload.deadline_seconds
        while True:
            output=await engine.db('get',run_id,identity)
            if output['status'] in TERMINAL:
                code=200 if output['status']=='SUCCEEDED' else (504 if output['status']=='EXPIRED' else 502)
                if output.get('error_code') in {'CALLER_BUDGET_EXHAUSTED','KEY_BUDGET_EXHAUSTED'}: code=429
                if output.get('error_code') in {'NO_MODEL_AVAILABLE','MODEL_CAPABILITY_MISMATCH'}: code=503
                output['code']=output.get('error_code')
                output['retryable']=code in {429,503,504}
                output['retry_after_seconds']=5 if code==429 else None
                return JSONResponse(jsonable_encoder(output),status_code=code)
            if time.monotonic()>=until:
                return JSONResponse({'run_id':run_id,'code':'DEADLINE_EXCEEDED','retryable':False},status_code=504)
            if await request.is_disconnected(): return JSONResponse({'run_id':run_id,'code':'CLIENT_DISCONNECTED'},status_code=499)
            await asyncio.sleep(.2)

    @app.get('/v1/runs/{run_id}')
    async def get_run(run_id: UUID,identity=Depends(caller)):
        return await engine.db('get',str(run_id),identity)

    @app.post('/v1/runs/{run_id}/cancel')
    async def cancel(run_id: UUID,identity=Depends(caller)):
        return await engine.db('cancel',str(run_id),identity)

    @app.get('/v1/runs/{run_id}/events')
    async def events(run_id: UUID,request: Request,identity=Depends(caller)):
        await engine.db('get',str(run_id),identity,include_result=False)
        try: after=max(0,int(request.headers.get('Last-Event-ID','0')))
        except ValueError: raise RuntimeErrorCode('INVALID_EVENT_ID',400)
        async def stream():
            nonlocal after
            while not await request.is_disconnected():
                rows=await engine.db('events',str(run_id),after)
                for row in rows:
                    after=row['id']
                    yield f"id: {after}\nevent: {row['kind']}\ndata: {json.dumps(jsonable_encoder(row['data']))}\n\n"
                status=(await engine.db('get',str(run_id),identity,include_result=False))['status']
                if status in TERMINAL and not rows: return
                yield ': keepalive\n\n'
                await asyncio.sleep(1)
        return StreamingResponse(stream(),media_type='text/event-stream',headers={'X-Accel-Buffering':'no'})

    @app.get('/admin/api/callers')
    def caller_policies():
        return [{'name':name,'models':policy.models,'operation_prefixes':policy.operation_prefixes,
                 'concurrency':policy.concurrency,'queue_limit':policy.queue_limit,
                 'daily_tokens':policy.daily_tokens} for name,policy in config.callers.items()]

    @app.get('/admin/api/providers')
    async def providers():
        if catalog is None:raise RuntimeErrorCode('CONFIG_NOT_CONFIGURED',503)
        try:return catalog.public()
        except OSError:raise RuntimeErrorCode('CONFIG_STORAGE_UNAVAILABLE',503) from None

    @app.put('/admin/api/providers')
    async def save_providers(request: Request):
        if catalog is None:raise RuntimeErrorCode('CONFIG_NOT_CONFIGURED',503)
        try:
            body=await request.body()
            if len(body)>2*1024*1024:raise RuntimeErrorCode('INPUT_TOO_LARGE',413)
            update=json.loads(body)
            payload={'providers':update['providers']}
            revision=update.get('revision','')
            async with configuration_lock:
                if await engine.db('has_active_runs'):raise RuntimeErrorCode('RUNTIME_BUSY',409)
                # File operations stay within the admission lock. Applying this
                # small catalog has no await between persistence and activation.
                return catalog.save(payload,revision)
        except (ValidationError,ValueError,TypeError,KeyError,AttributeError):
            raise RuntimeErrorCode('INVALID_PROVIDER_CONFIG',422) from None
        except OSError:raise RuntimeErrorCode('CONFIG_STORAGE_UNAVAILABLE',503) from None

    @app.get('/admin/api/models')
    def models():
        return [{'name':name,'provider':e.provider,'model':e.model,'protocol':e.protocol,
          'identity':e.identity,'pdf_direct':e.pdf_direct,'maximum_output_tokens':e.maximum_output_tokens,
          'credentials':[{'id':c.id,'concurrency':c.concurrency,'rpm':c.rpm,'tpm':c.tpm,'daily_tokens':c.daily_tokens}
                         for c in e.credentials]} for name,e in config.endpoints.items()]

    @app.get('/admin/api/runs')
    async def runs(caller: str | None=None,status: str | None=None,client_reference: str | None=None,limit: int=50):
        return await engine.db('listing',caller=caller,status=status,client_reference=client_reference,limit=min(100,max(1,limit)))

    @app.get('/admin/api/runs/{run_id}')
    async def admin_run(run_id: UUID):
        # Operators see metadata and attempts, never decrypted business results/prompts.
        return await engine.db('get',str(run_id),include_result=False)

    @app.post('/admin/api/runs/{run_id}/cancel')
    async def admin_cancel(run_id: UUID): return await engine.db('cancel',str(run_id))

    @app.get('/admin/api/summary')
    async def summary():
        def query():
            with runtime.transaction() as cur:
                cur.execute('SELECT status,count(*) count FROM runs GROUP BY status')
                statuses=[dict(r) for r in cur.fetchall()]
                cur.execute('''SELECT caller,provider,actual_model,count(*) attempts,
                  COALESCE(sum(input_tokens),0) input_tokens,COALESCE(sum(output_tokens),0) output_tokens,
                  count(*) FILTER(WHERE usage_unknown) unknown_usage,
                  percentile_cont(0.95) WITHIN GROUP(ORDER BY provider_ms) p95_provider_ms
                  FROM attempts WHERE started_at>now()-interval '24 hours' GROUP BY caller,provider,actual_model''')
                return {'environment':config.environment,'statuses':statuses,'usage_24h':[dict(r) for r in cur.fetchall()]}
        return await asyncio.to_thread(query)

    return app
