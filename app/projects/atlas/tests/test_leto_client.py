from types import SimpleNamespace
import json
import httpx
import pytest
from pydantic import BaseModel
from atlas.core.clients.leto_client import LetoModelClient
from atlas.models import LLMAPIKeyCfg,LLMModelCfg,LLMCapabilitiesCfg,ModelProvider


def model():
    return LLMModelCfg(provider=ModelProvider.OLLAMA,base_url='http://upstream-forbidden/v1',model='fixed',
      capabilities=LLMCapabilitiesCfg(text_extraction=True,structured_output=True),api_keys=[LLMAPIKeyCfg(key='upstream-secret')])


@pytest.mark.asyncio
async def test_all_model_requests_use_runtime_not_provider(monkeypatch,tmp_path):
    monkeypatch.setenv('LETO_ATLAS_TOKEN','service-token')
    requests=[]
    def handler(req):
        assert req.url.host=='leto'
        assert req.headers['Authorization']=='Bearer service-token'
        assert 'upstream-secret' not in req.content.decode()
        requests.append(json.loads(req.content))
        return httpx.Response(200,json={'run_id':'run-1','status':'SUCCEEDED','result':{'ok':True},
          'model_execution':{'actual_model':'actual-v2'}})
    cfg=SimpleNamespace(base_url='http://leto',token_env='LETO_ATLAS_TOKEN',asynchronous=False)
    c=LetoModelClient('local',model(),cfg,client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    content=await c.complete_text(prompt='system\n\ntask',extracted_text='[page 1] evidence',filename='x.pdf')
    assert json.loads(content)=={'ok':True}
    assert c.consume_response_model()=='actual-v2'
    assert c.consume_response_model() is None
    class Response(BaseModel): ok:bool
    result=await c.complete_model(Response,system_prompt='sys',user_prompt='business prompt')
    assert result.ok
    assert requests[1]['instructions']['response_schema']['properties']['ok']['type']=='boolean'
    assert c.get_execution_metadata()['actual_model']=='actual-v2'
    c.set_client_reference('business-extraction-run')
    credential=tmp_path/'atlas.env';credential.write_text('LETO_ATLAS_TOKEN=service-token\n')
    cfg.credential_file=str(credential);monkeypatch.delenv('LETO_ATLAS_TOKEN')
    await c.complete_text(prompt='task',extracted_text='prepared',filename='file.pdf')
    assert requests[-1]['client_reference']=='business-extraction-run'
    assert c.consume_execution_metadata()['run_id']=='run-1'
    assert c.consume_execution_metadata() is None
    await c.close()


def test_runtime_wiring_never_constructs_provider_key_pool(monkeypatch):
    from atlas.core.config_manager import ConfigManager
    import atlas.application.runtime as runtime
    config=ConfigManager().init_config(path='config/config.yaml',env='test')
    config.model_runtime.enabled=True
    monkeypatch.setattr(runtime,'_build_key_pool',lambda *args,**kwargs: (_ for _ in ()).throw(AssertionError('provider key pool constructed')))
    built=runtime.build_runtime(config)
    assert isinstance(built.extraction_orchestrator.extractor.llm,LetoModelClient)
    assert isinstance(built.discovery_orchestrator.agent_client,LetoModelClient)
