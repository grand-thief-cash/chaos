from __future__ import annotations

from contextlib import asynccontextmanager
import hmac
import json
from hashlib import sha256
import logging

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

from . import __version__
from .config import Settings
from .engine import Engine, period_detail, public_item
from .storage import ObjectStore, identifier, encode


def create_app(settings=None, store=None, executor=None, *, start_worker=True):
    settings = settings or Settings.load()

    @asynccontextmanager
    async def lifespan(app):
        active_store = store or ObjectStore(settings.minio)
        active_store.ready()
        engine = Engine(settings, active_store, executor)
        app.state.engine = engine
        if start_worker:
            engine.start()
        try:
            yield
        finally:
            engine.close()

    app = FastAPI(title="Chaos Hermes Research", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    if settings.allowed_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_methods=["GET"], allow_headers=["Content-Type"])

    def engine(request):
        return request.app.state.engine

    def authorize(authorization):
        expected = "Bearer " + settings.api_token
        if not settings.api_token or not authorization or not hmac.compare_digest(authorization, expected):
            raise HTTPException(401, "valid internal bearer token required")

    @app.get("/health/ready")
    def ready(request: Request):
        active = engine(request)
        try:
            active.store.ready()
            if start_worker and (not active.worker or not active.worker.is_alive()):
                raise RuntimeError("research worker is not running")
            try:
                model = settings.current_model()
            except ValueError:
                model = None
            info = {"status": "ready", "version": __version__, "model": model,
                    "needs_attention": active.state.has_control_pending()}
            if active.market:
                info["us_research"] = active.market.status
                info["needs_attention"] |= active.market.status["state"] in ("error", "retry", "degraded")
            return info
        except Exception:
            raise HTTPException(503, "research storage or worker is unavailable")

    @app.post("/internal/api/v1/research/runs", status_code=202)
    def enqueue(payload: dict, request: Request, authorization: str | None = Header(default=None)):
        authorize(authorization)
        meta = payload.get("meta")
        body = payload.get("body") if "meta" in payload else payload
        if body is None:
            body = {}
        if not isinstance(body, dict) or (meta is not None and not isinstance(meta, dict)):
            raise HTTPException(400, "request body and scheduler meta must be objects")
        try:
            run, created = engine(request).enqueue(body, meta)
            return {"data": {"run_id": run["run_id"], "period": run["period"], "status": run["status"], "created": created}}
        except (ValueError, KeyError) as exc:
            raise HTTPException(400, str(exc))

    @app.get("/api/v1/research/periods")
    def periods(request: Request):
        grouped = {}
        for run in engine(request).state.list():
            if not run.get("debug"):
                grouped.setdefault(run["period"], []).append(run)
        items = []
        for period, values in sorted(grouped.items(), reverse=True):
            summary = period_detail(period, values)
            summary.pop("reports")
            items.append(summary)
        return {"data": {"items": items, "total": len(items)}}

    @app.get("/api/v1/research/periods/{period}")
    def period(period: str, request: Request):
        values = [row for row in engine(request).state.list(period) if not row.get("debug")]
        if not values:
            raise HTTPException(404, "research period not found")
        return {"data": period_detail(period, values)}

    @app.get("/api/v1/research/reports/{run_id}/{topic_id}")
    def report(run_id: str, topic_id: str, request: Request):
        active = engine(request)
        run = active.state.get(run_id)
        item = next((item for item in (run or {}).get("items", []) if item["topic_id"] == topic_id), None)
        if not item or run.get("debug") or item["status"] != "succeeded":
            raise HTTPException(404, "validated research report not found")
        return {"data": active.store.get(item["object_key"])}

    @app.get("/api/v1/research/reports/{run_id}/{topic_id}/prompt")
    def report_prompt(run_id: str, topic_id: str, request: Request):
        active = engine(request)
        run = active.state.get(run_id)
        item = next((item for item in (run or {}).get("items", []) if item["topic_id"] == topic_id), None)
        if not item or run.get("debug") or item["status"] != "succeeded":
            raise HTTPException(404, "validated research prompt not found")
        envelope = active.store.get(item["object_key"])
        prompt_key = envelope.get("artifacts", {}).get("prompt")
        if not isinstance(prompt_key, str) or not prompt_key.startswith("agent_research/research_report/"):
            raise HTTPException(404, "archived execution prompt not found")
        raw = active.store.get_bytes(prompt_key)
        query = json.loads(raw)
        documents = query.get("分层提示文件", query.get("documents", []))
        if sha256(encode(documents)).hexdigest() != envelope["prompt_sha256"]:
            raise HTTPException(409, "archived layered prompt checksum mismatch")
        return {"data": {"run_id": run_id, "source_run_id": envelope["run_id"], "topic_id": topic_id,
                         "period": run["period"], "prompt_key": prompt_key,
                         "prompt_sha256": envelope["prompt_sha256"], "schema_sha256": envelope["schema_sha256"],
                         "query_sha256": sha256(raw).hexdigest(), "query": query,
                         "document_hash_scope": "canonical-json",
                         "documents": [{**row, "sha256": sha256(encode(row["document"])).hexdigest()} for row in documents]}}

    @app.get("/internal/api/v1/research/runs/{run_id}")
    def run_status(run_id: str, request: Request, authorization: str | None = Header(default=None)):
        authorize(authorization)
        run = engine(request).state.get(run_id)
        if not run:
            raise HTTPException(404, "research run not found")
        value = {key: run[key] for key in ("run_id", "period", "start_date", "end_date", "status", "created_at", "updated_at")}
        value["resume_after"] = run.get("resume_after")
        value["quota"] = run.get("quota")
        value["control_pending"] = run.get("control_pending")
        value["items"] = [public_item(run, item) for item in run["items"]]
        value["callback_pending"] = sum(row["run_id"] == run_id for row in engine(request).state.callbacks())
        return {"data": value}

    return app


app = create_app()
