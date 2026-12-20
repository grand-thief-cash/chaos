from __future__ import annotations

import copy
from hashlib import sha256
import json
import logging
from pathlib import Path
import threading
import time
import uuid

import httpx

from .executor import HermesExecutor, ControlPendingError
from .periods import now, period_range
from .state import State
from .storage import encode, identifier, checked_key
from .validation import load_report, validate_report, ValidationError
from .quota import QuotaClient, daily_quota_error, next_utc_reset

LOG = logging.getLogger("hermes_research")
TERMINAL = {"succeeded", "failed", "skipped", "canceled"}


def public_item(run, item):
    return {"run_id": run["run_id"], **{key: item.get(key) for key in (
        "topic_id", "title", "category", "status", "summary", "generated_at", "quality_status", "object_key", "error", "attempts", "execution_count", "resume_after", "quota_pauses")}}


def artifact_prefix(run):
    family = "research_debug" if run.get("debug") else "research_report"
    return f"agent_research/{family}/{run['period']}"


def period_detail(period, runs):
    latest = {}
    for run in runs:
        for item in run["items"]:
            latest.setdefault(item["topic_id"], public_item(run, item))
    selected = next(iter(runs), {})
    statuses = [item["status"] for item in latest.values()]
    status = "control_pending" if "control_pending" in statuses else "running" if "running" in statuses else "waiting_quota" if "waiting_quota" in statuses else "queued" if "queued" in statuses else (
        "succeeded" if statuses and all(status == "succeeded" for status in statuses) else
        "partial" if "succeeded" in statuses else "failed")
    return {"period": period, "start_date": selected.get("start_date"), "end_date": selected.get("end_date"),
            "status": status, "completed": sum(s == "succeeded" for s in statuses), "total": len(statuses),
            "generated_at": selected.get("updated_at"), "reports": list(latest.values()), "run_count": len(runs),
            "resume_after": selected.get("resume_after")}


class Engine:
    def __init__(self, settings, store, executor=None):
        self.settings, self.store = settings, store
        self.state = State(settings.db_path)
        self.executor = executor or HermesExecutor(settings)
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.worker = None
        self.heartbeats = None
        self.process_lock = None
        self.cancel_requested = set()
        self.quota = QuotaClient(settings)
        self.market = getattr(settings, "market_schedule", None)

    def start(self):
        # Uvicorn must use a single worker. The lock also rejects accidental duplicate containers.
        import fcntl
        self.process_lock = open(self.settings.db_path + ".worker.lock", "a")
        fcntl.flock(self.process_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.state.recover(self.settings.max_attempts, workspace=self.settings.workspace)
        self.worker = threading.Thread(target=self.loop, name="research-worker", daemon=True)
        self.heartbeats = threading.Thread(target=self.heartbeat_loop, name="research-callbacks", daemon=True)
        self.worker.start()
        self.heartbeats.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        getattr(self.executor, "shutdown", self.executor.terminate)()
        for thread in (self.worker, self.heartbeats):
            if thread:
                thread.join(timeout=100 if self.market and thread is self.worker else 15)
        if self.process_lock:
            self.process_lock.close()

    def enqueue(self, body: dict, meta: dict | None = None, *, debug=False, connection=None) -> tuple[dict, bool]:
        if meta and meta.get("run_id") and not self.settings.cronjob_base_url:
            raise ValueError("cronjob callback base URL is not configured")
        if meta and meta.get("exec_type", "ASYNC") not in ("ASYNC", "LONGRUN"):
            raise ValueError("research requires an ASYNC or LONGRUN scheduler execution")
        connection = connection or self.settings.managed_connection()
        interval = period_range(body.get("period"))
        manifest = self.store.get(self.settings.manifest_key)
        topics = [topic for topic in manifest["topics"] if topic.get("enabled", True)]
        selected = body.get("topic_ids")
        if selected:
            known = {topic["id"] for topic in topics}
            if not isinstance(selected, list) or any(topic not in known for topic in selected):
                raise ValueError("topic_ids must name enabled manifest topics")
            required = set(selected)
            while True:
                expanded = required | {dep for topic in topics if topic["id"] in required for dep in topic.get("depends_on", [])}
                if expanded == required:
                    break
                required = expanded
            topics = [topic for topic in topics if topic["id"] in required]
        seen = set()
        schema = self.store.get(manifest["schema_key"])
        common_keys = manifest.get("common_keys", [])
        items = []
        for topic in topics:
            topic_id = identifier(topic["id"])
            if topic_id in seen or any(dep not in seen for dep in topic.get("depends_on", [])):
                raise ValueError("topics must have unique ids in topological dependency order")
            if topic["category"] not in ("market", "industry", "company"):
                raise ValueError("unsupported report category")
            documents = [{"object_key": key, "document": self.store.get(key)} for key in dict.fromkeys([*common_keys, *topic["prompt_keys"]])]
            items.append({"topic_id": topic_id, "title": topic["title"], "category": topic["category"],
                          "depends_on": topic.get("depends_on", []), "status": "queued", "attempts": 0,
                          "optional_depends_on": topic.get("optional_depends_on", []),
                          "prompt_documents": documents, "prompt_sha256": sha256(encode(documents)).hexdigest()})
            seen.add(topic_id)
        if not items:
            raise ValueError("manifest contains no enabled research topics")
        plan_hash = sha256(encode({"manifest": manifest, "schema": schema, "items": items})).hexdigest()
        idempotency = interval["period"] + ":" + plan_hash
        if debug:
            idempotency = "debug:" + idempotency + ":" + uuid.uuid4().hex
        elif body.get("force"):
            if not body.get("reason"):
                raise ValueError("a reason is required for an explicit rerun")
            idempotency += ":" + uuid.uuid4().hex
        value = {"run_id": uuid.uuid4().hex, **interval, "status": "queued", "created_at": now(), "updated_at": now(),
                 "manifest_key": self.settings.manifest_key, "manifest_sha256": sha256(encode(manifest)).hexdigest(),
                 "schema": schema, "schema_sha256": sha256(encode(schema)).hexdigest(), "items": items,
                 "rerun_reason": body.get("reason"), "model": connection["model"] if connection else self.settings.model}
        if debug:
            value["debug"] = True
        if connection:
            value["connection"] = {key: connection[key] for key in ("id", "provider", "base_url", "model")}
        value, created = self.state.create(value, idempotency)
        if meta and meta.get("run_id"):
            if not self.settings.cronjob_base_url:
                raise ValueError("cronjob callback base URL is not configured")
            self.state.bind_callback(int(meta["run_id"]), value["run_id"], meta.get("exec_type", "ASYNC"))
        self.wake.set()
        return value, created

    def poll_market(self):
        if self.market and not self.stop.is_set():
            self.market.tick()

    def loop(self):
        while not self.stop.is_set():
            if self.state.has_control_pending():
                self.stop.wait(2)
                continue
            value = self.state.claim()
            if value:
                try:
                    self.execute_run(value)
                except Exception:
                    LOG.exception("research worker failed for run %s", value["run_id"])
                    if value["status"] not in ("control_pending", "waiting_quota"):
                        value["status"] = "queued"
                    self.state.save(value)
                    self.stop.wait(10)
            else:
                self.poll_market()
                self.wake.wait(2)
                self.wake.clear()

    def persist(self, run):
        self.state.save(run)
        prefix = artifact_prefix(run)
        if not run.get("debug"):
            period_runs = [row for row in self.state.list(run["period"]) if not row.get("debug")]
            self.store.put(f"{prefix}/manifest.json", period_detail(run["period"], period_runs))
        self.store.put(f"{prefix}/runs/{run['run_id']}.json", {
            key: value for key, value in run.items() if key not in ("schema", "items")
        } | {"items": [public_item(run, item) for item in run["items"]]})

    def execute_run(self, run):
        for item in run["items"]:
            if self.stop.is_set():
                return
            if run["run_id"] in self.cancel_requested:
                break
            if item["status"] in TERMINAL:
                continue
            upstream = {}
            missing_context = []
            for dependency in item.get("optional_depends_on", []):
                parent = next((parent for parent in run["items"] if parent["topic_id"] == dependency), None)
                if parent and parent["status"] == "succeeded":
                    upstream[dependency] = self.store.get(parent["object_key"])["report"]
                else:
                    missing_context.append(dependency)
            item["missing_optional_context"] = missing_context
            for dependency in item["depends_on"]:
                parent = next(parent for parent in run["items"] if parent["topic_id"] == dependency)
                if parent["status"] != "succeeded":
                    item.update(status="skipped", error="upstream report did not pass validation: " + dependency)
                    break
                upstream[dependency] = self.store.get(parent["object_key"])["report"]
            if item["status"] == "skipped":
                self.persist(run)
                continue
            self.execute_item(run, item, upstream)
            self.persist(run)
            if run["status"] in ("waiting_quota", "control_pending"):
                return
            # Let one sealed edition progress between long research topics.
            self.poll_market()
        if self.stop.is_set():
            return
        if run["run_id"] in self.cancel_requested:
            for item in run["items"]:
                if item["status"] not in TERMINAL:
                    item.update(status="canceled", error="scheduler requested cancellation")
            run["status"] = "canceled"
            run["finished_at"] = now()
            self.persist(run)
            return
        successes = sum(item["status"] == "succeeded" for item in run["items"])
        run["status"] = "succeeded" if successes == len(run["items"]) else "partial" if successes else "failed"
        run["finished_at"] = now()
        self.persist(run)

    def execute_item(self, run, item, upstream):
        if "previous_report" not in item:
            item["previous_report"] = None
            for previous in sorted(self.state.list(), key=lambda value: (value["period"], value["created_at"]), reverse=True):
                if previous.get("debug") or previous["period"] >= run["period"]:
                    continue
                prior = next((value for value in previous["items"] if value["topic_id"] == item["topic_id"] and value["status"] == "succeeded"), None)
                if prior:
                    item["previous_report"] = {"period": previous["period"], "run_id": previous["run_id"],
                                               "report": self.store.get(prior["object_key"])["report"]}
                    break
        prefix = f"{artifact_prefix(run)}/{item['category']}/{item['topic_id']}/{run['run_id']}"
        restart_path = item.get("restart_execution_path")
        if restart_path and Path(restart_path).is_file():
            restart_key = prefix + "/recoveries/" + uuid.uuid4().hex + "/execution.json"
            self.store.put(restart_key, json.loads(Path(restart_path).read_bytes()))
            item.setdefault("restart_execution_keys", []).append(restart_key)
            item.pop("restart_execution_path", None)
        while item["attempts"] < self.settings.max_attempts and not self.stop.is_set() and run["run_id"] not in self.cancel_requested:
            try:
                quota = self.quota.check_for(run)
            except ValueError as error:
                item.update(status="failed", error=str(error))
                return
            item["quota_snapshot"] = quota
            if quota.get("available") is False:
                self.wait_for_quota(run, item, quota)
                return
            run["not_before"] = 0
            run.pop("resume_after", None)
            item.pop("resume_after", None)
            item["attempts"] += 1
            reuse_execution = item.pop("reuse_execution_count", None)
            item["execution_count"] = reuse_execution or item.get("execution_count", 0) + 1
            item.update(status="running", started_at=now(), error=None)
            self.persist(run)
            attempt_prefix = prefix + f"/attempts/{item['execution_count']}"
            evidence = {}
            output = None
            try:
                output, evidence = self.executor.execute(run, item, upstream, item["execution_count"])
                evidence["prior_execution_keys"] = list(dict.fromkeys([*item.get("quota_execution_keys", []), *item.get("repair_execution_keys", []), *item.get("restart_execution_keys", [])]))
                evidence["cumulative_successful_tool_call_count"] = evidence.get("successful_tool_call_count", 0)
                for previous_key in evidence["prior_execution_keys"]:
                    previous_evidence = self.store.get(previous_key)
                    evidence["cumulative_successful_tool_call_count"] += previous_evidence.get("successful_tool_call_count", 0)
                self.store.put(attempt_prefix + "/execution.json", evidence)
                query_file = output.parent / "query.json"
                query_snapshot = json.loads(query_file.read_bytes()) if query_file.is_file() else {
                    "documents": item["prompt_documents"], "schema": run["schema"],
                    "period": run["period"], "start_date": run["start_date"], "end_date": run["end_date"],
                    "upstream_reports": upstream, "previous_report": item.get("previous_report"),
                    "missing_optional_context": item.get("missing_optional_context", [])}
                self.store.put(attempt_prefix + "/prompt.json", query_snapshot)
                if self.stop.is_set() or run["run_id"] in self.cancel_requested:
                    return
                daily = evidence.get("daily_quota_exhausted") or daily_quota_error(evidence.get("result_error", ""))
                if not daily and evidence.get("exit_code", 0) != 0 and ("429" in evidence.get("transcript_tail", "") or "rate limit" in evidence.get("transcript_tail", "").lower()):
                    quota = self.quota.check_for(run)
                    daily = quota.get("available") is False
                if daily:
                    if output.is_file():
                        self.store.put_bytes(attempt_prefix + "/partial_report.json", output.read_bytes(), "application/json")
                        item["partial_report_path"] = str(output)
                    item["attempts"] -= 1
                    item["resume_session_id"] = evidence.get("session_id") or item.get("resume_session_id")
                    item["resume_context_path"] = str(output.parent / "execution.json")
                    item["resume_execution_key"] = attempt_prefix + "/execution.json"
                    item.setdefault("quota_execution_keys", []).append(item["resume_execution_key"])
                    self.wait_for_quota(run, item, quota, reason="provider daily free-model quota was exhausted")
                    return
                if not output.exists():
                    raise ValueError("Hermes did not write report.json")
                if output.stat().st_size > 10_000_000:
                    raise ValueError("report.json exceeds 10MB")
                self.store.put_bytes(attempt_prefix + "/raw_report.json", output.read_bytes(), "application/json")
                if evidence.get("timed_out") or evidence.get("exit_code", 0) != 0:
                    raise ValueError("Hermes execution failed or timed out")
                report = load_report(output)
                result = validate_report(report, run["schema"], run, generated_after=evidence.get("started_at", item["started_at"]),
                                         check_urls=self.settings.verify_source_urls)
                if self.stop.is_set() or run["run_id"] in self.cancel_requested:
                    return
                self.publish_report(run, item, report, result, evidence, execution_key=attempt_prefix + "/execution.json",
                                    prompt_key=attempt_prefix + "/prompt.json", validation_key=attempt_prefix + "/validation.json")
                return
            except Exception as exc:
                if isinstance(exc, ControlPendingError):
                    message = "等待确认上一项 Hermes 执行已停止，后续研究暂未启动"
                    item.update(status="control_pending", error=message, gateway_control=exc.control)
                    run.update(status="control_pending", control_pending={"topic_id": item["topic_id"], **exc.control})
                    self.state.save(run)
                    self.store.put(attempt_prefix + "/control.json", exc.control)
                    evidence_path = exc.control.get("evidence_path")
                    if evidence_path and Path(evidence_path).is_file():
                        self.store.put(attempt_prefix + "/execution.json", json.loads(Path(evidence_path).read_bytes()))
                    return
                if self.stop.is_set() or run["run_id"] in self.cancel_requested:
                    return
                error = str(exc)[:3000]
                item.update(status="queued" if item["attempts"] < self.settings.max_attempts else "failed", error=error)
                item["last_failure"] = {"error": error, "at": now(), "execution_key": attempt_prefix + "/execution.json",
                                        "validation": exc.result if isinstance(exc, ValidationError) else None}
                if output is not None and output.is_file():
                    item["partial_report_path"] = str(output)
                    item["last_failure"]["report_path"] = str(output)
                    item["resume_context_path"] = str(output.parent / "execution.json")
                    if evidence.get("exit_code", 0) == 0 and evidence.get("session_id"):
                        item["resume_session_id"] = evidence["session_id"]
                        item.setdefault("repair_execution_keys", []).append(attempt_prefix + "/execution.json")
                if isinstance(exc, ValidationError):
                    self.store.put(attempt_prefix + "/validation.json", exc.result)
                self.store.put(attempt_prefix + "/failure.json", {"error": error, "at": now(), "attempt": item["attempts"]})
                self.persist(run)
                if item["attempts"] < self.settings.max_attempts:
                    delay = self.settings.retry_seconds * (2 ** (item["attempts"] - 1))
                    if "429" in json.dumps(evidence) or "rate limit" in json.dumps(evidence).lower():
                        delay = max(delay, 120)
                    self.stop.wait(delay)
        if item["status"] != "succeeded" and not self.stop.is_set():
            item["status"] = "failed"

    def publish_report(self, run, item, report, result, evidence, *, execution_key, prompt_key, validation_key, extra_artifacts=None):
        """Common publication path for live completion and verified offline revalidation."""
        prefix = f"{artifact_prefix(run)}/{item['category']}/{item['topic_id']}/{run['run_id']}"
        result["execution_provenance"] = {key: evidence.get(key) for key in (
            "session_id", "model_reported", "tool_call_count", "successful_tool_call_count", "cumulative_successful_tool_call_count", "prior_execution_keys", "tokens")}
        if not (evidence.get("cumulative_successful_tool_call_count") or evidence.get("successful_tool_call_count")):
            result["warnings"].append("No completed successful tool calls were captured in the Hermes execution protocol")
            result["quality_status"] = "data_incomplete"
        artifacts = {"ledger": prefix + "/ledger.json", "calculations": prefix + "/calculations.json",
                     "judgments": prefix + "/judgments.json", "execution": execution_key,
                     "prompt": prompt_key, "validation": validation_key, **(extra_artifacts or {})}
        self.store.put(validation_key, result)
        for name, body in (("ledger", report.get("原始数据台账", [])), ("calculations", report.get("计算结果", [])),
                           ("judgments", {"总体判断": report.get("总体判断"), "六项条件明细": report.get("六项条件明细"),
                                           "机会评估": report.get("机会评估"), "入场观察": report.get("入场观察")})):
            self.store.put(artifacts[name], body)
        envelope = {"run_id": run["run_id"], "topic_id": item["topic_id"], "title": item["title"], "category": item["category"],
                    "period": run["period"], "generated_at": now(), "report": report, "validation": result, "artifacts": artifacts,
                    "prompt_sha256": item["prompt_sha256"], "schema_sha256": run["schema_sha256"], "model_requested": run.get("model", self.settings.model)}
        key = prefix + "/report.json"
        self.store.put(key, envelope)
        summary = report.get("总体判断", {})
        if isinstance(summary, dict):
            summary = summary.get("主要矛盾") or summary.get("周期位置") or json.dumps(summary, ensure_ascii=False)[:500]
        item.update(status="succeeded", object_key=key, summary=str(summary)[:1000], generated_at=envelope["generated_at"],
                    quality_status=result["quality_status"], validation=result, error=None)
        return envelope

    def wait_for_quota(self, run, item, quota, reason="provider daily free-model quota has no remaining requests"):
        resume = next_utc_reset(buffer_seconds=self.settings.quota_reset_buffer_seconds)
        item.update(status="waiting_quota", resume_after=resume.isoformat(timespec="seconds"), error=reason,
                    quota_pauses=item.get("quota_pauses", 0) + 1)
        run.update(status="waiting_quota", not_before=resume.timestamp(), resume_after=item["resume_after"],
                   quota={"topic_id": item["topic_id"], **quota})
        self.state.save(run)

    def heartbeat_loop(self):
        last_heartbeat = 0
        while not self.stop.is_set():
            try:
                self.deliver_callbacks()
                if time.monotonic() - last_heartbeat >= self.settings.heartbeat_seconds:
                    self.send_progress()
                    last_heartbeat = time.monotonic()
            except Exception:
                LOG.exception("callback delivery failed; durable outbox will retry")
            self.stop.wait(2)

    def callback_request(self, cron_id, suffix, payload):
        base = self.settings.cronjob_base_url.rstrip("/")
        response = httpx.post(f"{base}/api/v1/runs/{int(cron_id)}/{suffix}", json=payload, timeout=8, trust_env=False)
        if suffix == "heartbeat" and response.status_code == 409:
            return {"stop_requested": True}
        response.raise_for_status()
        value = response.json()
        if value.get("error") or (suffix == "callback" and not (value.get("updated") or value.get("already_finalized"))):
            raise ValueError("scheduler did not accept callback")
        return value

    def deliver_callbacks(self):
        if not self.settings.cronjob_base_url:
            return
        for row in self.state.callbacks(time.time()):
            run = self.state.get(row["run_id"])
            if run["status"] not in ("succeeded", "partial", "failed", "canceled"):
                continue
            succeeded = run["status"] == "succeeded"
            payload = {"result": "success" if succeeded else "failed", "code": 200,
                       "body": json.dumps({"research_run_id": run["run_id"], "period": run["period"], "status": run["status"]}),
                       "error_message": "" if succeeded else "research run has failed or skipped reports; inspect research run " + run["run_id"]}
            if run["status"] == "canceled" and row["exec_type"] == "LONGRUN":
                payload["result"] = "canceled"
            try:
                self.callback_request(row["cron_id"], "callback", payload)
                self.state.callback_result(row["cron_id"], delivered=True)
            except (ValueError, httpx.HTTPError) as exc:
                if self.callback_already_recorded(row["cron_id"], payload):
                    self.state.callback_result(row["cron_id"], delivered=True)
                    continue
                delay = min(300, 2 ** min(row["attempts"] + 1, 8))
                self.state.callback_result(row["cron_id"], next_attempt=time.time() + delay, error=str(exc)[:300])

    def callback_already_recorded(self, cron_id, payload):
        """A lost ASYNC callback ACK is reconciled only against matching terminal evidence."""
        try:
            response = httpx.get(f"{self.settings.cronjob_base_url.rstrip('/')}/api/v1/runs/{int(cron_id)}", timeout=8, trust_env=False)
            response.raise_for_status()
            value = response.json()
            if value.get("id") != int(cron_id) or not value.get("end_time"):
                return False
            if payload["result"] == "success" and value.get("status") == "SUCCESS":
                expected, recorded = json.loads(payload["body"]), json.loads(value.get("response_body") or "{}")
                return recorded.get("research_run_id") == expected.get("research_run_id") and recorded.get("period") == expected.get("period")
            if payload["result"] == "failed" and value.get("status") in ("FAILED", "CALLBACK_FAILED"):
                return value.get("error_message") == payload["error_message"]
            return payload["result"] == "canceled" and value.get("status") == "CANCELED"
        except (ValueError, TypeError, httpx.HTTPError):
            return False

    def send_progress(self):
        if not self.settings.cronjob_base_url:
            return
        for row in self.state.callbacks():
            run = self.state.get(row["run_id"])
            if run["status"] in ("succeeded", "partial", "failed", "canceled"):
                continue
            current = sum(item["status"] in TERMINAL for item in run["items"])
            payload = {"current": current, "total": len(run["items"]), "message": "Hermes research " + run["period"]}
            try:
                self.callback_request(row["cron_id"], "progress", payload)
            except (ValueError, httpx.HTTPError):
                LOG.warning("scheduler progress delivery failed for run %s", row["cron_id"])
            if row["exec_type"] == "LONGRUN":
                try:
                    response = self.callback_request(row["cron_id"], "heartbeat", {"snapshot": payload, "message": payload["message"]})
                    if response.get("stop_requested"):
                        self.cancel_requested.add(run["run_id"])
                        if run["status"] == "running":
                            self.executor.terminate()
                except (ValueError, httpx.HTTPError):
                    LOG.warning("scheduler heartbeat delivery failed for run %s", row["cron_id"])
