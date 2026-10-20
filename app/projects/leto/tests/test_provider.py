import json
import httpx
import pytest
from leto.config import Endpoint
from leto.provider import Provider,ProviderFailure,build_payload
from test_contracts import request


def endpoint(**kwargs):
    return Endpoint(provider='test',base_url='http://model/v1',model='fixed',credentials=[{'id':'slot'}],**kwargs)


@pytest.mark.asyncio
async def test_actual_identity_and_usage():
    def respond(r):
        assert json.loads(r.content)['stream'] is False
        return httpx.Response(200,json={'model':'actual-v2','choices':[{'message':{'content':'{"ok":true}'}}],
          'usage':{'prompt_tokens':20,'completion_tokens':10}})
    output=await Provider(transport=httpx.MockTransport(respond)).call(endpoint(),request(),{},'',10)
    assert output.actual_model=='actual-v2'
    assert output.usage=={'input_tokens':20,'output_tokens':10}


@pytest.mark.asyncio
async def test_dynamic_model_without_identity_rejected():
    provider=Provider(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'choices':[{'message':{'content':'{}'}}]})))
    with pytest.raises(ProviderFailure,match='MODEL_IDENTITY_UNVERIFIED'):
        await provider.call(endpoint(),request(),{},'',10)
    result=await provider.call(endpoint(identity='fixed'),request(),{},'',10)
    assert result.identity_source=='fixed_endpoint_config'


@pytest.mark.asyncio
async def test_retry_after_and_timeout_unknown():
    p=Provider(transport=httpx.MockTransport(lambda r:httpx.Response(429,headers={'Retry-After':'73'})))
    with pytest.raises(ProviderFailure) as exc: await p.call(endpoint(),request(),{},'',10)
    assert exc.value.cooldown==73
    def timeout(r): raise httpx.ReadTimeout('timeout')
    with pytest.raises(ProviderFailure) as exc:
        await Provider(transport=httpx.MockTransport(timeout)).call(endpoint(),request(),{},'',10)
    assert exc.value.unknown


def test_ollama_native_and_merged_context_are_data():
    url,payload=build_payload(endpoint(protocol='ollama'),request(),{'evidence':42})
    assert url=='http://model/api/chat' and payload['think'] is False
    _,payload=build_payload(endpoint(),request(),[{'map':'result'}])
    assert isinstance(payload['messages'][-1]['content'],str)


@pytest.mark.asyncio
async def test_length_failure_keeps_billable_usage():
    p=Provider(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'model':'actual',
      'choices':[{'finish_reason':'length','message':{'content':'{}'}}],
      'usage':{'prompt_tokens':25,'completion_tokens':12}})))
    with pytest.raises(ProviderFailure) as exc: await p.call(endpoint(),request(),{},'',10)
    assert exc.value.usage['output_tokens']==12


@pytest.mark.asyncio
async def test_connect_failure_is_unbilled_and_bounded():
    def failed(r): raise httpx.ConnectTimeout('unreachable')
    with pytest.raises(ProviderFailure) as exc:
        await Provider(transport=httpx.MockTransport(failed)).call(endpoint(),request(),{},'',120)
    assert exc.value.code=='PROVIDER_UNREACHABLE' and not exc.value.unknown
    assert exc.value.usage['input_tokens']==0 and exc.value.usage['token_source']=='not_sent'
