from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ServerConfig(StrictModel):
    host: str = "0.0.0.0"
    port: int = Field(default=8087, ge=1, le=65535)
    access_log: bool = False


class PhoenixAReadConfig(StrictModel):
    base_url: str = "http://127.0.0.1:8085"
    timeout_seconds: float = Field(default=20, gt=0, le=120)
    verify_ssl: bool = True
    read_only: bool = True

    @model_validator(mode="after")
    def require_read_only(self) -> "PhoenixAReadConfig":
        if not self.read_only:
            raise ValueError("Aegis input_phoenixa must be read_only")
        if not self.base_url.startswith(("http://", "https://")):
            raise ValueError("input_phoenixa.base_url must be an HTTP(S) URL")
        return self


class IndexConfig(StrictModel):
    exchange: str
    symbol: str
    name: str

    @model_validator(mode="after")
    def normalize_identity(self) -> "IndexConfig":
        self.exchange = self.exchange.strip().upper()
        self.symbol = self.symbol.strip()
        self.name = self.name.strip()
        if not self.exchange or not self.symbol or not self.name:
            raise ValueError("index exchange, symbol and name are required")
        return self


class DomesticMarketConfig(StrictModel):
    subject_id: str = "CN_A"
    primary_exchange: str = "SH"
    primary_symbol: str = "000300"
    history_calendar_days: int = Field(default=550, ge=120, le=4000)
    structural_history_calendar_days: int = Field(default=2200, ge=800, le=6000)
    industry_fetch_concurrency: int = Field(default=4, ge=1, le=8)
    minimum_observations: int = Field(default=80, ge=61, le=1000)
    cache_ttl_seconds: int = Field(default=3600, ge=0, le=86400)
    dated_cache_ttl_seconds: int = Field(default=259200, ge=0, le=604800)
    ruleset_version: str = "domestic-market-rules-v0.6.0"
    indices: list[IndexConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def require_primary_index(self) -> "DomesticMarketConfig":
        self.primary_exchange = self.primary_exchange.strip().upper()
        primary = (self.primary_exchange, self.primary_symbol)
        identities = [(item.exchange, item.symbol) for item in self.indices]
        if primary not in identities:
            raise ValueError("primary index must be present in domestic_market.indices")
        if len(set(identities)) != len(identities):
            raise ValueError("domestic_market.indices contains duplicate identities")
        return self


class AppConfig(StrictModel):
    us_events_enabled: bool = False
    us_events_interval_seconds: int = Field(default=60, ge=5, le=300)
    us_daily_enabled: bool = False
    us_daily_interval_seconds: int = Field(default=900, ge=60, le=3600)
    macro_enabled: bool = False
    macro_phoenixa_url: str = "http://127.0.0.1:8085"
    macro_interval_seconds: int = Field(default=300, ge=15, le=3600)
    env: str = "development"
    server: ServerConfig = Field(default_factory=ServerConfig)
    input_phoenixa: PhoenixAReadConfig = Field(default_factory=PhoenixAReadConfig)
    domestic_market: DomesticMarketConfig


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(merged.get(key), dict) and isinstance(value, dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(path: str | None = None, env: str | None = None) -> AppConfig:
    project_root = Path(__file__).resolve().parents[1]
    config_path = Path(path or os.getenv("AEGIS_CONFIG", project_root / "config/config.yaml"))
    base = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    env_name = env or os.getenv("AEGIS_ENV") or base.get("env") or "development"
    override_path = config_path.parent / f"config-{env_name}.yaml"
    if override_path.exists() and override_path.resolve() != config_path.resolve():
        override = yaml.safe_load(override_path.read_text(encoding="utf-8")) or {}
        base = _merge(base, override)
    if os.getenv("AEGIS_MACRO_ENABLED") is not None:
        base["macro_enabled"] = os.environ["AEGIS_MACRO_ENABLED"].lower() == "true"
    if os.getenv("AEGIS_MACRO_PHOENIXA_URL"):
        base["macro_phoenixa_url"] = os.environ["AEGIS_MACRO_PHOENIXA_URL"]
    if os.getenv("AEGIS_US_DAILY_ENABLED") is not None:
        base["us_daily_enabled"] = os.environ["AEGIS_US_DAILY_ENABLED"].lower() == "true"
    if os.getenv("AEGIS_US_EVENTS_ENABLED") is not None:
        base["us_events_enabled"] = os.environ["AEGIS_US_EVENTS_ENABLED"].lower() == "true"
    base["env"] = env_name
    return AppConfig.model_validate(base)
