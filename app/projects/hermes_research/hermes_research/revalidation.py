"""Offline promotion of an unchanged, genuinely completed research artifact."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re
import uuid

from . import __version__
from .engine import Engine, TERMINAL
from .periods import now
from .storage import encode, identifier
from .validation import load_report, validate_report


def apply_source_review(report, document):
    if not isinstance(document, dict) or set(document) - {"source_reviews", "manual_review"}:
        raise ValueError("source review only permits source_reviews and manual_review")
    reviews, notes = document.get("source_reviews", []), document.get("manual_review", [])
    if not isinstance(reviews, list) or not isinstance(notes, list) or any(not isinstance(note, str) for note in notes):
        raise ValueError("source review rows and manual review strings must be arrays")
    ranking = {"未核验": 0, "仅搜索摘要": 1, "已访问原文": 2}
    known = {source["source_id"]: source for source in report.get("来源清单", [])}
    records, seen = [], set()
    for row in reviews:
        if not isinstance(row, dict) or set(row) - {"source_id", "verification_status", "reason", "evidence_ref"}:
            raise ValueError("source review cannot modify numbers or other report fields")
        source_id, status = row.get("source_id"), row.get("verification_status")
        if source_id not in known or source_id in seen:
            raise ValueError("source review must uniquely reference existing source_id")
        if not isinstance(row.get("reason"), str) or not row["reason"].strip() or not isinstance(row.get("evidence_ref", ""), str):
            raise ValueError("source downgrade requires an explicit reason and string evidence reference")
        source = known[source_id]
        old = source.get("verification_status")
        if old not in ranking or status not in ranking or ranking[status] >= ranking[old]:
            raise ValueError("source review only permits strict verification downgrades")
        source["model_claimed_verification_status"] = old
        source["verification_status"] = status
        records.append({**row, "model_claimed_verification_status": old})
        seen.add(source_id)
    review = {"at": now(), "source_reviews": records, "manual_review": notes,
              "scope": "仅复核执行证据并下调来源核验状态；模型数值与观点未被人工改写，原始声称保留在raw及本记录。"}
    report["数据质量审计"]["执行证据复核"] = review
    return review


def revalidate(settings, store, *, run_id, topic_id, report_path, execution_path, reason, source_review_path=None):
    import fcntl
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("a nonempty revalidation reason is required")
    identifier(run_id)
    identifier(topic_id)
    if not Path(settings.db_path).is_file():
        raise ValueError("the existing research queue database is required")
    with open(settings.db_path + ".worker.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("research worker is active; offline revalidation requires its exclusive lock")
        engine = Engine(settings, store)
        run = engine.state.get(run_id)
        if not run:
            raise ValueError("research run not found")
        item = next((item for item in run["items"] if item["topic_id"] == topic_id), None)
        if not item or item["status"] != "failed":
            raise ValueError("only an existing failed research item may be revalidated")
        report_file, execution_file = Path(report_path), Path(execution_path)
        root = (Path(settings.workspace) / run_id / topic_id).resolve()
        for path in (report_file, execution_file):
            if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
                raise ValueError("artifact must be an original file in this run/topic workspace")
        if report_file.name != "report.json" or execution_file.name != "execution.json" or report_file.parent.resolve() != execution_file.parent.resolve():
            raise ValueError("report.json and execution.json must belong to the same execution directory")
        match = re.fullmatch(r"attempt-([1-9][0-9]*)", report_file.parent.name)
        if not match:
            raise ValueError("artifact must belong to an original numbered execution attempt")
        evidence = json.loads(execution_file.read_bytes())
        if evidence.get("exit_code") != 0 or evidence.get("timed_out") or evidence.get("daily_quota_exhausted"):
            raise ValueError("only a normally completed, non-timeout execution may be revalidated")
        if evidence.get("gateway_control") and not evidence["gateway_control"].get("settled"):
            raise ValueError("execution termination has not been confirmed")
        if not evidence.get("started_at") or not evidence.get("session_id"):
            raise ValueError("original execution time and native session identity are required")
        if evidence.get("prompt_sha256") != item["prompt_sha256"] or evidence.get("schema_sha256") != run["schema_sha256"]:
            raise ValueError("artifact hashes do not belong to this frozen run/topic")
        if evidence.get("model_requested") != run["model"]:
            raise ValueError("artifact model does not match the frozen research run")
        if sha256(encode(run["schema"])).hexdigest() != run["schema_sha256"]:
            raise ValueError("frozen run schema checksum does not match")
        prefix = f"agent_research/research_report/{run['period']}/{item['category']}/{topic_id}/{run_id}"
        original = prefix + "/attempts/" + match[1]
        raw_bytes = report_file.read_bytes()
        if store.get_bytes(original + "/raw_report.json") != raw_bytes:
            raise ValueError("local report differs from the originally archived raw research output")
        archived_execution = store.get(original + "/execution.json")
        for key in ("started_at", "finished_at", "exit_code", "timed_out", "session_id", "model_requested", "prompt_sha256", "schema_sha256"):
            if evidence.get(key) != archived_execution.get(key):
                raise ValueError("local execution evidence differs from its original archive: " + key)
        report = load_report(report_file)
        review = apply_source_review(report, json.loads(Path(source_review_path).read_bytes())) if source_review_path else None
        result = validate_report(report, run["schema"], run, generated_after=evidence["started_at"], check_urls=settings.verify_source_urls)
        if review:
            result["quality_status"] = "data_incomplete"
            result["manual_review"] = review["manual_review"]
            for row in review["source_reviews"]:
                result["warnings"].append("来源" + row["source_id"] + "核验状态已按真实执行证据下调；原模型声称保留，数值未改写")
            result["warnings"].extend(review["manual_review"])
        repair_key = prefix + "/repairs/" + uuid.uuid4().hex
        receipt = {"run_id": run_id, "topic_id": topic_id, "reason": reason.strip(), "at": now(), "service_version": __version__,
                   "source_attempt": int(match[1]), "raw_report_key": original + "/raw_report.json", "raw_report_sha256": sha256(raw_bytes).hexdigest(),
                   "execution_key": original + "/execution.json", "execution_sha256": sha256(encode(archived_execution)).hexdigest(),
                   "frozen_schema_sha256": run["schema_sha256"], "prompt_sha256": item["prompt_sha256"],
                   "previous_status": item["status"], "previous_error": item.get("error"),
                   "previous_validation_key": original + "/validation.json", "model_calls_performed": 0}
        if review:
            receipt["source_review"] = review
            store.put(repair_key + "/source-review.json", review)
        store.put(repair_key + "/receipt.json", receipt)
        engine.publish_report(run, item, report, result, archived_execution,
                              execution_key=original + "/execution.json", prompt_key=original + "/prompt.json",
                              validation_key=repair_key + "/validation.json",
                              extra_artifacts={"repair": repair_key + "/receipt.json", "raw_report": original + "/raw_report.json",
                                               **({"source_review": repair_key + "/source-review.json"} if review else {})})
        item["repair_key"] = repair_key + "/receipt.json"
        if all(value["status"] in TERMINAL for value in run["items"]):
            successful = sum(value["status"] == "succeeded" for value in run["items"])
            run["status"] = "succeeded" if successful == len(run["items"]) else "partial" if successful else "failed"
        engine.persist(run)
        return {"run_id": run_id, "topic_id": topic_id, "status": item["status"], "object_key": item["object_key"],
                "quality_status": item["quality_status"], "repair_key": item["repair_key"], "model_calls_performed": 0}
