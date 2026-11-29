"""Run and inspect a manual research attempt using the scheduler's engine."""
import json
from pathlib import Path
from uuid import UUID

from fastapi import Depends, HTTPException
from pydantic import Field

from hermes_research.engine import public_item
from hermes_research.executor import redact
from telemetry import tool_observation
from workbench import StrictModel

ACTIVE = {"queued", "running", "waiting_quota", "control_pending"}


class DebugRequest(StrictModel):
    period: str | None = Field(default=None, pattern=r"^\d{4}-W\d{2}$")
    topic_id: str = Field(min_length=1, max_length=100)
    connection_id: UUID | None = None


def summary(run):
    return {field: run.get(field) for field in ("run_id", "period", "status", "model", "created_at",
                                               "updated_at", "resume_after")} | {
        "items": [public_item(run, item) for item in run["items"]]
    }


def trace(path, key):
    if not path.is_file():
        return []
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 128_000))
        rows = stream.read(128_000).splitlines()
    events = []
    for row in rows:
        try:
            event = json.loads(row)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        item = {"type": kind, "timestamp": event.get("timestamp")}
        if kind == "phase":
            item.update(phase=event.get("phase"), duration_ms=event.get("duration_ms"),
                        tokens=event.get("usage"), breakdown=event.get("breakdown"),
                        compression=event.get("compression"))
        elif kind in {"tool_use", "tool_result"}:
            item.update(tool_observation(event, key), failed=bool(event.get("is_error")), duration_ms=event.get("duration_ms"))
        elif kind == "result":
            item.update(error=redact(str(event.get("error") or ""), key)[:1600], tokens=event.get("tokens"))
        elif kind == "usage":
            item["tokens"] = event.get("tokens")
        else:
            continue
        events.append(item)
    return events[-100:]


def install_routes(app, research, resolve):
    guard = [Depends(app.state.authorize_operator)]

    def engine():
        return research.state.engine

    def get_run(run_id):
        run = engine().state.get(run_id.hex)
        if not run or not run.get("debug"):
            raise HTTPException(404, "DEBUG_RUN_NOT_FOUND")
        return run

    @app.get("/research-debug", dependencies=guard)
    def index():
        active = engine()
        manifest = active.store.get(active.settings.manifest_key)
        topics = [{"id": item["id"], "title": item["title"]} for item in manifest["topics"] if item.get("enabled", True)]
        history = [summary(run) for run in active.state.list() if run.get("debug")][:20]
        return {"topics": topics, "runs": history}

    @app.post("/research-debug", dependencies=guard, status_code=202)
    def submit(payload: DebugRequest):
        try:
            active = engine()
            expected = {"id": str(payload.connection_id)} if payload.connection_id else None
            connection = resolve(expected)
            run, _ = active.enqueue({"period": payload.period, "topic_ids": [payload.topic_id]},
                                    debug=True, connection=connection)
        except (ValueError, KeyError) as error:
            raise HTTPException(422, str(error)) from None
        return summary(run)

    @app.get("/research-debug/{run_id}", dependencies=guard)
    def detail(run_id: UUID):
        run = get_run(run_id)
        active = engine()
        result = summary(run)
        try:
            key = resolve(run.get("connection")).get("api_key")
        except ValueError:
            key = None
        for item, published in zip(run["items"], result["items"]):
            attempt = item.get("execution_count")
            if attempt:
                folder = Path(active.settings.workspace) / run_id.hex / item["topic_id"] / f"attempt-{attempt}"
                published["trace"] = trace(folder / "session.log", key)
        return result

    @app.get("/research-debug/{run_id}/report/{topic_id}", dependencies=guard)
    def report(run_id: UUID, topic_id: str):
        run = get_run(run_id)
        item = next((value for value in run["items"] if value["topic_id"] == topic_id), None)
        if not item or item["status"] != "succeeded":
            raise HTTPException(404, "DEBUG_REPORT_NOT_READY")
        return engine().store.get(item["object_key"])

    @app.post("/research-debug/{run_id}/cancel", dependencies=guard)
    def cancel(run_id: UUID):
        active = engine()
        with active.state.lock:
            run = get_run(run_id)
            if run["status"] not in ACTIVE:
                raise HTTPException(409, "DEBUG_FINISHED")
            if run["status"] == "running":
                active.cancel_requested.add(run_id.hex)
                active.executor.cancel(run_id.hex)
            elif run["status"] in {"queued", "waiting_quota"}:
                run["status"] = "canceled"
                for item in run["items"]:
                    if item["status"] in ACTIVE:
                        item.update(status="canceled", error="手动停止")
                active.state.save(run)
            else:
                raise HTTPException(409, "DEBUG_CONTROL_PENDING")
        return {"accepted": True}
