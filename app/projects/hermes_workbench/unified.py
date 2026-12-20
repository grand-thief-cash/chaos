"""Serve Leto and the scheduled reports using the same native Hermes runner."""
from contextlib import asynccontextmanager
from pathlib import Path
import os
import threading
from uuid import UUID

from fastapi import FastAPI
from urllib3 import PoolManager, Retry, Timeout

from artifact_storage import RunArtifacts
from hermes_research.api import create_app as create_research
from hermes_research.config import Settings as ResearchSettings
from hermes_research.executor import HermesExecutor
from hermes_research.storage import ObjectStore
from workbench import Connection, config_for, configured_app, read_json, write_json


class ResearchExecutor(HermesExecutor):
    direct_process = True

    def __init__(self, settings, workbench):
        super().__init__(settings)
        self.workbench = workbench
        self.stopping = threading.Event()
        self.cancelled = set()

    def shutdown(self):
        self.stopping.set()
        self.terminate()

    def cancel(self, run_id):
        self.cancelled.add(run_id)
        self.terminate(run_id=run_id)

    def execute(self, run, item, upstream, attempt):
        gate = self.workbench.execution_gate
        while not self.stopping.is_set() and run["run_id"] not in self.cancelled:
            if gate.acquire(timeout=0.25):
                try:
                    if self.stopping.is_set() or run["run_id"] in self.cancelled:
                        break
                    return super().execute(run, item, upstream, attempt)
                finally:
                    gate.release()
        raise RuntimeError("Research execution was stopped while waiting for Hermes")

    def execution_timeout(self):
        return self.workbench.settings().timeout_seconds

    def execution_interrupted(self, run):
        return self.stopping.is_set() or run["run_id"] in self.cancelled

    def launch_command(self, run, item, folder, prompt, connection):
        runtime = self.workbench.settings()
        route = Connection.model_validate(connection)
        config = config_for(route, runtime, capabilities=read_json(self.workbench.capabilities))
        config["workbench"].update(persist_partial=True, terminal_references=str(folder.parent),
                                   session_id=run["run_id"] + "-" + item["topic_id"])
        path = folder / "turn-config.json"
        write_json(path, config)
        history = folder.parent / "native-history.json"
        # Ordinary retries carry the prior report and evidence in the research prompt.
        if not item.get("resume_session_id") and not item.get("interrupted_attempt"):
            history.unlink(missing_ok=True)
        runner = Path(__file__).with_name("native_runner.py")
        environment = self.workbench.runner_environment(self.workbench.profile, self.workbench.profile)
        environment.update(OPENAI_API_KEY=route.api_key or "local", OPENAI_BASE_URL=route.base_url)
        return [self.workbench.executable, str(runner), str(prompt), runtime.reasoning, str(path), str(history)], environment


def artifact_storage() -> RunArtifacts | None:
    endpoint = os.environ.get("LETO_ARTIFACT_MINIO_ENDPOINT")
    if not endpoint:
        return None
    config = {
        "endpoint": endpoint,
        "bucket": "leto",
        "access_key": os.environ["LETO_ARTIFACT_MINIO_ACCESS_KEY"],
        "secret_key": os.environ["LETO_ARTIFACT_MINIO_SECRET_KEY"],
        "secure": os.environ.get("LETO_ARTIFACT_MINIO_SECURE") == "1",
    }
    http = PoolManager(timeout=Timeout(connect=3, read=12), retries=Retry(total=1, backoff_factor=0.3))
    return RunArtifacts(ObjectStore(config, prefix="runs", http_client=http))


def create_app(*, research_settings=None, store=None):
    settings = research_settings or ResearchSettings.load()
    workbench = configured_app(artifacts=artifact_storage())
    state = workbench.state.workbench

    def resolve(expected=None):
        model_settings = state.settings()
        selected = UUID(expected["id"]) if expected else model_settings.research_connection
        value = next((row for row in model_settings.connections if row.id == selected and row.mode == "hermes"), None)
        if value is None:
            raise ValueError("请在 Leto 的模型连接中选择 Hermes 模型")
        connection = value.model_dump(mode="json")
        if expected and any(connection.get(key) != item for key, item in expected.items()):
            raise ValueError("任务提交后模型连接已更改，请重新提交")
        return connection

    settings.connection_resolver = resolve
    if "HERMES_US_FD" in os.environ:
        from hermes_research.us_io import Transport
        from hermes_research.us_schedule import MarketSchedule
        settings.market_schedule = MarketSchedule(state, Transport(int(os.environ.pop("HERMES_US_FD"))))
    executor = ResearchExecutor(settings, state)
    research = create_research(settings, store=store, executor=executor)

    from research_debug import install_routes
    install_routes(workbench, research, resolve)

    @asynccontextmanager
    async def lifespan(_app):
        async with workbench.router.lifespan_context(workbench):
            async with research.router.lifespan_context(research):
                yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/workbench", workbench)
    app.mount("/", research)
    return app
