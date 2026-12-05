"""Durable Leto conversations and browser streaming for native Hermes turns."""
import asyncio
import json
import shutil
import time
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import Field

from workbench import RUN_ID, RunInput, StrictModel, TERMINAL, read_json, write_json


class NewConversation(StrictModel):
    title: str = Field(default="新会话", min_length=1, max_length=120)
    connection_id: UUID | None = None


class RenameConversation(StrictModel):
    title: str = Field(min_length=1, max_length=120)


class Turn(StrictModel):
    prompt: str = Field(min_length=1, max_length=40_000)
    thinking: str | None = Field(default=None, pattern=r"^(default|on|off)$")


def install_routes(app, workbench, authorize, project_operator, visible_run):
    directory = workbench.root / "conversations"
    directory.mkdir(mode=0o700, exist_ok=True)
    guard = [Depends(authorize)]

    def conversation_path(conversation_id: str, request: Request) -> Path:
        if not RUN_ID.fullmatch(conversation_id):
            raise HTTPException(404, "CONVERSATION_NOT_FOUND")
        path = directory / conversation_id
        if not (path / "conversation.json").is_file():
            raise HTTPException(404, "CONVERSATION_NOT_FOUND")
        if read_json(path / "conversation.json").get("project_exec") and not project_operator(request):
            raise HTTPException(404, "CONVERSATION_NOT_FOUND")
        return path

    def runs_by_conversation() -> dict:
        groups = {}
        for run_dir in workbench.run_directories():
            run = read_json(run_dir / "run.json")
            if key := run.get("conversation_id"):
                groups.setdefault(key, []).append(run)
        return groups

    def summary(record, runs):
        last = max(runs, key=lambda row: row["created_at"], default=None)
        return {**record, "updated_at": last["created_at"] if last else record["created_at"],
                "turn_count": len(runs), "active_run": last["id"] if last and last["status"] == "running" else None}

    @app.get("/conversations", dependencies=guard)
    async def list_conversations(request: Request):
        groups = runs_by_conversation()
        records = [
            summary(read_json(path / "conversation.json"), groups.get(path.name, []))
            for path in directory.iterdir() if RUN_ID.fullmatch(path.name) and (path / "conversation.json").is_file()
        ]
        private = project_operator(request)
        return sorted((row for row in records if bool(row.get("project_exec")) == private),
                      key=lambda item: item["updated_at"], reverse=True)

    @app.post("/conversations", status_code=201, dependencies=guard)
    async def create_conversation(payload: NewConversation, request: Request):
        connection = workbench.get_connection(workbench.settings(), payload.connection_id)
        if connection.mode != "hermes":
            raise HTTPException(422, "CONVERSATION_REQUIRES_HERMES")
        conversation_id = uuid4().hex
        folder = directory / conversation_id
        folder.mkdir(mode=0o700)
        record = {"id": conversation_id, "title": payload.title, "created_at": time.time(),
                  "connection_id": str(connection.id), "connection": connection.name, "model": connection.model,
                  "base_url": connection.base_url}
        if project_operator(request):
            record["project_exec"] = True
        write_json(folder / "conversation.json", record)
        return summary(record, [])

    @app.get("/conversations/{conversation_id}", dependencies=guard)
    async def get_conversation(conversation_id: str, request: Request):
        folder = conversation_path(conversation_id, request)
        record = read_json(folder / "conversation.json")
        runs = sorted(runs_by_conversation().get(conversation_id, []), key=lambda row: row["created_at"])
        return {**summary(record, runs), "turns": [workbench.detail(run["id"]) for run in runs]}

    @app.patch("/conversations/{conversation_id}", dependencies=guard)
    async def rename_conversation(conversation_id: str, payload: RenameConversation, request: Request):
        path = conversation_path(conversation_id, request) / "conversation.json"
        record = read_json(path)
        record["title"] = payload.title
        write_json(path, record)
        return record

    @app.delete("/conversations/{conversation_id}", dependencies=guard)
    async def delete_conversation(conversation_id: str, request: Request):
        folder = conversation_path(conversation_id, request)
        records = runs_by_conversation().get(conversation_id, [])
        if any(run["status"] not in TERMINAL or run["id"] in workbench.archiving for run in records):
            raise HTTPException(409, "RUN_ACTIVE")
        # Move the index out of the visible collection before removing its owned data.
        removed = directory / (".deleted-" + conversation_id)
        folder.rename(removed)
        for run in records:
            shutil.rmtree(workbench.workspace(run["id"]), ignore_errors=True)
            shutil.rmtree(workbench.directory / run["id"])
        shutil.rmtree(removed)
        return {"deleted": True}

    @app.post("/conversations/{conversation_id}/turns", status_code=202, dependencies=guard)
    async def send_turn(conversation_id: str, payload: Turn, request: Request):
        folder = conversation_path(conversation_id, request)
        record = read_json(folder / "conversation.json")
        connection = workbench.get_connection(workbench.settings(), UUID(record["connection_id"]))
        if (connection.model, connection.base_url, connection.mode) != (record["model"], record["base_url"], "hermes"):
            raise HTTPException(409, "CONVERSATION_CONNECTION_CHANGED")
        run = workbench.submit(RunInput(prompt=payload.prompt, connection_id=connection.id),
                               conversation=folder, thinking=payload.thinking,
                               project_exec=bool(record.get("project_exec")) and project_operator(request))
        if record["title"] == "新会话":
            record["title"] = payload.prompt.splitlines()[0][:60]
            write_json(folder / "conversation.json", record)
        return run

    @app.get("/runs/{run_id}/stream", dependencies=guard)
    async def stream_run(run_id: str, request: Request):
        visible_run(run_id, request)

        async def events():
            while not await request.is_disconnected():
                changed = workbench.run_updates(run_id)
                current = workbench.detail(run_id)
                yield "data: " + json.dumps(current, ensure_ascii=True) + "\n\n"
                if current["status"] in TERMINAL:
                    break
                try:
                    await asyncio.wait_for(changed.wait(), 12)
                except TimeoutError:
                    yield ": keep-alive\n\n"

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache, no-transform"})
