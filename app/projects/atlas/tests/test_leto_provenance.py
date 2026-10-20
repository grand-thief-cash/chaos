from types import SimpleNamespace
import pytest
from atlas.application import ExtractionOrchestrator
from atlas.application.free_extraction_runner import FreeExtractionRunner
from atlas.knowledge_production.extractor import WholePDFExtractor
from atlas.models import ResearchReport,FreeExtractionResult
from atlas.models.configs import LLMHarnessCfg
from atlas.core.llm.harness import FailoverLLMClient
from tests.test_phase1a_extraction import FakeLLM,FakeStore,FakeReader,FakeUnlocker


class RuntimeLLM(FakeLLM):
    def set_client_reference(self,value): self.reference=value
    def get_execution_metadata(self): return {'actual_model':'routed-final-v2','run_id':'runtime-run'}
    def consume_execution_metadata(self): return self.get_execution_metadata()


def report():
    return ResearchReport(source='eastmoney',resource_id='r1',report_type='stock',publish_date='2026-07-01',
      title='公司深度报告',org_name='测试',pdf_object_key='r1.pdf',status='downloaded')


@pytest.mark.asyncio
async def test_business_run_records_actual_model_and_runtime_reference():
    llm=RuntimeLLM();store=FakeStore()
    orchestrator=ExtractionOrchestrator(reader=FakeReader(),store=store,extractor=WholePDFExtractor(llm,maximum_total_attempts=2),
      unlocker=FakeUnlocker(),pipeline_version='atlas-kg-v1')
    result=await orchestrator.run_document(report(),semantic_config={'version':'atlas-semantic-v1'},report_profile={'enabled_for_production':True})
    assert result.status=='SUCCEEDED' and result.model_id=='routed-final-v2'
    assert store.runs[-1].model_id=='routed-final-v2' and llm.reference==str(result.id)
    assert llm.model_id=='fake-qwen'


@pytest.mark.asyncio
async def test_free_extraction_records_final_model_without_changing_content():
    llm=RuntimeLLM();store=FakeStore()
    class Extractor:
        prompt_builder=SimpleNamespace(signature=lambda *_:'stable-prompt')
        async def extract(self,**kwargs):
            return FreeExtractionResult(document_id=kwargs['document_id'],report_type='stock',content={'value':42}),1
    extractor=Extractor();extractor.llm=llm
    result=await FreeExtractionRunner(reader=FakeReader(),store=store,extractor=extractor,unlocker=FakeUnlocker(),pipeline_version='v1').run_document(report(),report_profile={})
    assert result.run.status=='SUCCEEDED' and result.run.model_id=='routed-final-v2'
    assert result.result.content=={'value':42} and llm.reference==str(result.run.id)


@pytest.mark.asyncio
async def test_harness_preserves_runtime_metadata_after_provider_identity_consumed():
    class Client(RuntimeLLM):
        async def complete_text(self,**kwargs): return '{}'
        def consume_response_model(self): return 'routed-final-v2'
    client=Client();harness=FailoverLLMClient([('candidate',client)],LLMHarnessCfg(models=['candidate']))
    harness.set_client_reference('business-run')
    await harness.complete_text(prompt='schema',extracted_text='prepared',filename='x')
    assert harness.consume_execution_metadata()['actual_model']=='routed-final-v2'
    assert harness.consume_execution_metadata() is None and client.reference=='business-run'
