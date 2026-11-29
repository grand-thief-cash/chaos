from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import re


def encode(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")


class ObjectStore:
    def __init__(self, config: dict, *, prefix="agent_research", http_client=None):
        from minio import Minio
        self.bucket = config["bucket"]
        self.prefix = prefix
        self.client = Minio(config["endpoint"], access_key=config["access_key"],
                            secret_key=config["secret_key"], secure=config.get("secure", False),
                            http_client=http_client)

    def ready(self):
        if not self.client.bucket_exists(self.bucket):
            raise RuntimeError("configured report bucket does not exist")

    def get(self, key: str):
        return json.loads(self.get_bytes(key))

    def get_bytes(self, key: str):
        response = self.client.get_object(self.bucket, checked_key(key, self.prefix))
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()

    def put(self, key: str, value):
        self.put_bytes(key, encode(value), "application/json; charset=utf-8")

    def put_bytes(self, key: str, value: bytes, content_type="application/octet-stream"):
        self.client.put_object(self.bucket, checked_key(key, self.prefix), BytesIO(value), len(value), content_type=content_type)


def checked_key(key: str, prefix: str = "agent_research") -> str:
    if not isinstance(key, str) or not key.startswith(prefix + "/") or ".." in key.split("/"):
        raise ValueError(f"object key must remain inside {prefix}")
    return key


def identifier(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,100}", value):
        raise ValueError("invalid identifier")
    return value


class FileStore:
    """Local test adapter using the same object-key boundary."""
    def __init__(self, root):
        self.root = Path(root)

    def ready(self):
        self.root.mkdir(parents=True, exist_ok=True)

    def get(self, key):
        return json.loads(self.get_bytes(key))

    def get_bytes(self, key):
        return (self.root / checked_key(key)).read_bytes()

    def put(self, key, value):
        self.put_bytes(key, encode(value), "application/json")

    def put_bytes(self, key, value, content_type="application/octet-stream"):
        target = self.root / checked_key(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_bytes(value)
        temporary.replace(target)
