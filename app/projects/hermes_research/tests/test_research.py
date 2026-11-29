from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import threading
import time

from fastapi.testclient import TestClient
import pytest

from hermes_research.api import create_app
from hermes_research.config import Settings
from hermes_research.engine import Engine
from hermes_research.executor import HermesExecutor, stream_evidence, native_session, daily_quota_from_protocol
from hermes_research.quota import QuotaClient, next_utc_reset, daily_quota_error
import httpx
import sqlite3
import asyncio
from hermes_research.gateway_control import stop_and_wait
from hermes_research.executor import ControlPendingError
from hermes_research.periods import TZ, now, period_range
from hermes_research.storage import FileStore, encode
from hermes_research.validation import ValidationError, validate_report, load_report

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "prompts/v1/schema/report.schema.json").read_text())


def report(interval=None):
    interval = interval or period_range()
    return {"报告类型": "测试产业周期跟踪周报", "报告周期": {"开始日期": interval["start_date"], "结束日期": interval["end_date"]},
            "生成时间": now(), "数据截止": {}, "总体判断": {"周期位置": "待验证"},
            "机会评估": {"机会": "周期观察", "证据": [], "缺口": []},
            "入场观察": {"触发条件": [], "当前证据": [], "失效条件": []},
            "指标跟踪": [{"name": f"指标{i}", "value": None, "unit": "项", "observation_date": None, "source_ids": [], "quality": "数据不足"} for i in range(6)],
            "六项条件明细": [{"id": str(i), "name": f"条件{i}", "trigger": "阈值待定义", "status": "数据不足", "evidence_ids": [],
                                "counter_evidence": "待验证", "reason": "数据缺失"} for i in range(6)],
            "原始数据台账": [], "计算结果": [], "数据质量审计": {"状态": "数据不完整"},
            "情景分析": [{"name": name, "trigger": "待验证"} for name in ("悲观", "中性", "乐观")],
            "待验证清单": [], "口径与免责": ["研究观察"], "来源清单": []}


def setup(tmp_path, topics=None):
    settings = Settings(db_path=str(tmp_path / "queue.sqlite3"), workspace=str(tmp_path / "work"),
                        api_token="test-internal-token", verify_source_urls=False, retry_seconds=0, max_attempts=1, quota_enabled=False)
    store = FileStore(tmp_path / "objects")
    store.ready()
    topics = topics or [{"id": "market", "category": "market", "title": "大盘风险周报", "prompt_keys": ["agent_research/prompt/v1/common.json"]}]
    store.put(settings.manifest_key, {"version": "v1", "schema_key": "agent_research/prompt/v1/schema.json", "topics": topics})
    store.put("agent_research/prompt/v1/schema.json", SCHEMA)
    store.put("agent_research/prompt/v1/common.json", {"规则": "不编造数据"})
    return settings, store


class FakeExecutor:
    def __init__(self, root, failures=()):
        self.root, self.failures, self.calls = root, set(failures), []

    def execute(self, run, item, upstream, attempt):
        self.calls.append((item["topic_id"], set(upstream), item.get("missing_optional_context")))
        output = self.root / f"{item['topic_id']}-{attempt}.json"
        value = report(run)
        if item["topic_id"] in self.failures:
            value.pop("机会评估")
        output.write_bytes(encode(value))
        return output, {"exit_code": 0, "attempt": attempt, "transcript_tail": "actual test execution"}

    def terminate(self):
        pass


def execute(engine):
    claimed = engine.state.claim()
    engine.execute_run(claimed)
    return engine.state.get(claimed["run_id"])


def test_manual_debug_uses_the_same_plan_without_changing_published_week(tmp_path):
    settings, store = setup(tmp_path)
    runner = FakeExecutor(tmp_path)
    with TestClient(create_app(settings, store, runner, start_worker=False)) as client:
        engine = client.app.state.engine
        arguments = {"topic_ids": ["market"]}
        debug, _ = engine.enqueue(arguments, debug=True)
        scheduled, _ = engine.enqueue(arguments)
        assert debug["period"] == scheduled["period"]
        assert debug["items"][0]["prompt_sha256"] == scheduled["items"][0]["prompt_sha256"]
        debug = execute(engine)
        assert debug["status"] == "succeeded"
        assert "/research_debug/" in debug["items"][0]["object_key"]
        assert client.get(f"/api/v1/research/reports/{debug['run_id']}/market").status_code == 404
        scheduled = execute(engine)
        assert scheduled["status"] == "succeeded"
        assert "/research_report/" in scheduled["items"][0]["object_key"]
        week = client.get(f"/api/v1/research/periods/{scheduled['period']}").json()["data"]
        assert week["run_count"] == 1
        assert all(item["run_id"] == scheduled["run_id"] for item in week["reports"])


def test_complete_iso_week_across_year_and_reject_current_week():
    clock = datetime(2027, 1, 4, 8, 0, tzinfo=TZ)
    assert period_range(clock=clock) == {"period": "2026-W53", "start_date": "2026-12-28", "end_date": "2027-01-03"}
    with pytest.raises(ValueError, match="completed"):
        period_range("2027-W01", clock)


def test_real_schema_recounts_conditions_and_preserves_opportunity():
    value = report()
    value["六项条件明细"][0]["status"] = "未满足"
    result = validate_report(value, SCHEMA, period_range(), generated_after=now(), check_urls=False)
    assert result["quality_status"] == "data_incomplete"
    assert value["总体判断"]["六项条件汇总"]["满足"] == 0
    assert value["总体判断"]["六项条件汇总"]["未满足"] == 1
    assert value["机会评估"]["机会"] == "周期观察"


def test_rejects_conflicting_dates_source_references_and_arithmetic():
    value = report()
    value["报告周期"]["结束日期"] = "2030-01-01"
    value["原始数据台账"] = [{"metric": "价格", "value": 12.5, "unit": "元", "observation_date": "2026-01-01",
                            "published_at": "2026-01-02", "source_ids": ["invented"], "evidence_type": "事实"}]
    value["计算结果"] = [{"name": "PB", "operation": "divide", "formula": "a/b", "inputs": [20, 10], "result": 5, "unit": "倍", "source_ids": []}]
    with pytest.raises(ValidationError) as caught:
        validate_report(value, SCHEMA, period_range(), generated_after=now(), check_urls=False)
    errors = caught.value.result["errors"]
    assert any("ISO week" in error for error in errors)
    assert any("unknown source" in error for error in errors)
    assert any("cannot be reproduced" in error for error in errors)


def test_duplicate_json_keys_and_nonfinite_are_invalid(tmp_path):
    target = tmp_path / "bad.json"
    target.write_text('{"价格": 1, "价格": 2}')
    with pytest.raises(ValueError, match="duplicate"):
        load_report(target)
    target.write_text('{"value":NaN}')
    with pytest.raises(ValueError, match="non-finite"):
        load_report(target)


def test_idempotent_enqueue_and_api_auth_and_readable_envelope(tmp_path):
    settings, store = setup(tmp_path)
    runner = FakeExecutor(tmp_path)
    with TestClient(create_app(settings, store, runner, start_worker=False)) as client:
        assert client.post("/internal/api/v1/research/runs", json={}).status_code == 401
        headers = {"Authorization": "Bearer " + settings.api_token}
        first = client.post("/internal/api/v1/research/runs", headers=headers, json={}).json()["data"]
        second = client.post("/internal/api/v1/research/runs", headers=headers, json={}).json()["data"]
        assert first["run_id"] == second["run_id"] and not second["created"]
        run = execute(client.app.state.engine)
        period = client.get("/api/v1/research/periods").json()["data"]["items"][0]
        assert period["status"] == "succeeded"
        data = client.get(f"/api/v1/research/reports/{run['run_id']}/market").json()["data"]
        assert data["report"]["入场观察"]
        assert store.get(data["artifacts"]["execution"])["transcript_tail"]
        assert client.get(f"/api/v1/research/periods/{run['period']}").json()["data"]["completed"] == 1


def test_failed_market_allows_industries_but_failed_industry_blocks_company(tmp_path):
    topics = [
        {"id": "market", "category": "market", "title": "大盘", "prompt_keys": ["agent_research/prompt/v1/common.json"]},
        {"id": "hog", "category": "industry", "title": "生猪", "optional_depends_on": ["market"], "prompt_keys": ["agent_research/prompt/v1/common.json"]},
        {"id": "copper", "category": "industry", "title": "铜", "optional_depends_on": ["market"], "prompt_keys": ["agent_research/prompt/v1/common.json"]},
        {"id": "muyuan", "category": "company", "title": "牧原", "depends_on": ["hog"], "prompt_keys": ["agent_research/prompt/v1/common.json"]},
        {"id": "zijin", "category": "company", "title": "紫金", "depends_on": ["copper"], "prompt_keys": ["agent_research/prompt/v1/common.json"]}]
    settings, store = setup(tmp_path, topics)
    runner = FakeExecutor(tmp_path, failures=("market", "hog"))
    engine = Engine(settings, store, runner)
    queued, _ = engine.enqueue({})
    run = execute(engine)
    assert run["status"] == "partial"
    assert [call[0] for call in runner.calls] == ["market", "hog", "copper", "zijin"]
    assert runner.calls[1][2] == ["market"]
    statuses = {item["topic_id"]: item["status"] for item in run["items"]}
    assert statuses == {"market": "failed", "hog": "failed", "copper": "succeeded", "muyuan": "skipped", "zijin": "succeeded"}
    assert store.get(f"agent_research/research_report/{run['period']}/manifest.json")["completed"] == 2
    assert not any(item.get("object_key") for item in run["items"] if item["status"] == "failed")


def test_recovery_retains_completed_items_and_callback_outbox(tmp_path):
    settings, store = setup(tmp_path)
    settings.cronjob_base_url = "http://scheduler.invalid"
    engine = Engine(settings, store, FakeExecutor(tmp_path))
    queued, _ = engine.enqueue({}, {"run_id": 17})
    run = engine.state.claim()
    run["items"][0].update(status="running", attempts=0)
    engine.state.save(run)
    recovered = Engine(settings, store, FakeExecutor(tmp_path))
    recovered.state.recover()
    assert recovered.state.get(run["run_id"])["status"] == "queued"
    final = execute(recovered)
    calls = []
    def fail_once(cron_id, suffix, payload):
        calls.append(payload)
        raise ValueError("callback temporarily unavailable")
    recovered.callback_request = fail_once
    recovered.callback_already_recorded = lambda *args: False
    recovered.deliver_callbacks()
    assert recovered.state.callbacks()[0]["attempts"] == 1
    recovered.state.callback_result(17, next_attempt=0)
    recovered.callback_request = lambda *args: {"updated": True}
    recovered.deliver_callbacks()
    assert recovered.state.callbacks() == []


def test_real_subprocess_writes_report_and_uses_actual_cli_contract(tmp_path):
    settings, store = setup(tmp_path)
    script = tmp_path / "fake_hermes.py"
    script.write_text("import json,pathlib,sys\na=sys.argv; assert '--run-budget' not in a and '--no-restore-cwd' not in a; assert a[a.index('--format')+1]=='stream-json'; p=pathlib.Path(a[a.index('--query-file')+1]); q=json.loads(p.read_text()); s=q['额度恢复说明']['session_id']; assert not s or a[a.index('--resume')+1]==s; pathlib.Path(q['写入文件']).write_text(json.dumps({'done':True})); print(json.dumps({'type':'system','subtype':'init','session_id':'actual-test-session','model':'test-model'})); print(json.dumps({'type':'tool_use','name':'terminal','tool_call_id':'call1','input':{'command':'date'}})); print(json.dumps({'type':'tool_result','name':'terminal','tool_call_id':'call1','output':'tool evidence','is_error':False})); print(json.dumps({'type':'result','session_id':'actual-test-session','exit_code':0,'tokens':{'total':321}}))\n")
    settings.hermes_command = [sys.executable, str(script)]
    settings.item_timeout_seconds = 30
    engine = Engine(settings, store)
    run, _ = engine.enqueue({})
    output, evidence = HermesExecutor(settings).execute(run, run["items"][0], {}, 1)
    assert json.loads(output.read_text()) == {"done": True}
    assert evidence["exit_code"] == 0 and "tool evidence" in evidence["transcript_tail"]
    assert evidence["session_id"] == "actual-test-session"
    assert evidence["successful_tool_call_count"] == 1
    assert evidence["tool_calls"][0]["name"] == "terminal"
    assert evidence["tokens"]["total"] == 321
    run["items"][0]["resume_session_id"] = "actual-test-session"
    resumed_output, resumed = HermesExecutor(settings).execute(run, run["items"][0], {}, 2)
    assert resumed_output.is_file() and resumed["resumed_session_id"] == "actual-test-session"


def test_last_attempt_interruption_gets_one_bounded_recovery_retry(tmp_path):
    settings, store = setup(tmp_path)
    engine = Engine(settings, store, FakeExecutor(tmp_path))
    queued, _ = engine.enqueue({})
    run = engine.state.claim()
    run["items"][0].update(status="running", attempts=1)
    engine.state.save(run)
    engine.state.recover(max_attempts=1)
    recovered = engine.state.get(run["run_id"])
    assert recovered["items"][0]["attempts"] == 0
    assert recovered["items"][0]["recovery_retries"] == 1
    run = engine.state.claim()
    run["items"][0].update(status="running", attempts=1)
    engine.state.save(run)
    engine.state.recover(max_attempts=1)
    assert engine.state.get(run["run_id"])["items"][0]["status"] == "failed"


def test_previous_period_success_is_loaded_as_next_week_context(tmp_path):
    settings, store = setup(tmp_path)
    runner = FakeExecutor(tmp_path)
    engine = Engine(settings, store, runner)
    interval = period_range()
    previous_monday = datetime.fromisoformat(interval["start_date"]) - timedelta(days=7)
    year, week, _ = previous_monday.isocalendar()
    old, _ = engine.enqueue({"period": f"{year}-W{week:02}"})
    previous = execute(engine)
    new, _ = engine.enqueue({})
    current = execute(engine)
    assert current["items"][0]["previous_report"]["run_id"] == previous["run_id"]


def test_async_callbacks_do_not_call_longrun_heartbeat(tmp_path):
    settings, store = setup(tmp_path)
    settings.cronjob_base_url = "http://scheduler.invalid"
    engine = Engine(settings, store, FakeExecutor(tmp_path))
    engine.enqueue({}, {"run_id": 19, "exec_type": "ASYNC"})
    calls = []
    engine.callback_request = lambda cron_id, suffix, payload: calls.append(suffix) or {"updated": True}
    engine.send_progress()
    assert calls == ["progress"]


def test_longrun_stop_request_cancels_without_model_execution(tmp_path):
    settings, store = setup(tmp_path)
    settings.cronjob_base_url = "http://scheduler.invalid"
    runner = FakeExecutor(tmp_path)
    engine = Engine(settings, store, runner)
    queued, _ = engine.enqueue({}, {"run_id": 20, "exec_type": "LONGRUN"})
    engine.callback_request = lambda cron_id, suffix, payload: {"stop_requested": suffix == "heartbeat"}
    engine.send_progress()
    run = execute(engine)
    assert run["status"] == "canceled"
    assert not runner.calls


def test_force_rerun_in_same_second_shows_latest_status_and_keeps_old_report(tmp_path, monkeypatch):
    import hermes_research.engine as engine_module
    fixed = now()
    monkeypatch.setattr(engine_module, "now", lambda: fixed)
    settings, store = setup(tmp_path)
    runner = FakeExecutor(tmp_path)
    with TestClient(create_app(settings, store, runner, start_worker=False)) as client:
        engine = client.app.state.engine
        first, _ = engine.enqueue({})
        previous = execute(engine)
        runner.failures.add("market")
        second, _ = engine.enqueue({"force": True, "reason": "explicit rerun"})
        latest = execute(engine)
        assert first["created_at"] == second["created_at"]
        detail = client.get(f"/api/v1/research/periods/{latest['period']}").json()["data"]
        assert detail["status"] == "failed"
        assert detail["reports"][0]["run_id"] == latest["run_id"]
        assert client.get(f"/api/v1/research/reports/{previous['run_id']}/market").status_code == 200
        assert client.get(f"/api/v1/research/reports/{latest['run_id']}/market").status_code == 404


def test_unknown_calculation_remains_incomplete_but_null_cannot_hide_computable_result():
    value = report()
    value["计算结果"] = [
        {"name": "缺失的价格变化", "operation": "pct_change", "formula": "(a/b-1)*100", "inputs": {"current": None, "previous": 10}, "result": None, "unit": "%", "source_ids": []},
        {"name": "零基数变化", "operation": "divide", "formula": "a/b", "inputs": [10, 0], "result": None, "unit": "倍", "source_ids": []}]
    checked = validate_report(value, SCHEMA, period_range(), generated_after=now(), check_urls=False)
    assert checked["quality_status"] == "data_incomplete"
    assert [row["reason"] for row in checked["calculation_checks"]] == ["missing operands", "zero denominator"]
    value["计算结果"][0].update(operation="add", inputs=[1, 2], reason="模型选择暂不计算")
    with pytest.raises(ValidationError, match="null result hides a computable"):
        validate_report(value, SCHEMA, period_range(), generated_after=now(), check_urls=False)


def test_quota_reset_is_next_utc_day_and_metadata_excludes_account_fields(tmp_path, monkeypatch):
    reset = next_utc_reset(datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc))
    assert reset.isoformat() == "2027-01-01T00:05:00+00:00"
    settings, _ = setup(tmp_path)
    settings.quota_enabled = True
    monkeypatch.setenv("OPENROUTER_API_KEY", "isolated-test-key")
    def get(url, **kwargs):
        assert url == "https://openrouter.ai/api/v1/key" and kwargs["trust_env"] is True
        assert kwargs["headers"]["Authorization"] == "Bearer isolated-test-key"
        return httpx.Response(200, json={"data": {"label": "must-not-be-stored", "limit_remaining": 999,
                                                     "free_model_daily_requests": {"used": 50, "limit": 50, "remaining": 0}}}, request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx, "get", get)
    value = QuotaClient(settings).check()
    assert value["available"] is False
    assert value["free_model_daily_requests"] == {"used": 50, "limit": 50, "remaining": 0}
    assert "must-not-be-stored" not in json.dumps(value) and "999" not in json.dumps(value)
    assert daily_quota_error("429 rate limit exceeded: free-models-per-day")
    assert not daily_quota_error("429 provider requests per minute limit exceeded")
    assert not daily_quota_error(json.dumps({"free_model_daily_requests": {"used": 7, "limit": 50, "remaining": 43}}))


def test_empty_daily_quota_persists_wait_without_consuming_attempt_or_blocking_queue(tmp_path):
    settings, store = setup(tmp_path)
    runner = FakeExecutor(tmp_path)
    engine = Engine(settings, store, runner)
    engine.quota.check = lambda: {"available": False, "free_model_daily_requests": {"used": 50, "limit": 50, "remaining": 0}}
    queued, _ = engine.enqueue({})
    waiting = execute(engine)
    assert waiting["status"] == "waiting_quota" and waiting["items"][0]["attempts"] == 0
    assert waiting["items"][0]["resume_after"] == waiting["resume_after"]
    assert not runner.calls and engine.state.claim() is None
    other, _ = engine.enqueue({"force": True, "reason": "isolated second queue item"})
    assert engine.state.claim()["run_id"] == other["run_id"]
    # A restarted process retains the quota deadline and only claims after it.
    recovered = Engine(settings, store, runner)
    recovered.state.recover(settings.max_attempts)
    assert recovered.state.get(waiting["run_id"])["status"] == "waiting_quota"
    recovered.quota.check = lambda: {"available": True, "free_model_daily_requests": {"used": 0, "limit": 50, "remaining": 50}}
    due = recovered.state.claim(waiting["not_before"] + 1)
    assert due["run_id"] == waiting["run_id"]
    recovered.execute_run(due)
    assert recovered.state.get(due["run_id"])["status"] == "succeeded"


def test_daily_429_resumes_native_session_and_preserves_partial_attempt_history(tmp_path):
    settings, store = setup(tmp_path)
    class PausingExecutor(FakeExecutor):
        def execute(self, run, item, upstream, attempt):
            if attempt == 1:
                self.calls.append((item["topic_id"], set(upstream), None))
                output = self.root / "quota-partial.json"
                output.write_text('{"partial":true}')
                return output, {"exit_code": 1, "daily_quota_exhausted": True, "session_id": "local-preserved-session",
                                "successful_tool_call_count": 2, "tool_calls": [{"name": "web_search", "completed": True, "is_error": False}]}
            assert item["resume_session_id"] == "local-preserved-session"
            return super().execute(run, item, upstream, attempt)
    runner = PausingExecutor(tmp_path)
    engine = Engine(settings, store, runner)
    engine.quota.check = lambda: {"available": True, "free_model_daily_requests": {"used": 49, "limit": 50, "remaining": 1}}
    queued, _ = engine.enqueue({})
    waiting = execute(engine)
    assert waiting["status"] == "waiting_quota" and waiting["items"][0]["attempts"] == 0
    assert waiting["items"][0]["execution_count"] == 1
    assert waiting["items"][0]["resume_session_id"] == "local-preserved-session"
    due = engine.state.claim(waiting["not_before"] + 1)
    engine.execute_run(due)
    completed = engine.state.get(due["run_id"])
    item = completed["items"][0]
    assert completed["status"] == "succeeded" and item["execution_count"] == 2 and item["attempts"] == 1
    envelope = store.get(item["object_key"])
    evidence = store.get(envelope["artifacts"]["execution"])
    assert evidence["cumulative_successful_tool_call_count"] == 2
    assert len(evidence["prior_execution_keys"]) == 1
    assert store.get(evidence["prior_execution_keys"][0])["session_id"] == "local-preserved-session"


def test_native_session_lookup_is_read_only_and_matches_exact_caller_cwd(tmp_path, monkeypatch):
    home = tmp_path / "native"
    home.mkdir()
    database = sqlite3.connect(home / "state.db")
    database.execute("CREATE TABLE sessions(id TEXT,cwd TEXT,started_at REAL,input_tokens INTEGER,output_tokens INTEGER)")
    started = now()
    timestamp = datetime.fromisoformat(started).timestamp()
    database.executemany("INSERT INTO sessions VALUES(?,?,?,?,?)", [
        ("correct-session", str(tmp_path.resolve()), timestamp, 11, 12),
        ("unrelated-session", "/other/research", timestamp+1, 21, 22)])
    database.commit()
    database.close()
    monkeypatch.setenv("HERMES_HOME", str(home))
    found = native_session(tmp_path, started)
    assert found == {"session_id": "correct-session", "input_tokens": 11, "output_tokens": 12}


def test_callback_lost_ack_reconciles_only_matching_recorded_terminal_result(tmp_path, monkeypatch):
    settings, store = setup(tmp_path)
    settings.cronjob_base_url = "http://scheduler.invalid"
    engine = Engine(settings, store, FakeExecutor(tmp_path))
    queued, _ = engine.enqueue({}, {"run_id": 87, "exec_type": "ASYNC"})
    completed = execute(engine)
    def lost_ack(*args):
        raise httpx.ReadTimeout("server committed callback but response was lost")
    engine.callback_request = lost_ack
    observed = {"research_run_id": completed["run_id"], "period": completed["period"], "status": "succeeded"}
    def get(url, **kwargs):
        assert kwargs["trust_env"] is False
        return httpx.Response(200, json={"id": 87, "status": "SUCCESS", "end_time": now(), "response_body": json.dumps(observed)}, request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx, "get", get)
    engine.deliver_callbacks()
    assert engine.state.callbacks() == []
    payload = {"result": "success", "body": json.dumps(observed)}
    observed["research_run_id"] = "a-different-research-run"
    assert engine.callback_already_recorded(87, payload) is False


def test_daily_quota_classifier_ignores_old_errors_quoted_in_tool_or_model_content():
    old_error = "429 rate limit exceeded: free-models-per-day"
    records = [
        {"type": "system", "metadata": {"free_model_daily_requests": {"remaining": 43}}},
        {"type": "tool_use", "name": "terminal", "input": {"command": "read old " + old_error}},
        {"type": "tool_result", "name": "terminal", "output": old_error},
        {"type": "text", "text": "Previous execution had " + old_error},
        {"type": "result", "exit_code": 0, "text": old_error}]
    assert not daily_quota_from_protocol('\n'.join(json.dumps(record) for record in records))
    assert daily_quota_from_protocol(json.dumps({"type": "result", "exit_code": 1, "error": old_error}))
    assert daily_quota_from_protocol('Error: ' + old_error)
    assert not daily_quota_from_protocol(json.dumps({"type": "result", "exit_code": 1, "error": "429 requests per minute exceeded"}))


def test_gateway_interrupt_uses_native_generation_and_waits_for_settled_snapshot():
    class Client:
        def __init__(self):
            self.calls, self.snapshots = [], 0
        async def rpc(self, method, **params):
            self.calls.append((method, params))
            if method == "session.interrupt":
                assert params["execution_generation"] == 7
                return {"status": "interrupted"}
            self.snapshots += 1
            return {"running": self.snapshots < 3, "pending": [{"status": "started"}] if self.snapshots < 3 else [],
                    "prompts": [], "execution_generation": 7}
    client = Client()
    verdict = asyncio.run(stop_and_wait(client, "real-shaped-session", timeout=1, poll_seconds=.001))
    assert verdict["settled"] and verdict["interrupted"]
    assert [call[0] for call in client.calls] == ["session.resume", "session.interrupt", "session.resume", "session.resume"]
    assert client.calls[0][1]["omit_messages"] is True


def test_gateway_unknown_admission_is_not_mistaken_for_confirmed_stop():
    class Client:
        async def rpc(self, method, **params):
            return {"running": False, "pending": [{"status": "unknown"}], "execution_generation": 2}
    verdict = asyncio.run(stop_and_wait(Client(), "unknown-session", timeout=.1, poll_seconds=.001))
    assert verdict["settled"] is False and verdict["reason"] == "unknown_admission_requires_attention"


def test_unconfirmed_gateway_stop_is_persistent_and_blocks_later_model_execution(tmp_path):
    settings, store = setup(tmp_path)
    class UnconfirmedExecutor(FakeExecutor):
        def execute(self, run, item, upstream, attempt):
            self.calls.append(item["topic_id"])
            raise ControlPendingError({"settled": False, "session_id": "stuck-session", "reason": "native interrupt unconfirmed"})
    runner = UnconfirmedExecutor(tmp_path)
    engine = Engine(settings, store, runner)
    first, _ = engine.enqueue({})
    blocked = execute(engine)
    assert blocked["status"] == "control_pending" and engine.state.has_control_pending()
    assert blocked["items"][0]["error"] == "等待确认上一项 Hermes 执行已停止，后续研究暂未启动"
    second, _ = engine.enqueue({"force": True, "reason": "isolated later queued task"})
    engine.start()
    try:
        time.sleep(.05)
        assert engine.state.get(second["run_id"])["status"] == "queued"
        assert len(runner.calls) == 1
    finally:
        engine.close()


def test_validation_retry_receives_exact_failure_and_resumes_existing_session(tmp_path):
    settings, store = setup(tmp_path)
    settings.max_attempts = 2
    class RepairExecutor(FakeExecutor):
        def execute(self, run, item, upstream, attempt):
            if attempt == 1:
                output, evidence = super().execute(run, item, upstream, attempt)
                value = json.loads(output.read_bytes())
                value.pop("机会评估")
                output.write_bytes(encode(value))
                return output, {**evidence, "session_id": "same-research-session", "successful_tool_call_count": 1}
            assert item["resume_session_id"] == "same-research-session"
            assert item["last_failure"]["validation"]["passed"] is False
            assert "机会评估" in item["last_failure"]["error"]
            assert Path(item["partial_report_path"]).is_file()
            return super().execute(run, item, upstream, attempt)
    engine = Engine(settings, store, RepairExecutor(tmp_path))
    queued, _ = engine.enqueue({})
    completed = execute(engine)
    assert completed["status"] == "succeeded" and completed["items"][0]["attempts"] == 2
    final = store.get(completed["items"][0]["object_key"])
    assert len(store.get(final["artifacts"]["execution"])["prior_execution_keys"]) == 1


@pytest.mark.parametrize("settles", [True, False])
def test_subprocess_timeout_controls_gateway_before_killing_cli(tmp_path, settles):
    settings, store = setup(tmp_path)
    script = tmp_path / "detached_viewer.py"
    script.write_text("import json,time\nprint(json.dumps({'type':'system','subtype':'init','session_id':'active-owned-session'}),flush=True)\ntime.sleep(30)\n")
    settings.hermes_command = [sys.executable, str(script)]
    settings.item_timeout_seconds = .1
    engine = Engine(settings, store)
    run, _ = engine.enqueue({})
    executor = HermesExecutor(settings)
    calls = []
    def stop_gateway(session_id):
        assert session_id == "active-owned-session"
        assert executor.process.poll() is None  # Authority control precedes viewer kill.
        calls.append(session_id)
        return {"settled": settles, "session_id": session_id, "reason": "isolated RPC verdict"}
    executor.stop_gateway = stop_gateway
    if settles:
        output, evidence = executor.execute(run, run["items"][0], {}, 1)
        assert evidence["timed_out"] and evidence["gateway_control"]["settled"] is True
    else:
        with pytest.raises(ControlPendingError):
            executor.execute(run, run["items"][0], {}, 1)
        assert executor.control_pending["run_id"] == run["run_id"]
    assert calls == ["active-owned-session"]


def test_period_date_aliases_accept_same_facts_but_reject_conflicts_and_wrong_iso_week():
    interval = period_range()
    value = report(interval)
    value["报告周期"] = {"start_date": interval["start_date"], "end_date": interval["end_date"], "period": interval["period"]}
    checked = validate_report(value, SCHEMA, interval, generated_after=now(), check_urls=False)
    assert checked["passed"]
    value["报告周期"]["开始日期"] = interval["start_date"]
    assert validate_report(value, SCHEMA, interval, generated_after=now(), check_urls=False)["passed"]
    value["报告周期"]["开始日期"] = "2000-01-01"
    with pytest.raises(ValidationError, match="unambiguously"):
        validate_report(value, SCHEMA, interval, generated_after=now(), check_urls=False)
    value["报告周期"]["开始日期"] = interval["start_date"]
    value["报告周期"]["period"] = "2000-W01"
    with pytest.raises(ValidationError, match="ISO year and week"):
        validate_report(value, SCHEMA, interval, generated_after=now(), check_urls=False)
