#!/usr/bin/env python3
"""Prepare a reviewed revision offline; never invoke Hermes or edit source reports.

Run in the existing research image with its normal mounts and worker stopped.
The existing exclusive worker lock, frozen inputs, local/raw byte agreement and
native session identities are required. Start the service separately afterward.
"""
from __future__ import annotations

import argparse
import copy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

from hermes_research.config import Settings
from hermes_research.periods import now
from hermes_research.storage import ObjectStore, encode

MODEL = "nvidia/nemotron-3.5-super-vl:free"
TOPICS = ("market-a-share", "industry-hog", "company-muyuan", "industry-copper", "company-zijin")
REVISE = set(TOPICS[2:])
TERMINAL_RUNS = {"succeeded", "partial", "failed", "canceled"}


def checksum(value):
    return sha256(encode(value)).hexdigest()


def readonly_database(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)


def check_review(document, source_run_id):
    if not isinstance(document, dict) or set(document) - {"source_run_id", "reason", "topic_reviews"}:
        raise ValueError("review requires reason and topic_reviews; optional source_run_id only")
    if document.get("source_run_id", source_run_id) != source_run_id:
        raise ValueError("review source_run_id differs from selected source")
    if not isinstance(document.get("reason"), str) or not document["reason"].strip():
        raise ValueError("a nonempty independent review reason is required")
    reviews = document.get("topic_reviews")
    if not isinstance(reviews, dict) or not reviews or not set(reviews).issubset(REVISE):
        raise ValueError("topic_reviews must name a nonempty subset of Muyuan, copper and Zijin")
    if "industry-copper" in reviews and "company-zijin" not in reviews:
        raise ValueError("revising copper requires revising its dependent Zijin report")
    for value in reviews.values():
        if not isinstance(value, (dict, str)) or not value or (isinstance(value, str) and not value.strip()):
            raise ValueError("each topic review must be a nonempty object or string")
    # Reject non-JSON/NaN and freeze a caller-independent copy before hashing.
    return json.loads(encode(document))


def checked_lineage(store, source, rows):
    """Verify every parent against its archived snapshot, request and receipt."""
    by_id = {row[0]: json.loads(row[3]) for row in rows}
    lineage = {source["run_id"]: source}
    current = source
    while current.get("revision"):
        metadata = current["revision"]
        parent_id = metadata.get("source_run_id")
        if parent_id in lineage or parent_id not in by_id:
            raise ValueError("revision lineage has a cycle or missing parent")
        parent = by_id[parent_id]
        snapshot = store.get(metadata["source_snapshot_key"])
        if snapshot != parent or checksum(snapshot) != metadata.get("source_snapshot_sha256"):
            raise ValueError("revision parent snapshot no longer matches its durable source")
        if any(parent.get(key) != current.get(key) for key in ("period", "model", "schema_sha256")):
            raise ValueError("revision lineage changes the period, model or frozen schema")
        request = store.get(metadata["review_request_key"])
        if checksum(request) != metadata.get("review_request_sha256"):
            raise ValueError("revision request checksum does not match lineage")
        receipt = store.get(metadata["receipt_key"])
        if receipt.get("revision_run_id") != current["run_id"] or any(receipt.get(key) != metadata.get(key) for key in (
            "source_run_id", "source_snapshot_key", "source_snapshot_sha256", "review_request_key", "review_request_sha256")):
            raise ValueError("revision receipt does not identify the frozen parent/request")
        lineage[parent_id] = parent
        current = parent
    return lineage


def original_artifacts(settings, store, source, item, lineage):
    raw_envelope = store.get_bytes(item["object_key"])
    envelope = json.loads(raw_envelope)
    origin_id = envelope.get("run_id")
    reused = item.get("revision_reused_from")
    if reused:
        metadata = source.get("revision", {})
        parent = lineage.get(metadata.get("source_run_id"))
        origin = lineage.get(origin_id)
        parent_item = next((row for row in (parent or {}).get("items", []) if row["topic_id"] == item["topic_id"]), None)
        origin_item = next((row for row in (origin or {}).get("items", []) if row["topic_id"] == item["topic_id"]), None)
        recorded = metadata.get("source_reports", {}).get(item["topic_id"], {})
        if not parent_item or not origin_item or origin_id == source["run_id"] or item["topic_id"] not in metadata.get("reused_topics", []):
            raise ValueError("reused report must have an explicit verified ancestor and parent")
        if (reused.get("run_id") != origin_id or reused.get("object_key") != item["object_key"] or
            reused.get("sha256") != sha256(raw_envelope).hexdigest() or
            recorded.get("report_key") != item["object_key"] or recorded.get("report_sha256") != reused.get("sha256")):
            raise ValueError("reused report origin, object key or checksum does not match its declaration")
        for previous in (parent_item, origin_item):
            if any(previous.get(key) != item.get(key) for key in ("topic_id", "category", "object_key", "prompt_sha256")) or previous.get("status") != "succeeded":
                raise ValueError("reused report differs from its durable parent/origin item")
    elif origin_id != source["run_id"]:
        raise ValueError("source envelope identity has no explicit verified reuse declaration")
    if any(envelope.get(key) != value for key, value in (
        ("run_id", origin_id), ("period", source["period"]), ("topic_id", item["topic_id"]),
        ("prompt_sha256", item["prompt_sha256"]), ("schema_sha256", source["schema_sha256"]), ("model_requested", MODEL))):
        raise ValueError("source envelope identity or frozen hashes/model do not match")
    if not envelope.get("validation", {}).get("passed"):
        raise ValueError("source report lacks successful validation provenance")
    execution_key = envelope["artifacts"]["execution"]
    execution = store.get(execution_key)
    if execution.get("exit_code") != 0 or execution.get("timed_out") or execution.get("daily_quota_exhausted"):
        raise ValueError("source execution was not normally completed")
    if any(execution.get(key) != value for key, value in (
        ("model_requested", MODEL), ("model_reported", MODEL),
        ("prompt_sha256", item["prompt_sha256"]), ("schema_sha256", source["schema_sha256"]))):
        raise ValueError("source execution model or frozen hashes do not match")
    if execution.get("gateway_control") and not execution["gateway_control"].get("settled"):
        raise ValueError("source execution control has not settled")
    session = execution.get("session_id")
    if not isinstance(session, str) or not re.fullmatch(r"local-[A-Za-z0-9_-]+", session):
        raise ValueError("source has no valid native session identity")
    prefix = f"agent_research/research_report/{source['period']}/{item['category']}/{item['topic_id']}/{origin_id}"
    match = re.fullmatch(re.escape(prefix) + r"/attempts/([1-9][0-9]*)/execution\.json", execution_key)
    if not match:
        raise ValueError("source execution must identify an archived numbered attempt")
    if item["object_key"] != prefix + "/report.json":
        raise ValueError("report object key does not belong to its declared origin")
    folder = Path(settings.workspace) / origin_id / item["topic_id"] / ("attempt-" + match[1])
    report_file, execution_file = folder / "report.json", folder / "execution.json"
    for file in (report_file, execution_file):
        if file.is_symlink() or not file.is_file() or not file.resolve().is_relative_to(Path(settings.workspace).resolve()):
            raise ValueError("original report and execution files must exist inside the research workspace")
    raw_key = execution_key.rsplit("/", 1)[0] + "/raw_report.json"
    raw_report = store.get_bytes(raw_key)
    if report_file.read_bytes() != raw_report:
        raise ValueError("original local report differs from its archived raw output")
    local_execution = json.loads(execution_file.read_bytes())
    # The engine appends prior_execution_keys and cumulative counts after the
    # executor saves its local evidence; its original fields must still agree.
    if any(execution.get(key) != value for key, value in local_execution.items()):
        raise ValueError("local execution fields differ from the archived execution")
    prior_keys = list(dict.fromkeys([*execution.get("prior_execution_keys", []), execution_key]))
    for key in prior_keys:
        prior = store.get(key)
        if prior.get("session_id") != session or prior.get("model_requested") != MODEL:
            raise ValueError("source execution chain changes session or model")
    return {"origin_run_id": origin_id, "report_key": item["object_key"], "report_sha256": sha256(raw_envelope).hexdigest(),
            "raw_report_key": raw_key, "raw_report_sha256": sha256(raw_report).hexdigest(),
            "execution_key": execution_key, "execution_sha256": checksum(execution),
            "session_id": session, "report_path": str(report_file), "execution_path": str(execution_file),
            "prior_execution_keys": prior_keys}


def prepare_revision(settings, store, *, source_run_id, review_document, dry_run=False):
    import fcntl
    if not re.fullmatch(r"[a-f0-9]{32}", source_run_id):
        raise ValueError("source run ID must be a 32-character hex identity")
    document = check_review(review_document, source_run_id)
    selected = set(document["topic_reviews"])
    request_sha = checksum(document)
    idempotency = f"revision:{source_run_id}:{request_sha}"
    if settings.model != MODEL or not Path(settings.db_path).is_file():
        raise ValueError("the existing single-model research database/configuration is required")
    lock_path = Path(settings.db_path + ".worker.lock")
    if not lock_path.is_file():
        raise ValueError("existing worker lock is required; do not initialize another queue")
    # r+ deliberately does not create or truncate a lock or database before validation.
    with lock_path.open("r+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("research worker is active; stop it before preparing a revision") from exc
        with readonly_database(settings.db_path) as db:
            rows = db.execute("SELECT id,idempotency,status,payload FROM runs").fetchall()
        source_row = next((row for row in rows if row[0] == source_run_id), None)
        if source_row is None:
            raise ValueError("source run does not exist")
        source = json.loads(source_row[3])
        if source.get("status") != "succeeded" or source.get("model") != MODEL or source_row[2] != "succeeded":
            raise ValueError("source must be a successful run of the fixed model")
        if tuple(item.get("topic_id") for item in source.get("items", [])) != TOPICS or any(item.get("status") != "succeeded" for item in source["items"]):
            raise ValueError("source must contain all five successful reports in their original order")
        if checksum(source["schema"]) != source.get("schema_sha256"):
            raise ValueError("source frozen schema checksum does not match")
        existing = next((json.loads(row[3]) for row in rows if row[1] == idempotency), None)
        if existing:
            if existing.get("revision", {}).get("source_run_id") != source_run_id or existing.get("revision", {}).get("review_request_sha256") != request_sha:
                raise ValueError("existing revision provenance does not match the request")
            return {"created": False, "run_id": existing["run_id"], "status": existing["status"],
                    "receipt_key": existing["revision"]["receipt_key"], "model_calls_performed": 0}
        if any(row[2] not in TERMINAL_RUNS for row in rows):
            raise ValueError("another nonterminal run exists; do not prepare overlapping research")
        lineage = checked_lineage(store, source, rows)
        native_path = Path(os.environ.get("HERMES_HOME", "/data/hermes")) / "state.db"
        if not native_path.is_file():
            raise ValueError("existing native session database is required")
        originals = {}
        with readonly_database(native_path) as native:
            for item in source["items"]:
                if checksum(item["prompt_documents"]) != item.get("prompt_sha256"):
                    raise ValueError("source frozen prompt checksum does not match")
                original = original_artifacts(settings, store, source, item, lineage)
                if not native.execute("SELECT 1 FROM sessions WHERE id=?", (original["session_id"],)).fetchone():
                    raise ValueError("source native session is missing from durable Hermes state")
                originals[item["topic_id"]] = original
        revision_id, timestamp = uuid.uuid4().hex, now()
        prefix = f"agent_research/research_report/{source['period']}/revisions/{revision_id}"
        receipt_key = prefix + "/receipt.json"
        revision = {"source_run_id": source_run_id, "review_request_sha256": request_sha,
                    "review_request_key": prefix + "/request.json", "source_snapshot_key": prefix + "/source-run.json",
                    "source_snapshot_sha256": checksum(source), "receipt_key": receipt_key,
                    "reused_topics": [topic for topic in TOPICS if topic not in selected],
                    "revised_topics": [topic for topic in TOPICS if topic in selected], "source_reports": originals}
        value = {key: copy.deepcopy(source[key]) for key in (
            "period", "start_date", "end_date", "manifest_key", "manifest_sha256", "schema", "schema_sha256", "model")}
        value.update(run_id=revision_id, status="queued", created_at=timestamp, updated_at=timestamp,
                     not_before=0, rerun_reason=document["reason"], revision=revision, items=[])
        for old in source["items"]:
            topic, original = old["topic_id"], originals[old["topic_id"]]
            if topic not in selected:
                item = copy.deepcopy(old)
                item["revision_reused_from"] = {"run_id": original["origin_run_id"], "object_key": original["report_key"], "sha256": original["report_sha256"]}
            else:
                item = {key: copy.deepcopy(old[key]) for key in (
                    "topic_id", "title", "category", "depends_on", "optional_depends_on", "prompt_documents", "prompt_sha256") if key in old}
                if "previous_report" in old:
                    item["previous_report"] = copy.deepcopy(old["previous_report"])
                item.update(status="queued", attempts=0, execution_count=0,
                            resume_session_id=original["session_id"], partial_report_path=original["report_path"],
                            resume_context_path=original["execution_path"], repair_execution_keys=original["prior_execution_keys"],
                            revision_source=original,
                            last_failure={"kind": "independent_content_review", "validation": None,
                                "review_request": {"reason": document["reason"], "topic_review": document["topic_reviews"][topic],
                                    "source_report": original, "request_key": revision["review_request_key"], "request_sha256": request_sha}})
            value["items"].append(item)
        receipt = {"revision_run_id": revision_id, "source_run_id": source_run_id, "at": timestamp,
                   "reason": document["reason"], **revision, "model_calls_performed": 0,
                   "source_run_modified": False, "scheduler_modified": False,
                   "execution": "offline preparation only; start the existing worker separately"}
        if dry_run:
            return {"created": False, "dry_run": True, "proposed_run_id": revision_id, "receipt": receipt,
                    "items": [{k: item.get(k) for k in ("topic_id", "status", "resume_session_id")} for item in value["items"]]}
        # All local/remote reads and rejection checks precede these writes. Objects
        # are appended under a new UUID, then the queue row is committed last.
        with sqlite3.connect(settings.db_path, timeout=10) as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT payload FROM runs WHERE id=?", (source_run_id,)).fetchone()[0] != source_row[3]:
                raise ValueError("source run changed during offline validation")
            if db.execute("SELECT 1 FROM runs WHERE status NOT IN ('succeeded','partial','failed','canceled') LIMIT 1").fetchone():
                raise ValueError("another nonterminal run appeared during offline validation")
            store.put(revision["review_request_key"], document)
            store.put(revision["source_snapshot_key"], source)
            store.put(receipt_key, receipt)
            for key, expected in ((revision["review_request_key"], request_sha), (revision["source_snapshot_key"], revision["source_snapshot_sha256"]), (receipt_key, checksum(receipt))):
                if sha256(store.get_bytes(key)).hexdigest() != expected:
                    raise ValueError("revision archive readback checksum failed")
            db.execute("INSERT INTO runs(id,idempotency,period,status,created_at,updated_at,payload,not_before) VALUES(?,?,?,?,?,?,?,?)",
                       (revision_id, idempotency, value["period"], "queued", timestamp, timestamp, json.dumps(value, ensure_ascii=False, allow_nan=False), 0))
        return {"created": True, "run_id": revision_id, "status": "queued", "receipt_key": receipt_key,
                "review_request_sha256": request_sha, "model_calls_performed": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", required=True)
    parser.add_argument("--review-json", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    settings = Settings.load()
    document = json.loads(Path(args.review_json).read_bytes())
    result = prepare_revision(settings, ObjectStore(settings.minio), source_run_id=args.source_run,
                              review_document=document, dry_run=args.dry_run)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
