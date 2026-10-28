"""Offline repair uses isolated objects only, never production or a model."""
import copy
import json
from pathlib import Path

import pytest

from hermes_research import __version__
from hermes_research.engine import Engine
from hermes_research.executor import HermesExecutor
from hermes_research.periods import now
from hermes_research.revalidation import revalidate, apply_source_review
from hermes_research.storage import encode
from test_research import setup, report, execute, FakeExecutor


def failed_artifact(tmp_path):
    topics = [
        {"id": "market", "category": "market", "title": "市场研究", "prompt_keys": ["agent_research/prompt/v1/common.json"]},
        {"id": "hog", "category": "industry", "title": "生猪研究", "prompt_keys": ["agent_research/prompt/v1/common.json"]}]
    settings, store = setup(tmp_path, topics)
    engine = Engine(settings, store)
    queued, _ = engine.enqueue({})
    run = engine.state.claim()
    item = run["items"][0]
    item.update(status="failed", attempts=2, execution_count=2, error="legacy validator only accepted Chinese date keys")
    run["items"][1].update(status="running", attempts=1, execution_count=1, started_at=now(), partial_progress="keep unchanged")
    engine.state.save(run)
    folder = Path(settings.workspace) / run["run_id"] / item["topic_id"] / "attempt-2"
    folder.mkdir(parents=True)
    value = report(run)
    value["报告周期"] = {"start_date": run["start_date"], "end_date": run["end_date"], "period": run["period"]}
    evidence = {"exit_code": 0, "timed_out": False, "session_id": "isolated-native-session", "started_at": now(), "finished_at": now(),
                "prompt_sha256": item["prompt_sha256"], "schema_sha256": run["schema_sha256"], "model_requested": run["model"],
                "successful_tool_call_count": 3, "cumulative_successful_tool_call_count": 3}
    report_file, execution_file = folder / "report.json", folder / "execution.json"
    report_file.write_bytes(encode(value))
    execution_file.write_bytes(encode(evidence))
    prefix = f"agent_research/research_report/{run['period']}/market/market/{run['run_id']}/attempts/2"
    store.put_bytes(prefix + "/raw_report.json", report_file.read_bytes())
    store.put(prefix + "/execution.json", evidence)
    store.put(prefix + "/prompt.json", {"frozen_input": True})
    store.put(prefix + "/validation.json", {"passed": False, "errors": ["legacy date alias rejection"]})
    return settings, store, engine, run, report_file, execution_file, prefix


def test_offline_revalidation_uses_frozen_schema_and_shared_publish_preserving_other_items(tmp_path, monkeypatch):
    settings, store, engine, run, report_file, execution_file, prefix = failed_artifact(tmp_path)
    before_other = copy.deepcopy(run["items"][1])
    original_bytes = report_file.read_bytes()
    store.put("agent_research/prompt/v1/schema.json", {"required": ["future-unseeded-schema-must-not-apply"]})
    def no_model(*args, **kwargs):
        raise AssertionError("offline revalidation must never invoke Hermes")
    monkeypatch.setattr(HermesExecutor, "execute", no_model)
    result = revalidate(settings, store, run_id=run["run_id"], topic_id="market", report_path=report_file,
                        execution_path=execution_file, reason="accept unchanged unambiguous English dates")
    after = engine.state.get(run["run_id"])
    assert result["status"] == "succeeded" and result["model_calls_performed"] == 0
    assert after["items"][1] == before_other
    envelope = store.get(result["object_key"])
    assert envelope["report"]["报告周期"]["start_date"] == run["start_date"]
    assert store.get(prefix + "/validation.json")["passed"] is False
    assert store.get_bytes(prefix + "/raw_report.json") == original_bytes == report_file.read_bytes()
    receipt = store.get(result["repair_key"])
    assert receipt["previous_status"] == "failed" and receipt["service_version"] == __version__
    assert receipt["frozen_schema_sha256"] == run["schema_sha256"]
    assert envelope["artifacts"]["execution"] == prefix + "/execution.json"
    assert envelope["artifacts"]["validation"] != prefix + "/validation.json"


def test_offline_revalidation_requires_worker_lock_and_unchanged_raw_artifact(tmp_path):
    import fcntl
    settings, store, engine, run, report_file, execution_file, prefix = failed_artifact(tmp_path)
    args = dict(run_id=run["run_id"], topic_id="market", report_path=report_file, execution_path=execution_file, reason="explicit repair")
    with open(settings.db_path + ".worker.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match="worker is active"):
            revalidate(settings, store, **args)
    report_file.write_bytes(report_file.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="originally archived raw"):
        revalidate(settings, store, **args)
    assert engine.state.get(run["run_id"])["items"][0]["status"] == "failed"


@pytest.mark.parametrize("change", [{"exit_code": 1}, {"timed_out": True}, {"schema_sha256": "wrong-run"}])
def test_offline_revalidation_rejects_failed_execution_or_wrong_frozen_identity(tmp_path, change):
    settings, store, engine, run, report_file, execution_file, prefix = failed_artifact(tmp_path)
    evidence = json.loads(execution_file.read_bytes())
    evidence.update(change)
    execution_file.write_bytes(encode(evidence))
    with pytest.raises(ValueError):
        revalidate(settings, store, run_id=run["run_id"], topic_id="market", report_path=report_file,
                   execution_path=execution_file, reason="explicit repair")
    assert engine.state.get(run["run_id"])["items"][0]["status"] == "failed"


def test_restart_preserves_interrupted_native_session_and_partial_report(tmp_path):
    settings, store = setup(tmp_path)
    engine = Engine(settings, store)
    queued, _ = engine.enqueue({})
    run = engine.state.claim()
    item = run["items"][0]
    item.update(status="running", attempts=1, execution_count=1, started_at=now())
    engine.state.save(run)
    folder = Path(settings.workspace) / run["run_id"] / item["topic_id"] / "attempt-1"
    folder.mkdir(parents=True)
    (folder / "report.json").write_text('{"partial":true}')
    (folder / "execution.json").write_bytes(encode({"exit_code": -15, "timed_out": False, "session_id": "native-progress-retained",
                                                    "successful_tool_call_count": 7, "tool_calls": [{"name": "web_extract", "completed": True}]}))
    engine.state.recover(settings.max_attempts, workspace=settings.workspace)
    recovered = engine.state.get(run["run_id"])["items"][0]
    assert recovered["status"] == "queued" and recovered["resume_session_id"] == "native-progress-retained"
    assert Path(recovered["partial_report_path"]).is_file() and Path(recovered["resume_context_path"]).is_file()
    class ResumingExecutor(FakeExecutor):
        def execute(self, run, item, upstream, attempt):
            assert item["resume_session_id"] == "native-progress-retained"
            return super().execute(run, item, upstream, attempt)
    engine.executor = ResumingExecutor(tmp_path)
    completed = execute(engine)
    envelope = store.get(completed["items"][0]["object_key"])
    evidence = store.get(envelope["artifacts"]["execution"])
    assert evidence["cumulative_successful_tool_call_count"] == 7
    assert len(evidence["prior_execution_keys"]) == 1
    assert store.get(evidence["prior_execution_keys"][0])["session_id"] == "native-progress-retained"


def test_restart_reuses_completed_local_execution_without_another_model_call(tmp_path):
    settings, store = setup(tmp_path)
    settings.hermes_command = ["a-command-that-must-never-be-started"]
    engine = Engine(settings, store)
    queued, _ = engine.enqueue({})
    run = engine.state.claim()
    item = run["items"][0]
    item.update(status="running", attempts=1, execution_count=1, started_at=now())
    engine.state.save(run)
    folder = Path(settings.workspace) / run["run_id"] / item["topic_id"] / "attempt-1"
    folder.mkdir(parents=True)
    (folder / "report.json").write_bytes(encode(report(run)))
    (folder / "execution.json").write_bytes(encode({"exit_code": 0, "timed_out": False, "session_id": "already-completed",
                                                    "started_at": item["started_at"], "finished_at": now()}))
    engine.state.recover(settings.max_attempts, workspace=settings.workspace)
    completed = execute(engine)
    assert completed["status"] == "succeeded" and completed["items"][0]["execution_count"] == 1


def test_source_review_downgrades_only_metadata_and_preserves_raw_numeric_values(tmp_path):
    settings, store, engine, run, report_file, execution_file, prefix = failed_artifact(tmp_path)
    raw = json.loads(report_file.read_bytes())
    raw["来源清单"] = [{"source_id": "S8", "title": "isolated source", "publisher": "test", "url": "https://example.com/source",
                        "published_at": "2026-01-01", "observation_date": "2026-01-01", "verification_status": "已访问原文", "supports": ["isolated metric"]}]
    raw["原始数据台账"] = [{"metric": "unchanged value", "value": 123.45, "unit": "元", "observation_date": "2026-01-01",
                           "published_at": "2026-01-01", "source_ids": ["S8"], "evidence_type": "事实"}]
    report_file.write_bytes(encode(raw))
    store.put_bytes(prefix + "/raw_report.json", report_file.read_bytes())
    original = report_file.read_bytes()
    review_path = tmp_path / "source-review.json"
    review_path.write_bytes(encode({"source_reviews": [{"source_id": "S8", "verification_status": "仅搜索摘要", "reason": "no matching native extract",
                                                        "evidence_ref": "isolated-native-audit.json"}],
                                   "manual_review": ["1.8万亿元为研究者候选阈值，尚无预先定义/回测证据"]}))
    result = revalidate(settings, store, run_id=run["run_id"], topic_id="market", report_path=report_file,
                        execution_path=execution_file, reason="honest source provenance review", source_review_path=review_path)
    published = store.get(result["object_key"])
    source = published["report"]["来源清单"][0]
    assert source["verification_status"] == "仅搜索摘要" and source["model_claimed_verification_status"] == "已访问原文"
    assert published["report"]["原始数据台账"][0]["value"] == 123.45
    assert store.get_bytes(prefix + "/raw_report.json") == original == report_file.read_bytes()
    assert published["validation"]["quality_status"] == "data_incomplete"
    assert published["validation"]["manual_review"]
    assert store.get(published["artifacts"]["source_review"])["source_reviews"][0]["source_id"] == "S8"


@pytest.mark.parametrize("review", [
    {"source_reviews": [{"source_id": "unknown", "verification_status": "未核验", "reason": "test"}]},
    {"source_reviews": [{"source_id": "S8", "verification_status": "已访问原文", "reason": "upgrade must fail"}]},
    {"source_reviews": [{"source_id": "S8", "verification_status": "未核验", "reason": "test", "value": 999}]},
    {"numeric_changes": {"value": 999}}])
def test_source_review_rejects_unknown_ids_upgrades_and_any_other_field_edits(review):
    value = report()
    value["来源清单"] = [{"source_id": "S8", "verification_status": "仅搜索摘要"}]
    with pytest.raises(ValueError):
        apply_source_review(value, review)
