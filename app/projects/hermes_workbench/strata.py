"""Restricted start and stop commands for the RustingStrata model host."""
from pathlib import Path
import time
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import Depends, HTTPException
from pydantic import Field

from workbench import StrictModel, read_json, write_json

MODEL_FILE = r"^[\w.-][\w .()+-]{0,190}\.gguf$"
DEFAULT_MODEL = "Qwen3.6-35B-A3B-UD-Q2_K_XL.gguf"
OFFLINE_SECONDS = 22
COMMAND_TIMEOUT = 300


class LaunchSettings(StrictModel):
    revision: int = Field(default=0, ge=0)
    model: str = Field(default=DEFAULT_MODEL, pattern=MODEL_FILE)
    gpu: bool = True
    port: int = Field(default=8080, ge=1024, le=65535)
    ctx: int = Field(default=20000, ge=2048, le=1048576)
    parallel: int = Field(default=1, ge=1, le=32)
    kv: Literal["default", "q8"] = "default"


class Control(StrictModel):
    action: Literal["start", "stop", "restart"]
    take_over: bool = False


class Result(StrictModel):
    id: UUID
    code: Literal["STARTED", "STOPPED", "FAILED_TO_START", "MODEL_MISSING", "PORT_IN_USE",
                  "ALREADY_RUNNING", "EXTERNAL_PROCESS", "STOP_FAILED", "MULTIPLE_PROCESSES", "INVALID_COMMAND", "MODEL_BUSY", "ROLLED_BACK"]


class WorkerState(StrictModel):
    worker_id: UUID
    state: Literal["stopped", "starting", "running", "external", "multiple"]
    pid: int | None = Field(default=None, ge=1)
    files: list[str] = Field(default_factory=list, max_length=200)
    active_settings: LaunchSettings | None = None
    result: Result | None = None


class Strata:
    def __init__(self, path: Path):
        self.path = path
        self.worker: WorkerState | None = None
        self.seen = 0.0
        self.pending: dict | None = None
        self.last_result: dict | None = None

    def settings(self) -> LaunchSettings:
        return LaunchSettings.model_validate(read_json(self.path)) if self.path.exists() else LaunchSettings()

    def online(self) -> bool:
        return bool(self.worker and time.monotonic() - self.seen < OFFLINE_SECONDS)

    def reconcile(self) -> None:
        if self.pending and time.monotonic() - self.pending["queued_at"] >= COMMAND_TIMEOUT:
            self.last_result = {"id": self.pending["id"], "code": "CONTROL_TIMEOUT"}
            self.pending = None

    def public(self) -> dict:
        self.reconcile()
        online = self.online()
        worker = self.worker
        return {"host": "192.168.31.170", "directory": r"D:\Softwares\rustingstrata",
                "online": online, "state": worker.state if online else "offline",
                "pid": worker.pid if online else None, "files": worker.files if online else [],
                "settings": self.settings(), "active_settings": worker.active_settings if online else None,
                "pending": self.pending["action"] if self.pending else None, "result": self.last_result}

    def enqueue(self, payload: Control) -> dict:
        self.reconcile()
        if self.pending or not self.online():
            raise HTTPException(409, "STRATA_BUSY" if self.pending else "STRATA_OFFLINE")
        state = self.worker.state
        if state == "multiple":
            raise HTTPException(409, "MULTIPLE_PROCESSES")
        if state == "external" and (payload.action == "start" or not payload.take_over):
            raise HTTPException(409, "EXTERNAL_PROCESS")
        self.pending = {"id": str(uuid4()), "worker": str(self.worker.worker_id), "action": payload.action,
                        "take_over": payload.take_over, "settings": self.settings().model_dump(mode="json"),
                        "queued_at": time.monotonic()}
        self.last_result = None
        return self.public()

    def sync(self, report: WorkerState) -> dict:
        previous = self.worker
        self.reconcile()
        if previous and self.online() and previous.worker_id != report.worker_id:
            raise HTTPException(409, "WORKER_ALREADY_CONNECTED")
        self.worker, self.seen = report, time.monotonic()
        pending = self.pending
        if pending and pending["worker"] != str(report.worker_id):
            self.last_result = {"id": pending["id"], "code": "WORKER_RESTARTED"}
            self.pending = None
        elif pending and report.result and str(report.result.id) == pending["id"]:
            self.last_result = report.result.model_dump(mode="json")
            self.pending = None
        return {"command": ({name: self.pending[name] for name in ("id", "action", "take_over", "settings")}
                            if self.pending else None)}


def install_routes(app, workbench, authorize, worker_authorize):
    strata = Strata(workbench.root / "rustingstrata.json")

    @app.get("/strata", dependencies=[Depends(authorize)])
    async def status():
        return strata.public()

    @app.put("/strata", dependencies=[Depends(authorize)])
    async def settings(payload: LaunchSettings):
        if payload.revision != strata.settings().revision:
            raise HTTPException(409, "SETTINGS_CHANGED")
        payload.revision += 1
        write_json(strata.path, payload.model_dump(mode="json"))
        return strata.public()

    @app.get("/strata/model", dependencies=[Depends(authorize)])
    async def model():
        state = strata.public()
        active = state["active_settings"] or state["settings"]
        url = f"http://192.168.31.170:{active.port}/v1"
        try:
            async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
                response = await client.get(url + "/models")
                response.raise_for_status()
                models = response.json()["data"]
                expected = active.model.removesuffix(".gguf")
                model_id = next((entry["id"] for entry in models if entry.get("id") == expected), None)
                if not model_id:
                    raise HTTPException(409, "STRATA_MODEL_MISMATCH")
                return {"base_url": url, "model": model_id,
                        "context_length": active.ctx if state["active_settings"] else None}
        except httpx.HTTPStatusError as exc:
            raise HTTPException(409, "MODEL_ENDPOINT_FORBIDDEN" if exc.response.status_code == 403 else "STRATA_UNAVAILABLE") from None
        except (ValueError, KeyError, TypeError, httpx.HTTPError):
            raise HTTPException(409, "STRATA_UNAVAILABLE") from None

    @app.post("/strata/control", status_code=202, dependencies=[Depends(authorize)])
    async def control(payload: Control):
        if workbench.active:
            raise HTTPException(409, "AGENT_BUSY")
        return strata.enqueue(payload)

    @app.post("/strata/worker/sync", dependencies=[Depends(worker_authorize)])
    async def sync(report: WorkerState):
        return strata.sync(report)
