from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import re


def encode(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")


class ObjectStore:
    def __init__(self, config: dict):
        from minio import Minio
        self.bucket = config["bucket"]
        self.client = Minio(config["endpoint"], access_key=config["access_key"],
                            secret_key=config["secret_key"], secure=config.get("secure", False))

    def ready(self):
        if not self.client.bucket_exists(self.bucket):
            raise RuntimeError("configured report bucket does not exist")

    def get(self, key: str):
        return json.loads(self.get_bytes(key))

    def get_bytes(self, key: str):
        response = self.client.get_object(self.bucket, checked_key(key))
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()

    def put(self, key: str, value):
        self.put_bytes(key, encode(value), "application/json; charset=utf-8")

    def put_bytes(self, key: str, value: bytes, content_type="application/octet-stream"):
        self.client.put_object(self.bucket, checked_key(key), BytesIO(value), len(value), content_type=content_type)


def checked_key(key: str) -> str:
    if not isinstance(key, str) or not key.startswith("agent_research/") or ".." in key.split("/"):
        raise ValueError("object key must remain inside agent_research")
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
