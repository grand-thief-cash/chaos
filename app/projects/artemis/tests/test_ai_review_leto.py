from types import SimpleNamespace
import json
import httpx
from artemis.services.ai_review import AIReviewService


def test_review_runtime_contract_and_original_response(monkeypatch,tmp_path):
    monkeypatch.setenv('LETO_ARTEMIS_TOKEN','service')
    seen=[]
    def handler(req):
        assert req.url.host=='leto'
        assert req.headers['Authorization']=='Bearer service'
        seen.append(json.loads(req.content))
        return httpx.Response(200,json={'run_id':'runtime-1','status':'SUCCEEDED','result':{'conclusion':'稳健'},
          'model_execution':{'provider':'openrouter','requested_model':'openrouter/free','actual_model':'real-v1',
            'format_repaired':True},'attempts':[{'status':'FAILED'},{'status':'SUCCEEDED'}]})
    original=httpx.Client
    monkeypatch.setattr(httpx,'Client',lambda **kwargs:original(transport=httpx.MockTransport(handler),**kwargs))
    config=SimpleNamespace(runtime_token_env='LETO_ARTEMIS_TOKEN',runtime_base_url='http://leto',timeout_seconds=10,
      runtime_model='openrouter-free',maximum_output_tokens=3000,temperature=0)
    result=AIReviewService._runtime_review(config,{'anonymous':True},'domain rules')
    assert result['routed_model']=='real-v1' and result['review']['conclusion']=='稳健'
    assert result['runtime_run_id']=='runtime-1' and result['format_repaired'] is True
    assert seen[0]['input']['content']=={'anonymous':True}
    assert seen[0]['instructions']['system_prompt']=='domain rules'
    credential=tmp_path/'artemis.env';credential.write_text('LETO_ARTEMIS_TOKEN=service\n')
    config.runtime_credential_file=str(credential);monkeypatch.delenv('LETO_ARTEMIS_TOKEN')
    result=AIReviewService._runtime_review(config,{'anonymous':True},'domain rules')
    assert result['routed_model']=='real-v1'
