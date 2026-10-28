#!/usr/bin/env python3
"""Read-only exact-review acceptance. No worker, model, DB or object-store writes.

Exit 0: verified; exit 2: unfinished; exit 3: manual command review; exit 1: rejected. A receipt or succeeded
flag alone never proves that the approved correction was executed or published.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import sys
import types

sys.dont_write_bytecode = True

from hermes_research.config import Settings
from hermes_research.executor import stream_evidence
from hermes_research.storage import ObjectStore, encode
from hermes_research.validation import validate_report, ValidationError

MODEL = "nvidia/nemotron-3.5-super-vl:free"
TOPICS = ("market-a-share", "industry-hog", "company-muyuan", "industry-copper", "company-zijin")
PENDING = {"queued", "running", "waiting_quota", "control_pending"}


class Rejected(ValueError):
    pass


class Unfinished(ValueError):
    pass


class ManualReviewRequired(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Rejected(message)


def digest(value):
    return sha256(encode(value)).hexdigest()


def ro_database(path):
    require(Path(path).is_file(), "existing database is missing")
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)


def load_runs(settings):
    db = ro_database(settings.db_path)
    try:
        return {key: {"status": status, "raw": payload, "run": json.loads(payload)}
                for key, status, payload in db.execute("SELECT id,status,payload FROM runs")}
    finally:
        db.close()


def read_file(path, root=None):
    file = Path(path)
    require(file.is_absolute(), "artifact path must be absolute")
    require(file.is_file() and not any(p.is_symlink() for p in (file, *file.parents)), "artifact is missing or a symlink")
    if root:
        require(file.resolve().is_relative_to(Path(root).resolve()), "artifact escaped its original workspace")
    return file.read_bytes()


def load_executor(path, expected_sha):
    raw = read_file(path)
    require(sha256(raw).hexdigest() == expected_sha, "approved CAS executor checksum mismatch")
    module = types.ModuleType("verified_exact_review_executor")
    module.__file__ = str(path)
    # Loading approved code must not create __pycache__ beside immutable kits.
    exec(compile(raw, str(path), "exec"), module.__dict__)
    return module


def check_lineage(run, runs, store):
    ancestors, current = {run["run_id"]: run}, run
    while current.get("revision"):
        metadata = current["revision"]
        parent_id = metadata["source_run_id"]
        require(parent_id not in ancestors and parent_id in runs, "revision ancestor is missing or cyclic")
        parent = runs[parent_id]["run"]
        require(runs[parent_id]["status"] == parent["status"] == "succeeded", "source ancestor terminal state changed")
        snapshot = store.get(metadata["source_snapshot_key"])
        require(snapshot == parent and digest(snapshot) == metadata["source_snapshot_sha256"], "source run changed since its approved snapshot")
        require(all(parent.get(k) == current.get(k) for k in ("period", "schema_sha256", "model")), "lineage changes frozen period/schema/model")
        require(digest(parent["schema"]) == parent["schema_sha256"], "source ancestor schema checksum mismatch")
        request = store.get(metadata["review_request_key"])
        require(digest(request) == metadata["review_request_sha256"], "approved review request checksum mismatch")
        receipt = store.get(metadata["receipt_key"])
        require(receipt["revision_run_id"] == current["run_id"] and all(receipt.get(k) == metadata.get(k) for k in (
            "source_run_id", "source_snapshot_key", "source_snapshot_sha256", "review_request_key", "review_request_sha256", "source_reports", "revised_topics", "reused_topics")), "preparation receipt does not bind its source/request")
        ancestors[parent_id] = parent
        current = parent
    return ancestors


def flag_value(argv, flag):
    require(isinstance(argv, list) and argv.count(flag) == 1, "approved terminal template has ambiguous arguments")
    index = argv.index(flag)
    require(index + 1 < len(argv), "approved terminal template has a missing flag value")
    return argv[index + 1]


def terminal_segments(command):
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|")
    lexer.whitespace_split = True
    segments, current = [], []
    for token in lexer:
        if token in ("&&", "||", ";"):
            if current:
                segments.append(current)
                current = []
        else:
            require(token not in ("|", "&"), "unexpected pipeline/background command in exact review")
            current.append(token)
    if current:
        segments.append(current)
    return segments


def terminal_result(output):
    value = json.loads(output) if isinstance(output, str) else output
    require(isinstance(value, dict) and value.get("exit_code") == 0 and not value.get("error"), "native terminal callback was not successful")
    return json.loads(value["output"])


def prove_native_execution(settings, native_home, folder, execution, review, output_path, raw_report, patch_count):
    log = folder / "session.log"
    raw_log = read_file(log, settings.workspace)
    require(len(raw_log) <= 50_000_000, "native log exceeds bounded verification size; manual review required")
    events = []
    for line in raw_log.decode("utf-8", errors="replace").splitlines():
        if line.lstrip().startswith("{"):
            value = json.loads(line)
            if isinstance(value, dict) and value.get("type") in ("system", "text", "tool_use", "tool_result", "result"):
                events.append(value)
    final = [e for e in events if e.get("type") == "result"]
    if not final or final[-1].get("exit_code") is None:
        raise Unfinished("actual native execution has no terminal result")
    require(final[-1].get("exit_code") == 0 and not final[-1].get("error"), "actual native result is not successful")
    session = execution["session_id"]
    require(final[-1].get("session_id") == session, "native result session differs from original resumed session")
    init = [e for e in events if e.get("type") == "system" and e.get("subtype") == "init"]
    require(init and all(e.get("model") == MODEL for e in init), "actual native init model differs from fixed model")
    captured = stream_evidence(log)
    for key in ("session_id", "model_reported", "event_count", "tool_calls", "tool_call_count", "successful_tool_call_count", "result_exit_code", "result_error", "tokens"):
        require(captured.get(key) == execution.get(key), "archived execution disagrees with actual native protocol: " + key)
    require(execution.get("log_bytes") == len(raw_log), "native log changed after execution archival")
    argv = review["terminal_argv_template"]
    expected = [str(v).replace("__TASK_REPORT_OUTPUT_ABSOLUTE_PATH__", str(output_path)) for v in argv]
    require(flag_value(expected, "--output") == str(output_path), "approved terminal output is not this original attempt")
    calls = [e for e in events if e.get("type") == "tool_use"]
    results = {e.get("tool_call_id"): e for e in events if e.get("type") == "tool_result"}
    approved = []
    for call in calls:
        require(call.get("name") == "terminal", "exact review invoked an unexpected research tool")
        command = call.get("input", {}).get("command")
        require(isinstance(command, str), "terminal command is missing")
        segments = terminal_segments(command)
        matches = [segment for segment in segments if segment == expected]
        if matches:
            require(len(matches) == 1, "approved CAS command executed ambiguously")
            callback = results.get(call.get("tool_call_id"))
            require(callback and not callback.get("is_error"), "approved CAS has no genuine successful terminal callback")
            summary = terminal_result(callback["output"])
            require(summary.get("output") == str(output_path) and summary.get("report_sha256") == sha256(raw_report).hexdigest(), "actual CAS stdout does not bind the archived raw output")
            require(summary.get("review_id") == review["review_id"] and summary.get("applied_patch_count") == patch_count, "actual CAS stdout does not identify the approved patch")
            approved.append((call, callback, summary))
        for segment in segments:
            if segment == expected:
                continue
            require("$(" not in command and "`" not in command, "unapproved command substitution in terminal review")
            if not segment or Path(segment[0]).name not in ("pwd", "date", "echo", "ls", "stat", "sha256sum", "mkdir"):
                raise ManualReviewRequired("extra terminal command is outside the approved template/preflight list; review its safety/equivalence without rerunning the model")
    require(approved, "no actual terminal execution of the approved CAS command was proved")
    native = ro_database(Path(native_home) / "state.db")
    try:
        require(native.execute("SELECT 1 FROM sessions WHERE id=?", (session,)).fetchone(), "original native session is absent from durable Hermes state")
        for call, callback, summary in approved:
            tool_id = call["tool_call_id"]
            rows = native.execute("SELECT content,timestamp FROM messages WHERE session_id=? AND role='tool' AND tool_call_id=? AND tool_name='terminal'", (session, tool_id)).fetchall()
            require(rows, "successful CAS callback is absent from original-session native messages")
            matches = [row for row in rows if terminal_result(row[0]) == summary]
            require(matches, "native session tool result disagrees with actual CAS stdout")
            start, finish = [datetime.fromisoformat(execution[k]).timestamp() for k in ("started_at", "finished_at")]
            require(any(start - 5 <= float(row[1]) <= finish + 5 for row in matches), "native CAS callback timestamp is outside the original execution")
            messages = native.execute("SELECT tool_calls FROM messages WHERE session_id=? AND role='assistant' AND tool_calls IS NOT NULL", (session,)).fetchall()
            found = False
            for row in messages:
                for request in json.loads(row[0]):
                    if request.get("id") == tool_id:
                        function = request.get("function", {})
                        arguments = function.get("arguments", {})
                        if isinstance(arguments, str):
                            arguments = json.loads(arguments)
                        found |= function.get("name") == "terminal" and arguments.get("command") == call["input"]["command"]
            require(found, "CAS invocation is absent from original-session assistant tool calls")
    finally:
        native.close()
    return {"original_session_id": session, "approved_terminal_call_ids": [call["tool_call_id"] for call, _, _ in approved],
            "actual_tool_call_count": len(calls), "new_web_tool_calls": 0, "native_log_sha256": sha256(raw_log).hexdigest()}


def verify_selected(settings, store, native_home, run, item, review, parent_report, source_info):
    executor = load_executor(review["script_path"], review["script_sha256"])
    argv = review["terminal_argv_template"]
    base_raw = read_file(flag_value(argv, "--base"))
    patch_raw = read_file(flag_value(argv, "--patch"))
    require(sha256(patch_raw).hexdigest() == review["staged_patch_sha256"], "approved patch file checksum mismatch")
    base = executor.load_file(flag_value(argv, "--base"))
    patch = executor.load_file(flag_value(argv, "--patch"))
    require(digest(base) == review["base_report_sha256"] == patch["base_report_sha256"], "approved base report checksum mismatch")
    require(executor.strict_equal(base, parent_report), "approved CAS base differs from its frozen source publication")
    require(patch["review_id"] == review["review_id"] and len(patch["patches"]) == review["patch_count"], "approved patch identity/count mismatch")
    prefix = f"agent_research/research_report/{run['period']}/{item['category']}/{item['topic_id']}/{run['run_id']}"
    require(item["object_key"] == prefix + "/report.json", "selected report is outside its actual revision identity")
    envelope = store.get(item["object_key"])
    require(all(envelope.get(k) == v for k, v in (("run_id", run["run_id"]), ("topic_id", item["topic_id"]), ("period", run["period"]),
        ("model_requested", MODEL), ("prompt_sha256", item["prompt_sha256"]), ("schema_sha256", run["schema_sha256"]))), "published report identity/model/frozen hashes mismatch")
    artifacts = envelope["artifacts"]
    match = re.fullmatch(re.escape(prefix) + r"/attempts/([1-9][0-9]*)/execution\.json", artifacts["execution"])
    require(match, "published execution is not an actual numbered revision attempt")
    folder = Path(settings.workspace) / run["run_id"] / item["topic_id"] / ("attempt-" + match[1])
    execution = store.get(artifacts["execution"])
    if execution.get("exit_code") is None:
        raise Unfinished("archived actual execution is not terminal")
    require(execution["exit_code"] == 0 and not execution.get("timed_out") and not execution.get("daily_quota_exhausted"), "published execution is failed, timed out or quota paused")
    require(all(execution.get(k) == MODEL for k in ("model_requested", "model_reported")), "actual execution model differs from fixed model")
    require(execution.get("session_id") == execution.get("resumed_session_id") == item.get("resume_session_id") == source_info["session_id"], "actual execution did not resume the original source session")
    require(not execution.get("gateway_control") or execution["gateway_control"].get("settled"), "native execution control has not settled")
    local_execution = json.loads(read_file(folder / "execution.json", settings.workspace))
    require(all(execution.get(k) == v for k, v in local_execution.items()), "local and archived execution evidence disagree")
    raw_bytes = store.get_bytes(artifacts["execution"].rsplit("/", 1)[0] + "/raw_report.json")
    require(read_file(folder / "report.json", settings.workspace) == raw_bytes, "local report differs from archived raw bytes")
    raw = json.loads(raw_bytes)
    receipt = raw["数据质量审计"]["独立内容修订"]
    timestamp = receipt["实际修订执行时间"]
    moment = datetime.fromisoformat(timestamp)
    require(moment.tzinfo and raw["生成时间"] == timestamp, "actual CAS generation timestamp is missing or inconsistent")
    require(datetime.fromisoformat(execution["started_at"]) <= moment <= datetime.fromisoformat(execution["finished_at"]), "actual CAS timestamp is outside its recorded execution")
    expected, expected_receipt = executor.apply_document(base, patch, clock=moment)
    require(executor.strict_equal(receipt, expected_receipt), "independent correction receipt differs from deterministic approved execution")
    require(executor.strict_equal(raw, expected), "actual report body differs from approved deterministic CAS; receipt alone is insufficient")
    normalized = copy.deepcopy(expected)
    validation = validate_report(normalized, run["schema"], run, generated_after=execution["started_at"], check_urls=False)
    before_summary, after_summary = copy.deepcopy(expected), copy.deepcopy(normalized)
    before_summary["总体判断"].pop("六项条件汇总", None)
    after_summary["总体判断"].pop("六项条件汇总", None)
    require(executor.strict_equal(before_summary, after_summary), "validator changed report content beyond its documented six-condition normalization")
    require(executor.strict_equal(envelope["report"], normalized), "published report differs beyond documented server normalization")
    require(envelope["validation"]["passed"] and store.get(artifacts["validation"])["passed"], "published validation evidence is not passing")
    require(store.get(artifacts["ledger"]) == normalized["原始数据台账"] and store.get(artifacts["calculations"]) == normalized["计算结果"], "published numeric artifacts disagree with the actual report")
    judgments = store.get(artifacts["judgments"])
    require(all(judgments.get(k) == normalized[k] for k in ("总体判断", "六项条件明细", "机会评估", "入场观察")), "judgment artifact disagrees with published report")
    require(raw["报告周期"] == base["报告周期"], "approved review changed the observation period")
    require(len(raw["原始数据台账"]) == len(base["原始数据台账"]) and all(all(executor.strict_equal(a.get(k), b.get(k)) for k in ("value", "unit")) for a, b in zip(raw["原始数据台账"], base["原始数据台账"])), "review changed original financial ledger values/units")
    require(len(raw["计算结果"]) == len(base["计算结果"]) and all(all(executor.strict_equal(a.get(k), b.get(k)) for k in ("operation", "inputs", "result", "unit")) for a, b in zip(raw["计算结果"], base["计算结果"])), "review changed original calculation operands/results/units")
    require([s.get("url") for s in raw["来源清单"]] == [s.get("url") for s in base["来源清单"]], "review changed original source URLs")
    query = store.get(artifacts["prompt"])
    require(digest(query.get("分层提示文件", query.get("documents"))) == item["prompt_sha256"], "actual execution used different frozen prompt documents")
    require(digest(query.get("输出JSONSchema", query.get("schema"))) == run["schema_sha256"], "actual execution used another schema")
    context = query.get("本期上游研究结果", query.get("upstream_reports", {}))
    dependency_keys = []
    for topic in [*item.get("depends_on", []), *item.get("optional_depends_on", [])]:
        parent = next(row for row in run["items"] if row["topic_id"] == topic)
        if parent["status"] == "succeeded":
            require(context.get(topic) == store.get(parent["object_key"])["report"], "actual execution context differs from this period's upstream publication")
            dependency_keys.append(parent["object_key"])
    native = prove_native_execution(settings, native_home, folder, execution, review, folder / "report.json", raw_bytes, len(patch["patches"]))
    return {"topic_id": item["topic_id"], "status": "verified", "report_key": item["object_key"], "raw_sha256": sha256(raw_bytes).hexdigest(),
            "approved_base_sha256": digest(base), "approved_patch_sha256": sha256(patch_raw).hexdigest(), "approved_script_sha256": review["script_sha256"],
            "current_upstream_report_keys": dependency_keys, "frozen_validation_passed": validation["passed"], **native}


def verify(settings, store, *, run_id, native_home=None):
    result = {"run_id": run_id, "status": "failed", "read_only": True, "model_calls": 0, "reports": [],
              "scope": "Exact approved output/provenance verification; not independent verification of every financial input or source content"}
    try:
        require(re.fullmatch(r"[a-f0-9]{32}", run_id), "invalid research run identity")
        runs = load_runs(settings)
        require(run_id in runs, "research run not found")
        run = runs[run_id]["run"]
        if run["status"] in PENDING or any(item["status"] in PENDING for item in run["items"]):
            return {**result, "status": "pending", "run_status": run["status"], "resume_after": run.get("resume_after"),
                    "reports": [{"topic_id": i["topic_id"], "status": i["status"]} for i in run["items"]]}
        require(run["status"] == runs[run_id]["status"] == "succeeded" and all(i["status"] == "succeeded" for i in run["items"]), "research run has failed or incomplete reports")
        require(settings.model == run["model"] == MODEL and digest(run["schema"]) == run["schema_sha256"], "fixed model or frozen schema mismatch")
        require(tuple(i["topic_id"] for i in run["items"]) == TOPICS, "unexpected research topic order")
        lineage = check_lineage(run, runs, store)
        metadata = run["revision"]
        parent = lineage[metadata["source_run_id"]]
        request = store.get(metadata["review_request_key"])
        reviews = request["topic_reviews"]
        require(set(reviews) == set(metadata["revised_topics"]), "approved selected topics differ from revision metadata")
        for item in run["items"]:
            topic = item["topic_id"]
            require(digest(item["prompt_documents"]) == item["prompt_sha256"], "frozen item prompt checksum mismatch")
            source_info = metadata["source_reports"][topic]
            parent_item = next(i for i in parent["items"] if i["topic_id"] == topic)
            require(parent_item["object_key"] == source_info["report_key"], "source publication changed its identity")
            source_raw = store.get_bytes(source_info["report_key"])
            require(sha256(source_raw).hexdigest() == source_info["report_sha256"], "old source publication changed after revision preparation")
            source_envelope = json.loads(source_raw)
            origin = source_info.get("origin_run_id", source_envelope["run_id"])
            require(origin in lineage and origin == source_envelope["run_id"] and source_envelope["topic_id"] == topic, "source report is not a verified ancestor")
            if topic not in reviews:
                reused = item.get("revision_reused_from", {})
                require(reused.get("run_id") == origin and reused.get("object_key") == item["object_key"] == source_info["report_key"] and reused.get("sha256") == source_info["report_sha256"], "reused report lacks exact origin/key/hash provenance")
                result["reports"].append({"topic_id": topic, "status": "verified_reuse", "source_run_id": origin, "source_report_sha256": source_info["report_sha256"]})
            else:
                require(reviews[topic]["source_published_report_object_key"] == source_info["report_key"], "approved CAS refers to a different source publication")
                result["reports"].append(verify_selected(settings, store, native_home or os.environ.get("HERMES_HOME", "/data/hermes"), run, item, reviews[topic], source_envelope["report"], source_info))
        result["status"] = "verified"
        result["source_run_id"] = metadata["source_run_id"]
        return result
    except Unfinished as exc:
        return {**result, "status": "pending", "reason": str(exc)}
    except ManualReviewRequired as exc:
        return {**result, "status": "manual_review_required", "reason": str(exc),
                "scope": "Approved report content comparison passed; this flag requests command evidence review and is not a finding of incorrect financial content"}
    except (Rejected, ValidationError, ValueError, KeyError, OSError, sqlite3.Error) as exc:
        return {**result, "status": "failed", "error_type": type(exc).__name__, "reason": str(exc)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default="dfb6d3039d2148a6a5d3a7894022b3d9")
    args = parser.parse_args()
    settings = Settings.load()
    result = verify(settings, ObjectStore(settings.minio), run_id=args.run_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "verified" else 2 if result["status"] == "pending" else 3 if result["status"] == "manual_review_required" else 1


if __name__ == "__main__":
    raise SystemExit(main())
