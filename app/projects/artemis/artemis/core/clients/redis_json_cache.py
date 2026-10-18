"""Small fail-open Redis JSON cache owned by Artemis."""
from __future__ import annotations

import json
import os
import threading
from typing import Any, Optional, Tuple

from artemis.core import cfg_mgr


class RedisJSONCache:
    """Lazily builds one sync Redis client from the active environment config."""

    _lock = threading.Lock()
    _client: Any = None
    _signature: Optional[Tuple[Any, ...]] = None

    @classmethod
    def _config(cls):
        config = cfg_mgr.get_config()
        return config.redis if config else None

    @classmethod
    def _get_client(cls):
        config = cls._config()
        if not config or not config.enabled:
            return None
        password = os.getenv(config.password_env, "").strip() or config.password
        signature = (
            config.host, config.port, config.username, password,
            config.db, config.socket_timeout_seconds,
        )
        if cls._client is not None and cls._signature == signature:
            return cls._client
        with cls._lock:
            if cls._client is not None and cls._signature == signature:
                return cls._client
            import redis

            cls._client = redis.Redis(
                host=config.host,
                port=config.port,
                username=config.username or None,
                password=password or None,
                db=config.db,
                socket_timeout=config.socket_timeout_seconds,
                socket_connect_timeout=config.socket_timeout_seconds,
                decode_responses=True,
                health_check_interval=30,
            )
            cls._signature = signature
            return cls._client

    @classmethod
    def get_json(cls, key: str) -> tuple[Optional[dict], Optional[int]]:
        client = cls._get_client()
        if client is None:
            return None, None
        raw = client.get(key)
        if raw is None:
            return None, None
        payload = json.loads(raw)
        ttl = client.ttl(key)
        return payload, int(ttl) if ttl is not None and ttl >= 0 else None

    @classmethod
    def set_json(cls, key: str, value: dict, ttl_seconds: Optional[int]) -> None:
        client = cls._get_client()
        if client is None:
            return
        client.set(key, json.dumps(value, ensure_ascii=False, separators=(",", ":")), ex=ttl_seconds)

    @classmethod
    def delete(cls, key: str) -> None:
        client = cls._get_client()
        if client is not None:
            client.delete(key)
