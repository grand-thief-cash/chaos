from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
import yaml


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Credential(Strict):
    id: str = Field(pattern=r'^[a-zA-Z0-9_.-]{1,80}$')
    secret_env: str = ''
    secret_value: SecretStr | None = Field(default=None,exclude=True,repr=False)
    concurrency: int = Field(default=1, ge=1, le=64)
    rpm: int = Field(default=30, ge=1)
    tpm: int = Field(default=200000, ge=1)
    daily_tokens: int = Field(default=2000000, ge=1)


class Endpoint(Strict):
    provider: str
    base_url: str
    model: str
    credentials: list[Credential] = Field(min_length=1)
    protocol: Literal['openai', 'ollama'] = 'openai'
    identity: Literal['response', 'fixed'] = 'response'
    pdf_direct: bool = False
    response_format_api: bool = True
    structured_output_mode: str = 'json_object'
    context_window_tokens: int = Field(default=32768, ge=1024)
    maximum_output_tokens: int = Field(default=8192, ge=256)
    timeout_seconds: float = Field(default=300, gt=0, le=1800)
    temperature: float = Field(default=0, ge=0, le=2)
    thinking_mode: str | None = None
    extra_body: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode='after')
    def validate_endpoint(self):
        parsed = urlparse(self.base_url)
        if parsed.scheme not in {'http','https'} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('endpoint must be a configured HTTP(S) origin without credentials')
        if {'model','messages','stream','max_tokens','options'} & self.extra_body.keys():
            raise ValueError('extra_body cannot override protected execution fields')
        return self


class Caller(Strict):
    token_env: str
    models: list[str] = Field(min_length=1)
    operation_prefixes: list[str] = Field(min_length=1)
    concurrency: int = Field(default=2, ge=1)
    queue_limit: int = Field(default=50, ge=1)
    daily_tokens: int = Field(default=5000000, ge=1)


class Config(Strict):
    environment: Literal['development','production'] = 'development'
    schema_name: Literal['leto_dev','leto_prod'] = 'leto_dev'
    database_env: str = 'LETO_DATABASE_URL'
    encryption_key_env: str = 'LETO_PAYLOAD_KEY'
    # Accepted for existing private config files; management no longer uses a token.
    admin_token_env: str | None = None
    host: str = '127.0.0.1'
    port: int = Field(default=8088, ge=1, le=65535)
    workers: int = Field(default=4, ge=1, le=32)
    global_concurrency: int = Field(default=4, ge=2, le=64)
    interactive_reserve: int = Field(default=1, ge=1)
    max_body_bytes: int = Field(default=24*1024*1024, ge=1024)
    queue_limit: int = Field(default=200, ge=1)
    payload_ttl_seconds: int = Field(default=7200, ge=60)
    endpoints: dict[str, Endpoint]
    callers: dict[str, Caller]

    @model_validator(mode='after')
    def isolation(self):
        if self.schema_name != ('leto_prod' if self.environment=='production' else 'leto_dev'):
            raise ValueError('environment/schema mismatch')
        if self.interactive_reserve >= self.global_concurrency:
            raise ValueError('interactive reserve must be smaller than global capacity')
        for caller in self.callers.values():
            if set(caller.models)-self.endpoints.keys():
                raise ValueError('caller references unknown endpoint')
        slots: dict[str, Credential] = {}
        for endpoint in self.endpoints.values():
            for credential in endpoint.credentials:
                if credential.id in slots and slots[credential.id] != credential:
                    raise ValueError('shared credential id must have identical limits and secret reference')
                slots[credential.id] = credential
        return self


def load(path: str) -> Config:
    return Config.model_validate(yaml.safe_load(Path(path).read_text(encoding='utf-8')))


def secret(name: str) -> str:
    value = os.environ.get(name, '').strip()
    if not value:
        raise RuntimeError(f'required secret environment variable is absent: {name}')
    return value
