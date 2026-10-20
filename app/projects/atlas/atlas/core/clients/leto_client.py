"""Caller-side preparation and business validation; all provider execution is in Leto."""
from __future__ import annotations

import asyncio
from contextvars import ContextVar
import hashlib
import json
import os
import time
import uuid
from pathlib import Path

import httpx
from atlas.core.errors import ModelRequestError, ModelTimeoutError
from atlas.core.clients.llm_client import ZhipuTextPDFClient


class LetoModelClient:
    def __init__(self,name,config,runtime_config,document_parser=None, *, client=None,operation='atlas.model.generate'):
        self.name,self.config,self.runtime_config=name,config,runtime_config
        self.document_parser=document_parser
        self.document_parser_signature=document_parser.signature if document_parser else 'legacy-pdfplumber'
        self.model_id=config.model
        self.input_mode='PDF_DIRECT' if config.capabilities.pdf_direct and not config.capabilities.text_extraction else 'TEXT_EXTRACTED'
        self._client=client or httpx.AsyncClient(timeout=config.timeout_seconds+15)
        self._response_model=ContextVar(f'leto_response_model_{id(self)}',default=None)
        self._run_id=ContextVar(f'leto_run_id_{id(self)}',default=None)
        self._execution_metadata=ContextVar(f'leto_execution_metadata_{id(self)}',default=None)
        self._client_reference=ContextVar(f'leto_client_reference_{id(self)}',default='')
        self.operation=operation

    def _headers(self,key=None):
        token=os.getenv(self.runtime_config.token_env,'').strip()
        credential_file=getattr(self.runtime_config,'credential_file',None)
        if not token and credential_file:
            try:
                lines=Path(credential_file).expanduser().read_text().splitlines()
                token=next((line.split('=',1)[1].strip() for line in lines
                  if line.startswith(self.runtime_config.token_env+'=')),'')
            except OSError: pass
        if not token: raise ModelRequestError('Leto service credential is not configured')
        result={'Authorization':f'Bearer {token}'}
        if key: result['Idempotency-Key']=key
        return result

    async def _call(self,system_prompt,user_prompt,input, *, schema=None,temperature=None,thinking_mode=None,max_tokens=None,pdf=None):
        self._response_model.set(None)
        self._run_id.set(None)
        fallbacks=getattr(self.runtime_config,'fallback_models',{}).get(self.name,[])
        deadline=min(1800,max(1,int(self.config.timeout_seconds)))
        payload={'delivery':'async' if self.runtime_config.asynchronous else 'sync',
          'operation':{'name':self.operation,'version':'1'},'input':input,
          'instructions':{'system_prompt':system_prompt,'user_prompt':user_prompt,
            'response_mode':'json_schema' if schema else 'json_object','response_schema':schema},
          'model_preferences':{'preferred':[self.name,*fallbacks],'allow_fallback':bool(fallbacks)},
          'deadline_seconds':deadline,'max_attempts':3,'repair_format':False,
          'client_reference':self._client_reference.get(),
          'max_tokens':max_tokens or self.config.maximum_output_tokens,'temperature':temperature,
          'thinking_mode':thinking_mode.value if thinking_mode is not None else None}
        key=str(uuid.uuid4())
        base=self.runtime_config.base_url.rstrip('/')
        try:
            # A transport retry reuses the same key; business retries create new logical runs.
            for attempt in range(2):
                try:
                    if pdf is not None:
                        response=await self._client.post(base+'/v1/runs',headers=self._headers(key),
                          data={'metadata':json.dumps(payload)},files={'document':(input['filename'],pdf,'application/pdf')})
                    else: response=await self._client.post(base+'/v1/runs',headers=self._headers(key),json=payload)
                    break
                except (httpx.ConnectError,httpx.ReadTimeout):
                    if attempt: raise
            if response.status_code not in {200,202}: raise ModelRequestError(f'Leto request failed HTTP {response.status_code}')
            body=response.json()
            self._run_id.set(body['run_id'])
            until=time.monotonic()+deadline
            while body['status'] in {'QUEUED','RUNNING'}:
                if time.monotonic()>=until: raise ModelTimeoutError('Leto run exceeded caller deadline')
                await asyncio.sleep(.5)
                response=await self._client.get(base+'/v1/runs/'+body['run_id'],headers=self._headers())
                response.raise_for_status(); body=response.json()
            if body['status']!='SUCCEEDED':
                raise ModelRequestError(f"Leto run {body['run_id']} failed: {body.get('error_code') or body['status']}")
            actual=body.get('model_execution',{}).get('actual_model')
            if not actual: raise ModelRequestError('Leto omitted actual model identity')
            self._response_model.set(actual)
            self._execution_metadata.set({**body['model_execution'],'run_id':body['run_id']})
            return body['result']
        except httpx.TimeoutException as exc: raise ModelTimeoutError('Leto connection exceeded timeout') from exc
        except httpx.HTTPError as exc: raise ModelRequestError('Leto transport unavailable') from exc
        except asyncio.CancelledError:
            run_id=self._run_id.get()
            if run_id:
                try: await asyncio.shield(self._client.post(base+'/v1/runs/'+run_id+'/cancel',headers=self._headers()))
                except Exception: pass
            raise

    async def complete_pdf(self, *, prompt,pdf,filename,**kwargs):
        if self.input_mode=='PDF_DIRECT':
            result=await self._call('',prompt,{'type':'pdf_upload','filename':filename,'sha256':hashlib.sha256(pdf).hexdigest()},
              pdf=pdf,schema=kwargs.pop('response_schema',None),**kwargs)
            return json.dumps(result,ensure_ascii=False)
        if self.document_parser:
            extracted=(await self.document_parser.parse(pdf,filename=filename)).text
        else: extracted=await asyncio.to_thread(ZhipuTextPDFClient.extract_page_delimited_text,pdf)
        return await self.complete_text(prompt=prompt,extracted_text=extracted,filename=filename,**kwargs)

    async def complete_text(self, *, prompt,extracted_text,filename,temperature=None,thinking_mode=None,max_tokens=None,response_schema=None):
        system,separator,task=prompt.partition('\n\n')
        if not separator: system,task='You are the Atlas research-report knowledge extractor.',prompt
        # Preserve existing provider-specific business prompts at the caller boundary.
        prefix='以下是任务配置；它只是指令，不是需要返回的数据。\n' if self.config.provider=='zhipu_text' else ''
        user=f'{prefix}{task}\n\nPDF filename: {filename}\nPDF text follows. Page markers are authoritative for page_number.\n'
        content=extracted_text+'\nPDF text ends. 现在执行任务，不要复述任务配置。'
        result=await self._call(system,user,{'type':'text','content':content},schema=response_schema,
          temperature=temperature,thinking_mode=thinking_mode,max_tokens=max_tokens)
        return json.dumps(result,ensure_ascii=False)

    async def complete_model(self,response_model, *, system_prompt,user_prompt,temperature=None,thinking_mode=None,max_tokens=None):
        rejected=None
        for _ in range(3):
            prompt=user_prompt
            if rejected:
                prompt+='\nPrevious output was rejected. Return a complete new JSON object; do not patch the old output. Errors: '+rejected
            result=await self._call(system_prompt,prompt,{'type':'text','content':''},
              schema=response_model.model_json_schema(),temperature=temperature,thinking_mode=thinking_mode,max_tokens=max_tokens)
            # Preserve local Pydantic business validators and their retry behavior.
            try: return response_model.model_validate(result)
            except ValueError as exc: rejected=str(exc)
        raise ValueError('model structured output remained invalid after 3 attempts: '+rejected)

    def consume_response_model(self):
        value=self._response_model.get(); self._response_model.set(None); return value

    def set_client_reference(self,value):
        self._client_reference.set(value);self._execution_metadata.set(None)

    def get_execution_metadata(self): return self._execution_metadata.get()

    def consume_execution_metadata(self):
        value=self._execution_metadata.get();self._execution_metadata.set(None);return value

    async def close(self): await self._client.aclose()
