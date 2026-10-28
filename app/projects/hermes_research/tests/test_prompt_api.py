"""Published prompts must show frozen execution inputs rather than live templates."""
from hashlib import sha256
from fastapi.testclient import TestClient
from hermes_research.api import create_app
from hermes_research.engine import Engine
from hermes_research.storage import encode
from test_research import setup


def published(tmp_path):
    settings, store = setup(tmp_path)
    engine = Engine(settings, store)
    run, _ = engine.enqueue({})
    item = run["items"][0]
    prompt_key = f"agent_research/research_report/{run['period']}/market/market/{run['run_id']}/attempts/1/prompt.json"
    query = {"分层提示文件": item["prompt_documents"], "输出JSONSchema": run["schema"], "写入文件": "/data/research/report.json"}
    store.put(prompt_key, query)
    report_key = prompt_key.rsplit("/attempts", 1)[0] + "/report.json"
    store.put(report_key, {"run_id": run["run_id"], "prompt_sha256": item["prompt_sha256"], "schema_sha256": run["schema_sha256"], "artifacts": {"prompt": prompt_key}})
    item.update(status="succeeded", object_key=report_key)
    engine.state.save(run)
    return settings, store, run, query, prompt_key


def test_prompt_uses_archived_query_despite_live_template_changes(tmp_path):
    settings, store, run, query, prompt_key = published(tmp_path)
    store.put("agent_research/prompt/v1/common.json", {"规则": "changed live template must not replace frozen prompt"})
    with TestClient(create_app(settings, store, start_worker=False)) as client:
        response = client.get(f"/api/v1/research/reports/{run['run_id']}/market/prompt")
        assert response.status_code == 200
        value = response.json()["data"]
        assert value["query"] == query and value["prompt_key"] == prompt_key
        assert value["query_sha256"] == sha256(store.get_bytes(prompt_key)).hexdigest()
        assert value["documents"][0]["document"] == {"规则": "不编造数据"}
        assert value["documents"][0]["sha256"] == sha256(encode({"规则": "不编造数据"})).hexdigest()
        assert client.get(f"/api/v1/research/reports/{run['run_id']}/unknown/prompt").status_code == 404
        assert client.post(f"/api/v1/research/reports/{run['run_id']}/market/prompt").status_code == 405


def test_prompt_rejects_mutated_frozen_document_and_unrelated_object(tmp_path):
    settings, store, run, query, prompt_key = published(tmp_path)
    with TestClient(create_app(settings, store, start_worker=False)) as client:
        query["分层提示文件"][0]["document"] = {"篡改": True}
        store.put(prompt_key, query)
        assert client.get(f"/api/v1/research/reports/{run['run_id']}/market/prompt").status_code == 409
        report_key = run["items"][0]["object_key"]
        envelope = store.get(report_key)
        envelope["artifacts"]["prompt"] = "agent_research/prompt/v1/private.json"
        store.put(report_key, envelope)
        assert client.get(f"/api/v1/research/reports/{run['run_id']}/market/prompt").status_code == 404
