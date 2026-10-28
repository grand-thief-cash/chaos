"""Isolated revision queue/provenance tests. No Docker, network or model calls."""
import copy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3

import pytest

from hermes_research.config import Settings
from hermes_research.storage import FileStore, encode

spec = importlib.util.spec_from_file_location("prepare_revision", Path(__file__).parents[1] / "prepare_hermes_research_revision.py")
revision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(revision)


@pytest.fixture
def research(tmp_path, monkeypatch):
    settings = Settings(db_path=str(tmp_path / "research.sqlite3"), workspace=str(tmp_path / "workspace"))
    native = tmp_path / "native"
    native.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(native))
    with sqlite3.connect(native / "state.db") as db:
        db.execute("CREATE TABLE sessions(id TEXT PRIMARY KEY)")
    Path(settings.db_path + ".worker.lock").touch()
    store = FileStore(tmp_path / "minio")
    source_id = "a" * 32
    schema = {"type": "object", "isolated_schema": True}
    source = {"run_id": source_id, "period": "2026-W43", "start_date": "2026-10-19", "end_date": "2026-10-25",
              "status": "succeeded", "model": revision.MODEL, "created_at": "2026-10-28T00:00:00+08:00", "updated_at": "2026-10-28T08:30:00+08:00",
              "manifest_key": "agent_research/prompt/v1/manifest.json", "manifest_sha256": "frozen-manifest",
              "schema": schema, "schema_sha256": revision.checksum(schema), "items": []}
    for topic in revision.TOPICS:
        category = "company" if topic.startswith("company") else "industry" if topic.startswith("industry") else "market"
        prompt = [{"object_key": "agent_research/prompt/frozen.json", "document": {"topic": topic}}]
        item = {"topic_id": topic, "category": category, "title": topic, "status": "succeeded", "attempts": 2, "execution_count": 2,
                "prompt_documents": prompt, "prompt_sha256": revision.checksum(prompt), "depends_on": ["industry-copper"] if topic == "company-zijin" else [],
                "optional_depends_on": ["market-a-share"] if topic != "market-a-share" else [],
                "quota_pauses": 1, "resume_after": "obsolete", "last_failure": {"error": "obsolete"}, "error": None,
                "quality_status": "data_incomplete", "validation": {"passed": True}}
        folder = Path(settings.workspace) / source_id / topic / "attempt-2"
        folder.mkdir(parents=True)
        prefix = f"agent_research/research_report/2026-W43/{category}/{topic}/{source_id}"
        evidence = {"session_id": "local-" + topic, "started_at": "2026-10-28T08:00:00+08:00", "finished_at": "2026-10-28T08:02:00+08:00",
                    "exit_code": 0, "timed_out": False, "model_requested": revision.MODEL, "model_reported": revision.MODEL,
                    "prompt_sha256": item["prompt_sha256"], "schema_sha256": source["schema_sha256"], "successful_tool_call_count": 3}
        report = {"isolated_report": topic, "unchanged_finance_value": 123.45}
        (folder / "report.json").write_bytes(encode(report))
        (folder / "execution.json").write_bytes(encode(evidence))
        execution_key = prefix + "/attempts/2/execution.json"
        store.put_bytes(prefix + "/attempts/2/raw_report.json", encode(report))
        store.put(execution_key, {**evidence, "prior_execution_keys": [], "cumulative_successful_tool_call_count": 3})
        item["object_key"] = prefix + "/report.json"
        store.put(item["object_key"], {"run_id": source_id, "period": source["period"], "topic_id": topic,
            "model_requested": revision.MODEL, "prompt_sha256": item["prompt_sha256"], "schema_sha256": source["schema_sha256"],
            "report": report, "validation": {"passed": True}, "artifacts": {"execution": execution_key}})
        with sqlite3.connect(native / "state.db") as db:
            db.execute("INSERT INTO sessions VALUES(?)", (evidence["session_id"],))
        source["items"].append(item)
    with sqlite3.connect(settings.db_path) as db:
        db.execute("CREATE TABLE runs(id TEXT PRIMARY KEY,idempotency TEXT UNIQUE,period TEXT,status TEXT,created_at TEXT,updated_at TEXT,payload TEXT,not_before REAL)")
        db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)", (source_id, "source-idempotency", source["period"], source["status"], source["created_at"], source["updated_at"], json.dumps(source, ensure_ascii=False), 0))
    request = {"source_run_id": source_id, "reason": "independent evidence review", "topic_reviews": {topic: {"findings": ["Correct this isolated unit error from original evidence; preserve missing data boundaries."]} for topic in revision.REVISE}}
    return settings, store, source, request, native


def all_bytes(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def payloads(settings):
    with sqlite3.connect(settings.db_path) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT payload FROM runs ORDER BY rowid")]


def test_revision_preserves_source_bytes_and_resumes_only_selected_native_sessions(research):
    settings, store, source, request, native = research
    before = all_bytes(store.root)
    result = revision.prepare_revision(settings, store, source_run_id=source["run_id"], review_document=request)
    original, queued = payloads(settings)
    assert original == source
    assert result["created"] and result["model_calls_performed"] == 0
    assert queued["run_id"] != source["run_id"] and queued["status"] == "queued"
    assert queued["schema"] == source["schema"] and queued["schema_sha256"] == source["schema_sha256"]
    assert [item["status"] for item in queued["items"]] == ["succeeded", "succeeded", "queued", "queued", "queued"]
    for old, item in zip(source["items"], queued["items"]):
        assert item["prompt_documents"] == old["prompt_documents"]
        assert item["prompt_sha256"] == old["prompt_sha256"]
        if item["topic_id"] in revision.REVISE:
            assert item["attempts"] == item["execution_count"] == 0
            assert item["resume_session_id"] == "local-" + item["topic_id"]
            assert item["repair_execution_keys"] == [store.get(old["object_key"])["artifacts"]["execution"]]
            assert item["last_failure"]["kind"] == "independent_content_review"
            assert item["last_failure"]["review_request"]["topic_review"] == request["topic_reviews"][item["topic_id"]]
            assert item["last_failure"]["validation"] is None
            assert not {"quota_pauses", "resume_after", "error", "object_key", "validation"} & item.keys()
            assert Path(item["partial_report_path"]).is_file() and Path(item["resume_context_path"]).is_file()
        else:
            assert item["object_key"] == old["object_key"] and item["status"] == "succeeded"
    assert all((store.root / key).read_bytes() == raw for key, raw in before.items())
    receipt = store.get(result["receipt_key"])
    assert not receipt["source_run_modified"] and not receipt["scheduler_modified"]
    assert store.get(receipt["source_snapshot_key"]) == source
    assert store.get(receipt["review_request_key"]) == request
    assert sha256(store.get_bytes(receipt["review_request_key"])).hexdigest() == result["review_request_sha256"]
    repeated = revision.prepare_revision(settings, store, source_run_id=source["run_id"], review_document=copy.deepcopy(request))
    assert not repeated["created"] and repeated["run_id"] == queued["run_id"]
    assert len(payloads(settings)) == 2


def test_dry_run_validates_without_object_or_queue_writes(research):
    settings, store, source, request, native = research
    before, db_bytes = all_bytes(store.root), Path(settings.db_path).read_bytes()
    result = revision.prepare_revision(settings, store, source_run_id=source["run_id"], review_document=request, dry_run=True)
    assert result["dry_run"] and not result["created"]
    assert all_bytes(store.root) == before and Path(settings.db_path).read_bytes() == db_bytes


@pytest.mark.parametrize("failure", ["active_worker", "other_nonterminal", "missing_session", "different_model", "bad_schema", "bad_prompt", "local_raw_changed", "local_execution_changed", "unknown_review", "source_incomplete"])
def test_refusal_gates_do_not_write_source_or_new_objects(research, failure):
    settings, store, source, request, native = research
    lock = None
    if failure == "active_worker":
        import fcntl
        lock = open(settings.db_path + ".worker.lock", "r+")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if failure == "other_nonterminal":
        with sqlite3.connect(settings.db_path) as db:
            db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)", ("b"*32,"other","2026-W44","waiting_quota","now","now",'{}',0))
    if failure == "missing_session":
        with sqlite3.connect(native / "state.db") as db:
            db.execute("DELETE FROM sessions WHERE id=?", ("local-company-muyuan",))
    if failure == "different_model":settings.model = "another-model"
    if failure in ("bad_schema", "bad_prompt", "source_incomplete"):
        if failure == "bad_schema":source["schema"]["tampered"] = True
        if failure == "bad_prompt":source["items"][2]["prompt_documents"].append({"tampered": True})
        if failure == "source_incomplete":source["items"][2]["status"] = "failed"
        with sqlite3.connect(settings.db_path) as db:
            db.execute("UPDATE runs SET payload=? WHERE id=?", (json.dumps(source),source["run_id"]))
    folder = Path(settings.workspace) / source["run_id"] / "company-muyuan" / "attempt-2"
    if failure == "local_raw_changed":(folder / "report.json").write_bytes(b'{"tampered":true}')
    if failure == "local_execution_changed":
        value = json.loads((folder / "execution.json").read_bytes());value["session_id"] = "local-changed"
        (folder / "execution.json").write_bytes(encode(value))
    if failure == "unknown_review":request["topic_reviews"]["unrequested-topic"] = "must fail"
    before, db_bytes = all_bytes(store.root), Path(settings.db_path).read_bytes()
    try:
        with pytest.raises(ValueError):
            revision.prepare_revision(settings, store, source_run_id=source["run_id"], review_document=request)
    finally:
        if lock:lock.close()
    assert all_bytes(store.root) == before and Path(settings.db_path).read_bytes() == db_bytes


def test_failed_receipt_readback_never_creates_runnable_revision(research, monkeypatch):
    settings, store, source, request, native = research
    get_bytes = store.get_bytes
    def tamper_receipt(key):
        return b'{}' if key.endswith('/receipt.json') else get_bytes(key)
    monkeypatch.setattr(store, "get_bytes", tamper_receipt)
    with pytest.raises(ValueError, match="readback checksum"):
        revision.prepare_revision(settings, store, source_run_id=source["run_id"], review_document=request)
    assert payloads(settings) == [source]


def complete_revision(settings, store, run_id):
    """Produce isolated native outputs, preserving the parent's immutable objects."""
    run = next(row for row in payloads(settings) if row['run_id'] == run_id)
    for item in run['items']:
        if item['status'] != 'queued':
            continue
        topic = item['topic_id']
        folder = Path(settings.workspace) / run_id / topic / 'attempt-1'
        folder.mkdir(parents=True)
        prefix = f"agent_research/research_report/{run['period']}/{item['category']}/{topic}/{run_id}"
        execution_key = prefix + '/attempts/1/execution.json'
        report = {'isolated_revision': run_id, 'topic': topic, 'unchanged_finance_value': 123.45}
        execution = {'session_id': item['resume_session_id'], 'resumed_session_id': item['resume_session_id'],
                     'model_requested': revision.MODEL, 'model_reported': revision.MODEL,
                     'started_at': '2026-10-28T20:00:00+08:00', 'finished_at': '2026-10-28T20:01:00+08:00',
                     'exit_code': 0, 'timed_out': False, 'prompt_sha256': item['prompt_sha256'],
                     'schema_sha256': run['schema_sha256'], 'successful_tool_call_count': 2}
        (folder / 'report.json').write_bytes(encode(report))
        (folder / 'execution.json').write_bytes(encode(execution))
        store.put_bytes(prefix + '/attempts/1/raw_report.json', encode(report))
        store.put(execution_key, {**execution, 'prior_execution_keys': item['repair_execution_keys']})
        item.update(status='succeeded', attempts=1, execution_count=1, object_key=prefix + '/report.json')
        store.put(item['object_key'], {'run_id': run_id, 'period': run['period'], 'topic_id': topic,
            'model_requested': revision.MODEL, 'prompt_sha256': item['prompt_sha256'], 'schema_sha256': run['schema_sha256'],
            'report': report, 'validation': {'passed': True}, 'artifacts': {'execution': execution_key}})
    run.update(status='succeeded', updated_at='2026-10-28T20:05:00+08:00')
    with sqlite3.connect(settings.db_path) as db:
        db.execute('UPDATE runs SET status=?,payload=? WHERE id=?', ('succeeded', json.dumps(run, ensure_ascii=False), run_id))
    return run


def test_subset_muyuan_does_not_reset_unrelated_successful_reports(research):
    settings, store, source, request, native = research
    request['topic_reviews'] = {'company-muyuan': {'exact_fields': ['isolated field']}}
    result = revision.prepare_revision(settings, store, source_run_id=source['run_id'], review_document=request)
    queued = payloads(settings)[-1]
    assert [i['status'] for i in queued['items']] == ['succeeded', 'succeeded', 'queued', 'succeeded', 'succeeded']
    assert queued['revision']['revised_topics'] == ['company-muyuan']
    assert queued['revision']['reused_topics'] == ['market-a-share', 'industry-hog', 'industry-copper', 'company-zijin']


@pytest.mark.parametrize('selection', [{}, {'industry-copper': 'parent changed'}, {'company-muyuan': 'fix', 'industry-copper': 'parent changed'}])
def test_empty_or_parent_without_dependent_request_rejected_without_writes(research, selection):
    settings, store, source, request, native = research
    request['topic_reviews'] = selection
    before, db_bytes = all_bytes(store.root), Path(settings.db_path).read_bytes()
    with pytest.raises(ValueError):
        revision.prepare_revision(settings, store, source_run_id=source['run_id'], review_document=request)
    assert all_bytes(store.root) == before and Path(settings.db_path).read_bytes() == db_bytes


def test_copper_and_zijin_subset_preserves_muyuan(research):
    settings, store, source, request, native = research
    request['topic_reviews'] = {'industry-copper': 'fix parent', 'company-zijin': 'consume corrected parent'}
    revision.prepare_revision(settings, store, source_run_id=source['run_id'], review_document=request)
    queued = payloads(settings)[-1]
    assert [i['status'] for i in queued['items']] == ['succeeded', 'succeeded', 'succeeded', 'queued', 'queued']


def test_revisions_of_revisions_preserve_real_origins_and_native_execution_paths(research):
    settings, store, source, request, native = research
    first = revision.prepare_revision(settings, store, source_run_id=source['run_id'], review_document=request)
    completed_first = complete_revision(settings, store, first['run_id'])
    second_request = {'source_run_id': first['run_id'], 'reason': 'precise Muyuan field review', 'topic_reviews': {'company-muyuan': {'field_patches': ['isolated test']}}}
    before = all_bytes(store.root)
    second = revision.prepare_revision(settings, store, source_run_id=first['run_id'], review_document=second_request)
    second_run = payloads(settings)[-1]
    assert [i['status'] for i in second_run['items']] == ['succeeded', 'succeeded', 'queued', 'succeeded', 'succeeded']
    assert second_run['items'][0]['revision_reused_from']['run_id'] == source['run_id']
    assert second_run['items'][3]['revision_reused_from']['run_id'] == first['run_id']
    assert f"/{first['run_id']}/company-muyuan/" in second_run['items'][2]['partial_report_path']
    assert second_run['items'][2]['resume_session_id'] == 'local-company-muyuan'
    assert all((store.root / key).read_bytes() == raw for key, raw in before.items())
    complete_revision(settings, store, second['run_id'])
    third_request = {'source_run_id': second['run_id'], 'reason': 'precise Zijin field review', 'topic_reviews': {'company-zijin': 'isolated test'}}
    third = revision.prepare_revision(settings, store, source_run_id=second['run_id'], review_document=third_request)
    third_run = payloads(settings)[-1]
    assert third['created'] and [i['status'] for i in third_run['items']] == ['succeeded', 'succeeded', 'succeeded', 'succeeded', 'queued']
    assert third_run['items'][0]['revision_reused_from']['run_id'] == source['run_id']
    assert third_run['items'][2]['revision_reused_from']['run_id'] == second['run_id']
    assert third_run['items'][3]['revision_reused_from']['run_id'] == first['run_id']
    assert f"/{first['run_id']}/company-zijin/" in third_run['items'][4]['partial_report_path']
    assert payloads(settings)[1] == completed_first


@pytest.mark.parametrize('corruption', ['reuse_sha', 'reuse_origin', 'missing_reuse_declaration', 'parent_payload', 'receipt', 'request'])
def test_revision_lineage_and_reuse_mismatch_rejected_without_new_writes(research, corruption):
    settings, store, source, request, native = research
    first = revision.prepare_revision(settings, store, source_run_id=source['run_id'], review_document=request)
    completed = complete_revision(settings, store, first['run_id'])
    if corruption == 'reuse_sha':completed['items'][0]['revision_reused_from']['sha256'] = 'wrong'
    if corruption == 'reuse_origin':completed['items'][0]['revision_reused_from']['run_id'] = 'c' * 32
    if corruption == 'missing_reuse_declaration':completed['items'][0].pop('revision_reused_from')
    if corruption in ('reuse_sha', 'reuse_origin', 'missing_reuse_declaration'):
        with sqlite3.connect(settings.db_path) as db:
            db.execute('UPDATE runs SET payload=? WHERE id=?', (json.dumps(completed), first['run_id']))
    if corruption == 'parent_payload':
        with sqlite3.connect(settings.db_path) as db:
            changed = copy.deepcopy(source);changed['updated_at'] = 'tampered'
            db.execute('UPDATE runs SET payload=? WHERE id=?', (json.dumps(changed),source['run_id']))
    if corruption == 'receipt':
        key = completed['revision']['receipt_key'];changed = store.get(key);changed['source_run_id'] = 'c' * 32;store.put(key, changed)
    if corruption == 'request':
        key = completed['revision']['review_request_key'];changed = store.get(key);changed['reason'] = 'tampered';store.put(key, changed)
    next_request = {'source_run_id': first['run_id'], 'reason': 'followup review', 'topic_reviews': {'company-muyuan': 'fix'}}
    before, db_bytes = all_bytes(store.root), Path(settings.db_path).read_bytes()
    with pytest.raises(ValueError):
        revision.prepare_revision(settings, store, source_run_id=first['run_id'], review_document=next_request)
    assert all_bytes(store.root) == before and Path(settings.db_path).read_bytes() == db_bytes
