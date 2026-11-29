"""Publish explicitly selected Hermes deliverables to the Leto object namespace."""
import logging
import mimetypes
import os
from pathlib import Path
import re
import stat

MAX_FILES = 32
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_TOTAL_BYTES = 100 * 1024 * 1024
FILENAME = re.compile(r"[^./\\\x00-\x1f\x7f\ud800-\udfff][^/\\\x00-\x1f\x7f\ud800-\udfff]{0,159}")
OUTPUT_INSTRUCTION = (
    "When delivering a file to the user, save the final file directly inside the output/ "
    "directory in your current working directory. Use a descriptive file name. "
    "Leto attaches files from output/ to your reply. Keep temporary files elsewhere."
)
LOGGER = logging.getLogger(__name__)


class RunArtifacts:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def key(run_id: str, name: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{32}", run_id) or not FILENAME.fullmatch(name):
            raise ValueError("Invalid artifact identifier")
        return f"runs/{run_id}/{name}"

    def read(self, run_id: str, name: str) -> bytes:
        return self.store.get_bytes(self.key(run_id, name))

    def publish(self, run_id: str, directory: Path, archived=(), *, names=None):
        # dir_fd and O_NOFOLLOW bind file opens to the actual output directory.
        items = {item["name"]: item for item in archived}
        total = sum(item["bytes"] for item in items.values())
        failed = False
        try:
            folder = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return list(items.values()), None
        except OSError:
            return list(items.values()), "ARTIFACT_REJECTED"
        try:
            candidates = sorted(os.listdir(folder)) if names is None else names
            for name in candidates:
                if name in items:
                    continue
                if not FILENAME.fullmatch(name) or len(items) >= MAX_FILES:
                    failed = True
                    continue
                try:
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
                    with os.fdopen(fd, "rb") as stream:
                        info = os.fstat(stream.fileno())
                        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                                info.st_size > min(MAX_FILE_BYTES, MAX_TOTAL_BYTES - total)):
                            failed = True
                            continue
                        data = stream.read(info.st_size + 1)
                    if len(data) != info.st_size:
                        failed = True
                        continue
                except OSError:
                    failed = True
                    continue
                markdown = Path(name).suffix.lower() in {".md", ".markdown"}
                media_type = "text/markdown" if markdown else (
                    mimetypes.guess_type(name)[0] or "application/octet-stream"
                )
                if markdown:
                    try:
                        data.decode("utf-8")
                    except UnicodeDecodeError:
                        markdown = False
                try:
                    self.store.put_bytes(self.key(run_id, name), data, media_type)
                except Exception as error:
                    LOGGER.warning("Leto artifact upload failed for run %s (%s)", run_id, type(error).__name__)
                    return list(items.values()), "ARTIFACT_STORE_UNAVAILABLE"
                total += len(data)
                items[name] = {"name": name, "bytes": len(data), "preview": markdown}
        finally:
            os.close(folder)
        return list(items.values()), "ARTIFACT_REJECTED" if failed else None
