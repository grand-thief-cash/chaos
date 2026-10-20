from __future__ import annotations

import json
import time
from dataclasses import dataclass
import httpx
from .config import Endpoint
from .contracts import RunRequest


@dataclass
class ProviderResult:
    content: str
    actual_model: str
    identity_source: str
    usage: dict
    provider_ms: int


class ProviderFailure(Exception):
    def __init__(self,code, *, usage=None, actual_model=None, unknown=False, cooldown=0):
        self.code,self.usage,self.actual_model=code,usage,actual_model
        self.unknown,self.cooldown=unknown,cooldown
        super().__init__(code)


def build_payload(endpoint: Endpoint, request: RunRequest, content, *, repair=False):
    instructions=request.instructions
    system=instructions.system_prompt
    user=instructions.user_prompt
    if repair:
        system='Convert the supplied output into valid JSON matching the schema. Repair format only. Do not add facts. Return JSON only.'
        user=''
    if isinstance(content,list) and request.input.type=='pdf_upload' and not repair:
        user_content=[{'type':'text','text':user}]+content
    else:
        user_content=user+'\n'+(content if isinstance(content,str) else json.dumps(content,ensure_ascii=False))
    messages=[{'role':'system','content':system},{'role':'user','content':user_content}]
    tokens=min(request.max_tokens,endpoint.maximum_output_tokens)
    temperature=0 if repair else (endpoint.temperature if request.temperature is None else request.temperature)
    thinking=request.thinking_mode or endpoint.thinking_mode
    if endpoint.protocol=='ollama':
        payload={'model':endpoint.model,'messages':messages,'stream':False,'think':thinking=='enabled',
          'options':{'temperature':temperature,'num_predict':tokens,'num_ctx':endpoint.context_window_tokens}}
        if endpoint.response_format_api and instructions.response_mode!='text':
            payload['format']=instructions.response_schema or 'json'
        base=endpoint.base_url.rstrip('/')
        return (base[:-3] if base.endswith('/v1') else base)+'/api/chat',payload
    payload={'model':endpoint.model,'messages':messages,'stream':False,'max_tokens':tokens,'temperature':temperature}
    if instructions.response_mode!='text':
        if endpoint.response_format_api:
            if instructions.response_schema and endpoint.structured_output_mode=='json_schema':
                payload['response_format']={'type':'json_schema','json_schema':{
                  'name':'leto_response','strict':True,'schema':instructions.response_schema}}
            else: payload['response_format']={'type':'json_object'}
        if instructions.response_schema and (not endpoint.response_format_api or endpoint.structured_output_mode!='json_schema'):
            suffix='\nReturn JSON conforming to this schema:\n'+json.dumps(instructions.response_schema,ensure_ascii=False)
            if isinstance(user_content,list): user_content[0]['text']+=suffix
            else: messages[-1]['content']+=suffix
    if 'qwen3' in endpoint.model.lower() and isinstance(messages[-1]['content'],str) and thinking!='enabled':
        messages[-1]['content']+='\n/no_think'
    if thinking:
        if endpoint.provider=='openrouter':
            if thinking=='enabled': payload['reasoning']={'enabled':True}
        elif endpoint.provider=='zhipu_text': payload['thinking']={'type':thinking}
    payload.update(endpoint.extra_body)
    return endpoint.base_url.rstrip('/')+'/chat/completions',payload


class Provider:
    def __init__(self, *, transport=None): self.transport=transport

    async def call(self,endpoint,request,content,api_key,timeout,*,repair=False):
        url,payload=build_payload(endpoint,request,content,repair=repair)
        start=time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout,connect=min(5,timeout)),
                                         transport=self.transport,follow_redirects=False,trust_env=False) as client:
                response=await client.post(url,json=payload,headers={'Authorization':f'Bearer {api_key}'} if api_key else {})
        except (httpx.ConnectTimeout,httpx.ConnectError) as exc:
            raise ProviderFailure('PROVIDER_UNREACHABLE',usage={'input_tokens':0,'output_tokens':0,'token_source':'not_sent'},
                                  unknown=False,cooldown=15) from exc
        except httpx.TimeoutException as exc:
            raise ProviderFailure('PROVIDER_TIMEOUT',unknown=True,cooldown=30) from exc
        except httpx.HTTPError as exc:
            raise ProviderFailure('PROVIDER_NETWORK_ERROR',unknown=True,cooldown=15) from exc
        if not response.is_success:
            cooldown=0
            if response.status_code==429:
                try: cooldown=min(1800,max(1,float(response.headers.get('Retry-After','30'))))
                except ValueError: cooldown=30
            code='RATE_LIMITED' if response.status_code==429 else ('CREDENTIAL_REJECTED' if response.status_code in {401,402,403} else 'PROVIDER_HTTP_ERROR')
            raise ProviderFailure(code,
                                  unknown=response.status_code>=500,cooldown=cooldown or 15)
        try:
            if len(response.content)>4*1024*1024: raise ValueError('response too large')
            body=response.json()
            actual=body.get('model')
            source='provider_response'
            if not isinstance(actual,str) or not actual.strip():
                if endpoint.identity=='fixed': actual,source=endpoint.model,'fixed_endpoint_config'
                else: raise ProviderFailure('MODEL_IDENTITY_UNVERIFIED',unknown=True)
            if endpoint.protocol=='ollama':
                content=body['message']['content']
                usage={'input_tokens':body.get('prompt_eval_count'),'output_tokens':body.get('eval_count')}
                truncated=body.get('done_reason')=='length'
            else:
                choice=body['choices'][0]
                content=choice['message']['content']
                usage={'input_tokens':body.get('usage',{}).get('prompt_tokens'),
                       'output_tokens':body.get('usage',{}).get('completion_tokens')}
                truncated=choice.get('finish_reason')=='length'
            if truncated: raise ProviderFailure('OUTPUT_TRUNCATED',usage=usage,actual_model=actual)
            if not isinstance(content,str) or not content.strip():
                raise ProviderFailure('OUTPUT_EMPTY',usage=usage,actual_model=actual)
            return ProviderResult(content,actual,source,usage,int((time.monotonic()-start)*1000))
        except (ValueError,KeyError,IndexError,TypeError) as exc:
            raise ProviderFailure('PROVIDER_ENVELOPE_INVALID',unknown=True) from exc
