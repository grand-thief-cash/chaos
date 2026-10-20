from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime,timezone
from .config import secret
from .contracts import RunRequest, validate_output
from .provider import Provider, ProviderFailure
from .store import RuntimeErrorCode

logger=logging.getLogger('leto')


class Engine:
    def __init__(self,store,provider=None):
        self.store=store
        self.config=store.config
        self.provider=provider or Provider()
        self.tasks=[]
        self.key_cursor={}

    async def db(self,method,*args,**kwargs):
        return await asyncio.to_thread(getattr(self.store,method),*args,**kwargs)

    async def start(self):
        self.tasks=[asyncio.create_task(self.worker()) for _ in range(self.config.workers)]
        self.tasks.append(asyncio.create_task(self.reaper()))

    async def stop(self):
        for task in self.tasks: task.cancel()
        await asyncio.gather(*self.tasks,return_exceptions=True)

    async def reaper(self):
        while True:
            try: await self.db('recover')
            except Exception: logger.error('runtime recovery failed')
            await asyncio.sleep(15)

    async def heartbeat(self,run):
        while True:
            if not await self.db('heartbeat',run['id'],run['fence']): return
            await asyncio.sleep(10)

    async def worker(self):
        while True:
            try:
                run=await self.db('claim')
                if run: await self.execute(run)
                else: await asyncio.sleep(.25)
            except asyncio.CancelledError: raise
            except Exception: logger.error('worker operation failed'); await asyncio.sleep(1)

    async def execute(self,run):
        heartbeat=asyncio.create_task(self.heartbeat(run))
        try:
            payload=self.store.decrypt(run['payload'])
            pdf=payload.pop('_pdf_b64',None)
            request=RunRequest.model_validate(payload)
            if request.input.type=='pdf_upload':
                content=[{'type':'file','file':{'filename':request.input.filename,
                  'file_data':'data:application/pdf;base64,'+pdf}}]
            else: content=request.input.content
            counter=[0]
            if request.input.type=='text_chunks':
                parts=[]
                for i,chunk in enumerate(request.input.chunks):
                    result,_=await self.stage(run,request,chunk,f'map.{i+1}',counter)
                    parts.append(result)
                merge=request.model_copy(deep=True)
                merge.instructions.user_prompt=request.instructions.merge_prompt
                result,meta=await self.stage(run,merge,parts,'merge',counter)
            else: result,meta=await self.stage(run,request,content,'generate',counter)
            await self.db('finish_run',run,result=result,meta=meta)
        except RuntimeErrorCode as exc:
            await self.db('finish_run',run,error_code=exc.code)
        except asyncio.CancelledError: raise
        except Exception:
            logger.error('run failed run_id=%s',run['id'])
            await self.db('finish_run',run,error_code='EXECUTION_FAILED')
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat,return_exceptions=True)

    async def stage(self,run,request,content,stage,counter):
        names=request.model_preferences.preferred
        if not request.model_preferences.allow_fallback: names=names[:1]
        last='NO_MODEL_AVAILABLE'
        repair_content=None
        repaired=False
        while counter[0]<request.max_attempts:
            acquired=False
            exhausted_keys=0
            capacity_wait=False
            for name in names:
                endpoint=self.config.endpoints[name]
                if request.input.type=='pdf_upload' and not endpoint.pdf_direct:
                    last='MODEL_CAPABILITY_MISMATCH'; continue
                call_content=repair_content if repair_content is not None else content
                # UTF-8 bytes form a conservative text-token reservation, not a tokenizer claim.
                # PDF reserve the endpoint context limit; provider usage remains authoritative.
                input_estimate=(endpoint.context_window_tokens if isinstance(call_content,list) and request.input.type=='pdf_upload'
                  else len(json.dumps(call_content,ensure_ascii=False).encode())+
                       len((request.instructions.system_prompt+request.instructions.user_prompt).encode())+256)
                output_cap=min(request.max_tokens,endpoint.maximum_output_tokens)
                reservation=input_estimate+output_cap
                if request.input.type!='pdf_upload' and input_estimate>endpoint.context_window_tokens*4:
                    last='INPUT_CONTEXT_TOO_LARGE'; continue
                remaining=(run['deadline_at']-datetime.now(timezone.utc)).total_seconds()
                if remaining<=0: raise RuntimeErrorCode('DEADLINE_EXCEEDED',504)
                if not await self.db('alive',run['id'],run['fence']): raise RuntimeErrorCode('RUN_STOPPED',409)
                timeout=min(endpoint.timeout_seconds,remaining)
                attempt=None
                offset=self.key_cursor.get(name,0)%len(endpoint.credentials)
                credentials=endpoint.credentials[offset:]+endpoint.credentials[:offset]
                for credential in credentials:
                    try:attempt=await self.db('acquire_attempt',run,name,credential,stage,reservation,timeout)
                    except RuntimeErrorCode as exc:
                        if exc.code!='KEY_BUDGET_EXHAUSTED':raise
                        exhausted_keys+=1;last=exc.code;continue
                    if not attempt:capacity_wait=True
                    if attempt: break
                if not attempt: continue
                self.key_cursor[name]=(endpoint.credentials.index(credential)+1)%len(endpoint.credentials)
                acquired=True
                counter[0]+=1
                try:
                    api_key=credential.secret_value.get_secret_value() if credential.secret_value else (secret(credential.secret_env) if credential.secret_env else '')
                    try:
                        output=await asyncio.wait_for(self.provider.call(endpoint,request,call_content,api_key,timeout,
                          repair=repair_content is not None),timeout=timeout)
                    except TimeoutError as exc:
                        raise ProviderFailure('PROVIDER_TIMEOUT',unknown=True,cooldown=30) from exc
                except ProviderFailure as exc:
                    last=exc.code
                    await self.db('finish_attempt',attempt,status='FAILED',error_code=exc.code,
                      actual_model=exc.actual_model,usage=exc.usage,usage_unknown=exc.unknown,cooldown=exc.cooldown)
                    repair_content=None
                except Exception:
                    last='CREDENTIAL_UNAVAILABLE'
                    await self.db('finish_attempt',attempt,status='FAILED',error_code=last)
                else:
                    try:
                        parsed=validate_output(output.content,request.instructions.response_mode,request.instructions.response_schema)
                    except Exception:
                        last='STRUCTURAL_VALIDATION_FAILED'
                        await self.db('finish_attempt',attempt,status='FAILED',error_code=last,actual_model=output.actual_model,
                          identity_source=output.identity_source,usage=output.usage,provider_ms=output.provider_ms)
                        if request.repair_format and not repaired:
                            repair_content=output.content; repaired=True
                        else: repair_content=None
                    else:
                        await self.db('finish_attempt',attempt,status='SUCCEEDED',actual_model=output.actual_model,
                          identity_source=output.identity_source,usage=output.usage,provider_ms=output.provider_ms)
                        return parsed,{'provider':endpoint.provider,'selected_model':name,'requested_model':endpoint.model,
                          'actual_model':output.actual_model,'identity_source':output.identity_source,
                          'identity_verified':True,'successful_attempt':counter[0],
                          'format_repaired':repair_content is not None,'fallback_used':counter[0]>1,
                          'structural_validation':'PASSED'}
                if counter[0]>=request.max_attempts: break
            if not acquired:
                if exhausted_keys and not capacity_wait:raise RuntimeErrorCode('KEY_BUDGET_EXHAUSTED',429)
                if last in {'MODEL_CAPABILITY_MISMATCH','INPUT_CONTEXT_TOO_LARGE'}: break
                await asyncio.sleep(.5)
            else: await asyncio.sleep(.25)
        raise RuntimeErrorCode(last,502)
