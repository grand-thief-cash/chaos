"""Leto's isolated, single-operator Hermes workbench."""
from __future__ import annotations

import asyncio
import fcntl
import json
import os
import re
import shutil
import signal
import tempfile
import threading
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid4

from artifact_storage import OUTPUT_INSTRUCTION, RunArtifacts
from telemetry import tool_observation

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TERMINAL = {"succeeded", "failed", "cancelled", "interrupted"}
MAX_OUTPUT = 128 * 1024
ARTIFACTS = {"answer.md": "text/markdown", "prompt.txt": "text/plain"}
RUN_ID = re.compile(r"[0-9a-f]{32}")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Connection(StrictModel):
    id: UUID
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(max_length=512)
    model: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$")
    provider: Literal["custom", "openrouter"] = "custom"
    mode: Literal["hermes", "direct"] = "hermes"
    thinking: Literal["default", "on", "off"] = "default"
    temperature: float | None = Field(default=None, ge=0, le=2)
    context_length: int | None = Field(default=None, ge=2048, le=4_000_000)
    api_key: str | None = Field(default=None, max_length=1024)

    @field_validator("base_url")
    @classmethod
    def endpoint(cls, value: str) -> str:
        url = urlsplit(value)
        if (url.scheme not in {"http", "https"} or not url.hostname or
                url.username or url.password or url.query or url.fragment or
                "\\" in value or any(character.isspace() for character in value)):
            raise ValueError("invalid endpoint")
        if url.port == 0:
            raise ValueError("invalid endpoint port")
        return value.rstrip("/")

    @model_validator(mode="before")
    @classmethod
    def infer_provider(cls, value):
        if isinstance(value, dict) and "provider" not in value and isinstance(value.get("base_url"), str):
            if urlsplit(value["base_url"]).hostname == "openrouter.ai":
                return {**value, "provider": "openrouter"}
        return value

    @model_validator(mode="after")
    def validate_provider_endpoint(self):
        if self.provider == "openrouter" and self.base_url != "https://openrouter.ai/api/v1":
            raise ValueError("OpenRouter requires https://openrouter.ai/api/v1")
        return self

    @field_validator("api_key")
    @classmethod
    def header_value(cls, value: str | None) -> str | None:
        if value and any(not 33 <= ord(character) <= 126 for character in value):
            raise ValueError("invalid API key")
        return value


class Settings(StrictModel):
    revision: int = Field(ge=0)
    connections: list[Connection] = Field(max_length=20)
    default_connection: UUID | None
    research_connection: UUID | None = None
    timeout_seconds: int = Field(ge=30, le=14400)
    max_turns: int = Field(ge=1, le=100)
    reasoning: Literal["default", "none", "low", "medium", "high"]
    planning_tool: bool
    system_prompt: str = Field(default="", max_length=8000)
    max_output_tokens: int | None = Field(default=None, ge=64, le=32768)
    retention_days: int = Field(ge=1, le=90)


class RunInput(StrictModel):
    prompt: str = Field(min_length=1, max_length=40_000)
    connection_id: UUID | None = None


def write_text(path: Path, value: str) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def write_json(path: Path, value: dict) -> None:
    write_text(path, json.dumps(value, ensure_ascii=False))


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def config_for(connection: Connection, settings: Settings, *, capabilities: dict | None = None) -> dict:
    model = {"default": connection.model, "provider": connection.provider, "base_url": connection.base_url,
             "api_mode": "chat_completions"}
    if connection.context_length:
        model["context_length"] = connection.context_length
    toolsets = ["todo"] if settings.planning_tool else ["bot_room"]
    shared = {}
    if capabilities:
        toolsets.extend(capabilities["toolsets"])
        shared.update({key: capabilities[key] for key in ("web", "terminal", "approvals", "command_allowlist")
                       if key in capabilities})
    return {
        "_config_version": 51,
        "model": model,
        "agent": {"max_turns": settings.max_turns},
        "workbench": {"system_prompt": settings.system_prompt, "max_output_tokens": settings.max_output_tokens,
                      "thinking": connection.thinking, "temperature": connection.temperature},
        "toolsets": toolsets,
        "fallback_providers": [],
        "memory": {"memory_enabled": False, "user_profile_enabled": False},
        "approvals": {"single_query_mode": "deny"},
        **shared,
    }


def mask_key(text: str, api_key: str | None, *, complete=False) -> str:
    if not api_key:
        return text
    clean = text.replace(api_key, "[已隐藏]")
    if not complete:
        for length in range(min(len(api_key) - 1, len(clean)), 0, -1):
            if clean.endswith(api_key[:length]):
                return clean[:-length]
    return clean


PHASES = {"setup", "agent_init", "preflight", "model_request", "model_returned", "model_error", "saving",
          "mcp_discovery", "compression_started", "compression_finished", "compression_error"}
TOKEN_FIELDS = ("input", "output", "reasoning", "cache_read", "cache_write")


def nonnegative(value):
    return value if type(value) is int and value >= 0 else None


def token_counts(value):
    if not isinstance(value, dict):
        return {}
    return {name: value[name] for name in TOKEN_FIELDS if nonnegative(value.get(name)) is not None}


class Workbench:
    def __init__(self, root: Path, executable: str = "hermes-python", *, warm: bool = False,
                 capabilities: Path | None = None, research_projection: Path | None = None,
                 artifacts: RunArtifacts | None = None, workspace_root: Path | None = None,
                 project_socket: Path | None = None):
        self.root = root
        self.profile = root / "hermes-profile"
        self.profile.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.updated: dict[str, asyncio.Event] = {}
        self.editing_profile = False
        self.execution_gate = threading.Lock()
        self.directory = root / "runs"
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.config = root / "settings.json"
        self.executable = executable
        self.capabilities = capabilities
        self.research_projection = research_projection
        self.artifacts = artifacts
        self.project_socket = project_socket
        self.workspace_root = workspace_root or Path(tempfile.gettempdir())
        self.archiving: set[str] = set()
        self.active: str | None = None
        self.job: asyncio.Task | None = None
        self.cancelled = False
        self.direct_in_flight = False
        self.live_output = ""
        self.warm_enabled = warm
        self.spare: asyncio.Task | None = None
        self.process: asyncio.subprocess.Process | None = None

    def settings(self) -> Settings:
        if self.config.exists():
            return Settings.model_validate(read_json(self.config))
        return Settings(revision=0, connections=[], default_connection=None, timeout_seconds=180,
                        max_turns=8, reasoning="default", planning_tool=False, retention_days=7)

    def public_settings(self) -> dict:
        settings = self.settings()
        response = settings.model_dump(mode="json", exclude={"connections"})
        response["connections"] = [
            {**connection.model_dump(mode="json", exclude={"api_key"}), "has_key": bool(connection.api_key)}
            for connection in settings.connections
        ]
        return response

    def save_settings(self, proposed: Settings) -> dict:
        current = self.settings()
        if current.revision != proposed.revision:
            raise HTTPException(409, "SETTINGS_CHANGED")
        recipients = {connection.id: connection for connection in proposed.connections}
        if len(recipients) != len(proposed.connections):
            raise HTTPException(422, "DUPLICATE_CONNECTION")
        if recipients and proposed.default_connection not in recipients:
            raise HTTPException(422, "DEFAULT_CONNECTION_REQUIRED")
        if not recipients and proposed.default_connection:
            raise HTTPException(422, "INVALID_DEFAULT_CONNECTION")
        old = {connection.id: connection for connection in current.connections}
        for connection in proposed.connections:
            if connection.mode == "hermes" and connection.context_length is not None and connection.context_length < 64000:
                raise HTTPException(422, "HERMES_CONTEXT_TOO_SHORT")
            previous = old.get(connection.id)
            if connection.api_key is None and previous:
                if (connection.base_url, connection.provider) != (previous.base_url, previous.provider) and previous.api_key:
                    raise HTTPException(422, "REENTER_KEY_FOR_NEW_ENDPOINT")
                connection.api_key = previous.api_key
        if proposed.research_connection is not None:
            selected = recipients.get(proposed.research_connection)
            if selected is None or selected.mode != "hermes":
                raise HTTPException(422, "RESEARCH_CONNECTION_REQUIRES_HERMES")
            if selected.provider == "openrouter" and not selected.api_key:
                raise HTTPException(422, "RESEARCH_OPENROUTER_KEY_REQUIRED")
        proposed.revision += 1
        write_json(self.config, proposed.model_dump(mode="json"))
        try:
            self.export_research_connection(proposed)
        except OSError:
            write_json(self.config, current.model_dump(mode="json"))
            raise HTTPException(503, "RESEARCH_SETTINGS_UNAVAILABLE")
        return self.public_settings()

    def export_research_connection(self, settings: Settings) -> None:
        target = self.research_projection
        if target is None:
            return
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        chosen = next((item for item in settings.connections if item.id == settings.research_connection), None)
        value = chosen.model_dump(mode="json") if chosen else {}
        write_json(target, value)

    def get_connection(self, settings: Settings, connection_id: UUID | None) -> Connection:
        for connection in settings.connections:
            if connection.id == (connection_id or settings.default_connection):
                return connection
        raise HTTPException(422, "CONNECTION_REQUIRED")

    def run_dir(self, run_id: str) -> Path:
        if not RUN_ID.fullmatch(run_id):
            raise HTTPException(404, "RUN_NOT_FOUND")
        directory = self.directory / run_id
        if not (directory / "run.json").is_file():
            raise HTTPException(404, "RUN_NOT_FOUND")
        return directory

    def run_directories(self):
        return (path for path in self.directory.iterdir()
                if RUN_ID.fullmatch(path.name) and (path / "run.json").is_file())

    def recover(self) -> None:
        for directory in self.run_directories():
            record = read_json(directory / "run.json")
            if record["status"] not in TERMINAL:
                self.settle(directory, record, "interrupted", "SERVICE_RESTARTED")

    def run_updates(self, run_id: str) -> asyncio.Event:
        if run_id != self.active:
            signal = asyncio.Event()
            signal.set()
            return signal
        return self.updated.setdefault(run_id, asyncio.Event())

    def publish(self, run_id: str) -> None:
        if signal := self.updated.pop(run_id, None):
            signal.set()

    def list(self) -> list:
        records = [read_json(directory / "run.json") for directory in self.run_directories()]
        return sorted((run for run in records if not run.get("conversation_id")), key=lambda record: record["created_at"], reverse=True)[:100]

    def workspace(self, run_id: str) -> Path:
        return self.workspace_root / f"leto-turn-{run_id}"

    async def archive(self, directory: Path, record: dict) -> None:
        if self.artifacts is None:
            return
        run_id = record["id"]
        self.archiving.add(run_id)
        try:
            items, error = await asyncio.to_thread(
                self.artifacts.publish, run_id, self.workspace(run_id) / "output",
                record.get("published_artifacts", []),
            )
            record["published_artifacts"] = items
            record["artifact_error"] = error
            write_json(directory / "run.json", record)
        finally:
            self.archiving.discard(run_id)

    def detail(self, run_id: str) -> dict:
        directory = self.run_dir(run_id)
        record = read_json(directory / "run.json")
        answer = directory / "answer.md"
        if run_id == self.active and record["status"] not in TERMINAL and record.get("mode") == "hermes":
            record["output"] = self.live_output
        else:
            record["output"] = answer.read_text(encoding="utf-8") if answer.exists() else ""
        published = record.pop("published_artifacts", [])
        record["artifacts"] = published + [
            {"name": name, "bytes": (directory / name).stat().st_size}
            for name in ARTIFACTS if (directory / name).is_file()
            and all(item["name"] != name for item in published)
        ]
        return record

    def storage(self) -> list:
        records = []
        for directory in self.run_directories():
            record = read_json(directory / "run.json")
            scratch = directory / "scratch"
            workspace = self.workspace(record["id"])
            record["scratch_bytes"] = sum(
                path.stat().st_size
                for folder in (scratch, workspace)
                for path in folder.rglob("*")
                if not path.is_symlink() and path.is_file()
            )
            record["prompt_present"] = (directory / "prompt.txt").is_file()
            records.append(record)
        return sorted(records, key=lambda record: record["created_at"], reverse=True)[:100]

    def cleanup(self, directory: Path, record: dict) -> bool:
        if record["status"] not in TERMINAL or record["id"] in self.archiving:
            raise HTTPException(409, "RUN_ACTIVE")
        scratch = directory / "scratch"
        workspace = self.workspace(record["id"])
        prompt = directory / "prompt.txt"
        changed = scratch.exists() or workspace.exists() or prompt.exists()
        for folder in (scratch, workspace):
            if folder.exists():
                shutil.rmtree(folder)
        if record.get("artifact_error") == "ARTIFACT_STORE_UNAVAILABLE":
            record["artifact_error"] = "ARTIFACT_WORKSPACE_EXPIRED"
        prompt.unlink(missing_ok=True)
        if changed:
            record["cleaned_at"] = time.time()
            write_json(directory / "run.json", record)
        return changed

    def expired(self, *, include_private: bool = True) -> int:
        cutoff = time.time() - self.settings().retention_days * 86400
        removed = 0
        for directory in self.run_directories():
            record = read_json(directory / "run.json")
            if ((include_private or not record.get("project_exec")) and
                    record["status"] in TERMINAL and record["id"] not in self.archiving and
                    record.get("finished_at", time.time()) < cutoff):
                removed += self.cleanup(directory, record)
        return removed

    def submit(self, payload: RunInput, *, conversation: Path | None = None, thinking: str | None = None,
               project_exec: bool = False) -> dict:
        if self.active or self.editing_profile:
            raise HTTPException(409, "AGENT_BUSY")
        settings = self.settings()
        connection = self.get_connection(settings, payload.connection_id)
        if thinking is not None:
            connection = connection.model_copy(update={"thinking": thinking})
        if not self.execution_gate.acquire(blocking=False):
            raise HTTPException(409, "AGENT_BUSY")
        try:
            run_id = uuid4().hex
            directory = self.directory / run_id
            directory.mkdir(mode=0o700)
            record = {"id": run_id, "status": "running", "connection": connection.name,
                      "model": connection.model, "mode": connection.mode, "created_at": time.time(), "tools": []}
            if conversation:
                record.update(conversation_id=conversation.name, user_message=payload.prompt, thinking=connection.thinking)
            if project_exec:
                record["project_exec"] = True
            write_text(directory / "prompt.txt", payload.prompt)
            write_json(directory / "run.json", record)
        except BaseException:
            self.execution_gate.release()
            raise
        self.active = run_id
        self.cancelled = False
        self.live_output = ""
        self.job = asyncio.create_task(self.execute(directory, record, settings, connection, conversation))
        return record

    async def stop(self, run_id: str) -> None:
        self.run_dir(run_id)
        if self.active != run_id or run_id in self.archiving:
            raise HTTPException(409, "RUN_FINISHED")
        self.cancelled = True
        if self.direct_in_flight and self.job is not None:
            self.job.cancel()
        if self.process is not None:
            with suppress(ProcessLookupError):
                os.killpg(self.process.pid, signal.SIGTERM)

    @staticmethod
    async def kill(process) -> None:
        # Hermes may start a gateway subprocess. End the complete job before cleaning its files.
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(process.communicate(), 4)
        except TimeoutError:
            pass
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        await process.communicate()

    def settle(self, directory: Path, record: dict, status: str, error: str | None = None) -> None:
        record.update(status=status, error=error, finished_at=time.time())
        write_json(directory / "run.json", record)
        self.publish(record["id"])

    def update_output(self, record: dict, output: str) -> None:
        if output == self.live_output:
            return
        self.live_output = output
        if not record.get("first_output_at") and output.strip():
            record["first_output_at"] = time.time()
            self.note(record, {"phase": "first_output"})
        self.publish(record["id"])

    @staticmethod
    def note(record: dict, event: dict) -> None:
        events = record.setdefault("activity", [])
        events.append({"at": time.time(), **event})
        del events[:-80]

    @staticmethod
    def runner_environment(home: Path, user_home: Path) -> dict:
        environment = {name: os.environ[name] for name in (
            "PATH", "LANG", "SSL_CERT_FILE", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY",
        ) if name in os.environ}
        environment.update(HOME=str(user_home), HERMES_HOME=str(home), PYTHONPATH="/opt/hermes:/opt/hermes/.venv/lib/python3.14/site-packages",
                           PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1")
        return environment

    async def launch(self, args: list[str], environment: dict, cwd: Path, *, warm: bool = False):
        runner = Path(__file__).with_name("native_runner.py").resolve()
        return await asyncio.create_subprocess_exec(
            self.executable, str(runner), *args, env=environment, cwd=cwd,
            stdin=asyncio.subprocess.PIPE if warm else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True, limit=MAX_OUTPUT * 8,
        )

    def replenish(self) -> None:
        if self.warm_enabled and self.spare is None:
            self.spare = asyncio.create_task(self.launch(
                ["--warm"], self.runner_environment(self.profile, self.profile), self.profile, warm=True))

    async def take_spare(self):
        task, self.spare = self.spare, None
        if task is not None:
            with suppress(OSError):
                process = await task
                if process.returncode is None:
                    return process
        return None

    async def execute(self, directory: Path, record: dict, settings: Settings, connection: Connection,
                      conversation: Path | None = None) -> None:
        status, error = "failed", "HERMES_FAILED"
        process = None
        workspace = None
        try:
            if self.cancelled:
                return
            if connection.mode == "direct":
                self.direct_in_flight = True
                async with asyncio.timeout(settings.timeout_seconds):
                    status, error = await self.direct_output(directory, connection, settings)
                return
            path = self.workspace(record["id"])
            path.mkdir(mode=0o700)
            workspace = path
            use_profile = conversation is not None or self.capabilities is not None
            home = self.profile if use_profile else workspace / "home"
            home.mkdir(parents=True, exist_ok=True, mode=0o700)
            run_config = workspace / "turn-config.json" if use_profile else home / "config.yaml"
            shared = read_json(self.capabilities) if self.capabilities else None
            config = config_for(connection, settings, capabilities=shared)
            if self.artifacts is not None:
                (workspace / "output").mkdir(mode=0o700)
                config["workbench"]["system_prompt"] = "\n\n".join(
                    part for part in (settings.system_prompt, OUTPUT_INSTRUCTION) if part
                )
            if self.project_socket:
                options = config["workbench"]
                if record.get("project_exec"):
                    from project_exec import INSTRUCTION
                    options["project_socket"] = str(self.project_socket)
                    guide = INSTRUCTION
                else:
                    guide = ("For commands or files on Windows host 192.168.31.170, direct the user to the "
                             "private Leto Windows project entry at http://127.0.0.1:18183/leto/agent/chat. "
                             "Do not try SSH or SMB in the Linux terminal.")
                options["system_prompt"] = "\n\n".join(
                    text for text in (options.get("system_prompt"), guide) if text
                )
            write_json(run_config, config)
            arguments = [str(directory / "prompt.txt"), settings.reasoning]
            if use_profile:
                arguments.append(str(run_config))
                if conversation:
                    arguments.append(str(conversation / "native-history.json"))
                process = await self.take_spare()
            model_env = {"OPENAI_API_KEY": connection.api_key or "local", "OPENAI_BASE_URL": connection.base_url}
            if process is not None:
                self.process = process
                job = {"arguments": arguments, "cwd": str(workspace),
                       "api_key": model_env["OPENAI_API_KEY"], "base_url": model_env["OPENAI_BASE_URL"]}
                process.stdin.write((json.dumps(job) + "\n").encode())
                await process.stdin.drain()
                process.stdin.close()
            else:
                environment = self.runner_environment(home, home if use_profile else workspace)
                process = await self.launch(arguments, {**environment, **model_env}, workspace)
                self.process = process
            if self.cancelled:
                return
            async with asyncio.timeout(settings.timeout_seconds):
                status, error = await self.read_output(process, directory, record, connection.api_key)
        except TimeoutError:
            error = "RUN_TIMEOUT"
        except httpx.HTTPStatusError as failure:
            error = "MODEL_ENDPOINT_FORBIDDEN" if failure.response.status_code == 403 else "MODEL_ENDPOINT_ERROR"
        except httpx.HTTPError:
            error = "MODEL_ENDPOINT_ERROR"
        except (OSError, ValueError):
            error = "HERMES_EXECUTION_ERROR"
        finally:
            if process is not None:
                await self.kill(process)
            if self.cancelled:
                status, error = "cancelled", None
            try:
                answer = directory / "answer.md"
                if self.live_output and not answer.exists():
                    write_text(answer, self.live_output)
                if workspace is not None:
                    if status == "succeeded":
                        await self.archive(directory, record)
                    if record.get("artifact_error") != "ARTIFACT_STORE_UNAVAILABLE":
                        shutil.rmtree(workspace, ignore_errors=True)
                self.settle(directory, record, status, error)
            finally:
                self.process = None
                self.direct_in_flight = False
                self.active = None
                self.execution_gate.release()
                self.live_output = ""
                self.replenish()

    async def direct_output(self, directory: Path, connection: Connection, settings: Settings) -> tuple:
        prompt = (directory / "prompt.txt").read_text(encoding="utf-8")
        messages = [{"role": "user", "content": prompt}]
        if settings.system_prompt:
            messages.insert(0, {"role": "system", "content": settings.system_prompt})
        headers = {"Authorization": f"Bearer {connection.api_key}"} if connection.api_key else {}
        max_tokens = settings.max_output_tokens or 4096
        if connection.context_length:
            max_tokens = min(max_tokens, connection.context_length // 2)
        body = {"model": connection.model, "messages": messages, "stream": True, "max_tokens": max_tokens}
        if connection.thinking in {"on", "off"}:
            enabled = connection.thinking == "on"
            if urlsplit(connection.base_url).hostname == "openrouter.ai":
                body["reasoning"] = {"enabled": enabled}
            else:
                body["chat_template_kwargs"] = {"enable_thinking": enabled}
        if connection.temperature is not None:
            body["temperature"] = connection.temperature
        output, complete, last_write = "", False, 0.0
        target = directory / "answer.md"
        async with httpx.AsyncClient(timeout=settings.timeout_seconds, follow_redirects=False) as client:
            async with client.stream("POST", connection.base_url + "/chat/completions", headers=headers, json=body) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        complete = True
                        break
                    event = json.loads(data)
                    if event.get("error"):
                        return "failed", "MODEL_ENDPOINT_ERROR"
                    choices = event.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    complete = complete or bool(choice.get("finish_reason"))
                    delta = choice.get("delta", {}).get("content")
                    if isinstance(delta, str):
                        output = (output + delta)[:MAX_OUTPUT]
                        if time.monotonic() - last_write >= 0.25:
                            write_text(target, mask_key(output, connection.api_key))
                            self.publish(directory.name)
                            last_write = time.monotonic()
        if output:
            write_text(target, mask_key(output, connection.api_key, complete=complete))
        return ("succeeded", None) if output.strip() and complete else ("failed", "MODEL_INCOMPLETE")

    def native_progress(self, record: dict, event: dict, api_key: str | None) -> None:
        kind = event.get("type")
        if kind == "phase" and isinstance(phase := event.get("phase"), str) and phase in PHASES:
            detail = {"phase": phase}
            if (duration := nonnegative(event.get("duration_ms"))) is not None:
                detail["duration_ms"] = duration
            if phase == "model_request":
                stats = record.setdefault("model_stats", {})
                stats["requests"] = stats.get("requests", 0) + 1
                if type(event.get("streaming")) is bool:
                    detail["streaming"] = event["streaming"]
                breakdown = event.get("breakdown")
                if isinstance(breakdown, dict):
                    detail["breakdown"] = {key: value for key, value in breakdown.items()
                                           if nonnegative(value) is not None}
            if phase == "compression_finished" and isinstance(event.get("compression"), dict):
                detail["compression"] = event["compression"]
            if (limit := nonnegative(event.get("context_limit"))):
                record["context"] = {"limit": limit}
            if phase == "model_returned":
                tokens = token_counts(event.get("usage"))
                if tokens:
                    detail["tokens"] = tokens
                    if "input" in tokens and record.get("model_stats", {}).get("requests") == 1:
                        record["model_stats"]["first_input"] = tokens["input"]
                if context := record.get("context"):
                    limit = context["limit"]
                    record["context"] = {"limit": limit}
                    if "input" in tokens and "output" in tokens:
                        used = tokens["input"] + tokens["output"]
                        record["context"].update(used=used, remaining=max(0, limit - used))
                        stats = record.setdefault("model_stats", {})
                        stats["peak_context"] = max(used, stats.get("peak_context", 0))
            self.note(record, detail)
        elif kind in {"tool_use", "tool_result"} and isinstance(event.get("name"), str):
            observation = tool_observation(event, api_key)
            if not observation:
                return
            name = observation["name"]
            record["tools"] = (record["tools"] + [{"type": kind, "name": name}])[-40:]
            detail = {"phase": kind, **observation}
            if kind == "tool_result":
                detail.update(duration_ms=nonnegative(event.get("duration_ms")), failed=bool(event.get("is_error")))
            self.note(record, detail)
        elif kind == "thinking" and not record.get("reasoning_observed"):
            record["reasoning_observed"] = True
            self.note(record, {"phase": "thinking"})
        elif kind == "usage":
            if tokens := token_counts(event.get("tokens")):
                record["usage"] = tokens
        else:
            return
        write_json(self.directory / record["id"] / "run.json", record)
        self.publish(record["id"])

    async def read_output(self, process, directory: Path, record: dict, api_key: str | None) -> tuple:
        output, result = "", None
        while line := await process.stdout.readline():
            try:
                event = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            if kind == "text" and isinstance(event.get("text"), str):
                output = (output + event["text"])[:MAX_OUTPUT]
                first = record.get("first_output_at")
                self.update_output(record, mask_key(output, api_key))
                if not first and record.get("first_output_at"):
                    write_json(directory / "run.json", record)
            elif kind == "result":
                result = event
            else:
                self.native_progress(record, event, api_key)
        if result and result.get("tokens", {}).get("reasoning", 0):
            record["reasoning_observed"] = True
        code = await process.wait()
        if result and isinstance(result.get("text"), str) and result["text"]:
            output = result["text"][:MAX_OUTPUT]
        if output:
            clean = mask_key(output, api_key, complete=result is not None)
            if clean.strip() and not record.get("first_output_at"):
                record["first_output_at"] = time.time()
                self.note(record, {"phase": "final_output"})
            write_text(directory / "answer.md", clean)
        if code == 0 and result and result.get("exit_code") == 0 and output.strip():
            return "succeeded", None
        error = result.get("error", "") if result else ""
        return "failed", "MODEL_REPETITION" if isinstance(error, str) and "repetition loop" in error else "HERMES_FAILED"


def create_app(root: Path, token: str, executable: str = "hermes-python",
               worker_token: str | None = None, trusted_proxy: str | None = None, *, warm: bool = False,
               capabilities: Path | None = None, research_projection: Path | None = None,
               artifacts: RunArtifacts | None = None, workspace_root: Path | None = None,
               project_socket: Path | None = None, project_token: str | None = None) -> FastAPI:
    if len(token) < 32 or not token.isascii():
        raise RuntimeError("HERMES_WORKBENCH_TOKEN must contain at least 32 ASCII characters")
    if project_socket and (not project_token or len(project_token) < 32 or not project_token.isascii()):
        raise RuntimeError("A private operator credential is required for Windows project execution")
    from hmac import compare_digest

    workbench = Workbench(root, executable, warm=warm, capabilities=capabilities,
                          research_projection=research_projection, artifacts=artifacts, workspace_root=workspace_root,
                          project_socket=project_socket)

    async def sweeper():
        while True:
            try:
                workbench.expired()
            except (OSError, ValueError):
                # Manual cleanup remains available. Retry temporary storage errors later.
                pass
            await asyncio.sleep(3600)

    @asynccontextmanager
    async def lifespan(app):
        with (root / ".worker.lock").open("a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            workbench.recover()
            workbench.export_research_connection(workbench.settings())
            workbench.replenish()
            cleanup = asyncio.create_task(sweeper())
            try:
                yield
            finally:
                workbench.warm_enabled = False
                cleanup.cancel()
                with suppress(asyncio.CancelledError):
                    await cleanup
                if workbench.active:
                    await workbench.stop(workbench.active)
                    with suppress(asyncio.CancelledError):
                        await workbench.job
                if spare := await workbench.take_spare():
                    await workbench.kill(spare)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def limits(request: Request, call_next):
        if request.method in {"POST", "PUT"}:
            try:
                size = int(request.headers.get("content-length", "-1"))
            except ValueError:
                size = -1
            if not 0 <= size <= 131072:
                return JSONResponse({"detail": "INVALID_BODY_SIZE"}, status_code=413)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    def project_operator(request: Request) -> bool:
        if not project_socket or not project_token or (request.client and request.client.host == trusted_proxy):
            return False
        candidate = request.headers.get("authorization", "")
        return candidate.isascii() and compare_digest(candidate, f"Bearer {project_token}")

    def visible_run(run_id: str, request: Request) -> Path:
        directory = workbench.run_dir(run_id)
        if read_json(directory / "run.json").get("project_exec") and not project_operator(request):
            raise HTTPException(404, "RUN_NOT_FOUND")
        return directory

    def authorize(request: Request) -> None:
        if project_operator(request):
            return
        if trusted_proxy and request.client and request.client.host == trusted_proxy:
            origin = request.headers.get("origin")
            if (request.headers.get("host") != "192.168.31.72"
                    or request.headers.get("sec-fetch-site") == "cross-site"
                    or origin not in {None, "http://192.168.31.72:8083"}):
                raise HTTPException(403, "CROSS_ORIGIN_FORBIDDEN")
            return
        candidate = request.headers.get("authorization", "")
        if not candidate.isascii() or not compare_digest(candidate, f"Bearer {token}"):
            raise HTTPException(401, "UNAUTHORIZED")

    def authorize_configuration(request: Request) -> None:
        authorize(request)
        if project_socket and not project_operator(request):
            candidate = request.headers.get("authorization", "")
            trusted_config = (request.client and request.client.host != trusted_proxy and
                              candidate.isascii() and compare_digest(candidate, f"Bearer {token}"))
            if not trusted_config:
                raise HTTPException(403, "PRIVATE_LETO_ENTRY_REQUIRED")

    def authorize_worker(request: Request) -> None:
        candidate = request.headers.get("authorization", "")
        if not worker_token or not candidate.isascii() or not compare_digest(candidate, f"Bearer {worker_token}"):
            raise HTTPException(401, "UNAUTHORIZED")

    app.state.workbench = workbench
    app.state.authorize_operator = authorize

    from conversations import install_routes as install_conversations
    from extension_api import install_routes as install_extensions
    from strata import install_routes as install_strata
    install_conversations(app, workbench, authorize, project_operator, visible_run)
    install_extensions(app, workbench, authorize, authorize_configuration)
    install_strata(app, workbench, authorize, authorize_worker)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, error):
        return JSONResponse({"detail": "INVALID_SETTINGS_OR_REQUEST"}, status_code=422)

    @app.get("/health")
    async def health():
        return {"service": "hermes-workbench", "ready": True}

    @app.get("/settings", dependencies=[Depends(authorize)])
    async def settings():
        return workbench.public_settings()

    @app.put("/settings", dependencies=[Depends(authorize_configuration)])
    async def update(payload: Settings):
        return workbench.save_settings(payload)

    @app.post("/connections/{connection_id}/check", dependencies=[Depends(authorize)])
    async def check(connection_id: UUID):
        connection = workbench.get_connection(workbench.settings(), connection_id)
        headers = {"Authorization": f"Bearer {connection.api_key}"} if connection.api_key else {}
        try:
            async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
                async with client.stream("GET", connection.base_url + "/models", headers=headers) as response:
                    return {"ok": response.is_success, "status": response.status_code}
        except (httpx.HTTPError, ValueError):
            return {"ok": False, "status": None}

    @app.get("/runs", dependencies=[Depends(authorize)])
    async def runs():
        return workbench.list()

    @app.post("/runs", dependencies=[Depends(authorize)], status_code=202)
    async def submit(payload: RunInput):
        return workbench.submit(payload)

    @app.get("/runs/{run_id}", dependencies=[Depends(authorize)])
    async def detail(run_id: str, request: Request):
        visible_run(run_id, request)
        return workbench.detail(run_id)

    @app.post("/runs/{run_id}/cancel", dependencies=[Depends(authorize)])
    async def cancel(run_id: str, request: Request):
        visible_run(run_id, request)
        await workbench.stop(run_id)
        return {"accepted": True}

    @app.get("/runs/{run_id}/files/{name}", dependencies=[Depends(authorize)])
    async def file(run_id: str, name: str, request: Request):
        directory = visible_run(run_id, request)
        record = read_json(directory / "run.json")
        headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"}
        if artifacts is not None and any(
            item["name"] == name for item in record.get("published_artifacts", [])
        ):
            try:
                data = await asyncio.to_thread(artifacts.read, run_id, name)
            except Exception:
                raise HTTPException(503, "ARTIFACT_STORE_UNAVAILABLE") from None
            return Response(data, media_type="application/octet-stream", headers=headers)
        if name not in ARTIFACTS or not (directory / name).is_file():
            raise HTTPException(404, "FILE_NOT_FOUND")
        return Response((directory / name).read_bytes(), media_type=ARTIFACTS[name], headers=headers)

    @app.post("/runs/{run_id}/artifacts/retry", dependencies=[Depends(authorize)])
    async def retry_artifacts(run_id: str, request: Request):
        directory = visible_run(run_id, request)
        record = read_json(directory / "run.json")
        if (artifacts is None or record["status"] not in TERMINAL or run_id in workbench.archiving or
                record.get("artifact_error") != "ARTIFACT_STORE_UNAVAILABLE"):
            raise HTTPException(409, "ARTIFACT_RETRY_UNAVAILABLE")
        workspace = workbench.workspace(run_id)
        if not (workspace / "output").is_dir():
            record["artifact_error"] = "ARTIFACT_WORKSPACE_EXPIRED"
            write_json(directory / "run.json", record)
        else:
            await workbench.archive(directory, record)
            if record.get("artifact_error") != "ARTIFACT_STORE_UNAVAILABLE":
                shutil.rmtree(workspace, ignore_errors=True)
        return workbench.detail(run_id)

    @app.get("/storage", dependencies=[Depends(authorize)])
    async def storage(request: Request):
        private = project_operator(request)
        return [row for row in workbench.storage() if private or not row.get("project_exec")]

    @app.post("/runs/{run_id}/cleanup", dependencies=[Depends(authorize)])
    async def cleanup(run_id: str, request: Request):
        directory = visible_run(run_id, request)
        return {"cleaned": workbench.cleanup(directory, read_json(directory / "run.json"))}

    @app.post("/storage/cleanup", dependencies=[Depends(authorize)])
    async def cleanup_expired(request: Request):
        return {"cleaned": workbench.expired(include_private=project_operator(request))}

    return app


def configured_app(*, artifacts: RunArtifacts | None = None):
    manifest = os.environ.get("HERMES_CAPABILITIES")
    research = os.environ.get("HERMES_RESEARCH_CONNECTION_EXPORT")
    bridge = os.environ.get("LETO_PROJECT_SOCKET")
    return create_app(Path(os.environ["HERMES_WORKBENCH_DATA"]),
                      os.environ["HERMES_WORKBENCH_TOKEN"],
                      os.environ.get("HERMES_WORKBENCH_EXECUTABLE", "hermes-python"),
                      os.environ.get("STRATA_WORKER_TOKEN"), os.environ.get("HERMES_WORKBENCH_PROXY"),
                      warm=os.environ.get("HERMES_WORKBENCH_WARM", "1") == "1",
                      capabilities=Path(manifest) if manifest else None,
                      research_projection=Path(research) if research else None, artifacts=artifacts,
                      project_socket=Path(bridge) if bridge else None,
                      project_token=os.environ.get("LETO_PROJECT_OPERATOR_TOKEN"))
