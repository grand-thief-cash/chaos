from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path


@dataclass
class Settings:
    minio: dict = field(default_factory=dict)
    manifest_key: str = "agent_research/prompt/v1/manifest.json"
    db_path: str = "/var/lib/hermes-research/research.sqlite3"
    workspace: str = "/data/research"
    hermes_command: list[str] = field(default_factory=lambda: ["hermes"])
    model: str = "nvidia/nemotron-3.5-super-vl:free"
    api_token: str = ""
    cronjob_base_url: str = ""
    max_attempts: int = 2
    item_timeout_seconds: int = 2400
    retry_seconds: int = 30
    heartbeat_seconds: int = 30
    max_steps: int = 60
    verify_source_urls: bool = True
    allowed_origins: list[str] = field(default_factory=list)
    quota_url: str = "https://openrouter.ai/api/v1/key"
    quota_key_env: str = "OPENROUTER_API_KEY"
    quota_enabled: bool = True
    quota_min_remaining: int = 1
    quota_reset_buffer_seconds: int = 300
    hermes_source_root: str = "/opt/hermes"
    hermes_python: str = "/opt/hermes/.venv/bin/python"
    gateway_control_timeout_seconds: int = 25

    def managed_connection(self, expected=None):
        resolver = getattr(self, "connection_resolver", None)
        if resolver:
            return resolver(expected)
        configured = os.environ.get("HERMES_RESEARCH_CONNECTION")
        if not configured:
            return None
        try:
            value = json.loads(Path(configured).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ValueError("The research model connection could not be read from Leto") from None
        if not value:
            raise ValueError("Select a research model connection in Leto")
        if expected and any(value.get(key) != expected[key] for key in expected):
            raise ValueError("The research model connection changed after this run was queued")
        return value

    def current_model(self):
        if connection := self.managed_connection():
            return connection["model"]
        return self.model

    @classmethod
    def load(cls) -> "Settings":
        path = Path(os.environ.get("HERMES_RESEARCH_CONFIG", "/run/hermes-research/config.json"))
        value = json.loads(path.read_text()) if path.exists() else {}
        settings = cls(**value)
        settings.api_token = os.environ.get("HERMES_RESEARCH_API_TOKEN", settings.api_token)
        for name, env in (("access_key", "MINIO_ACCESS_KEY"), ("secret_key", "MINIO_SECRET_KEY")):
            if os.environ.get(env):
                settings.minio[name] = os.environ[env]
        if not 1 <= settings.max_attempts <= 5:
            raise ValueError("max_attempts must be between 1 and 5")
        if not 30 <= settings.item_timeout_seconds <= 14400:
            raise ValueError("item_timeout_seconds must be between 30 and 14400")
        return settings
