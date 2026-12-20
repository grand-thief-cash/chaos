"""Optional derived report delivery via the existing daily worker, never the HTTP path."""
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys

from aegis.application.us_trial import read, save

log = logging.getLogger(__name__)
PREFIX = "agent_research/us-market"


def push(config, entry):
    child = subprocess.run(
        [sys.executable, "-B", "-m", "hermes_research.us_delivery"],
        input=json.dumps(entry), capture_output=True, text=True, check=True, timeout=45,
        env={"PYTHONPATH": os.getenv("PYTHONPATH", ""), "US_REPORT_STORE": str(config)})
    return json.loads(child.stdout)


def location(base, source):
    fingerprint = sha256(source.read_bytes()).hexdigest()
    return base / "deliveries" / source.parent.name / ("daily-v1-"+fingerprint+".json")


def check(receipt, entry):
    report = entry["report"]
    prefix = "/".join((PREFIX,report["session"],report["edition"],report["rules"],"daily-v1"))
    if (receipt.get("verified") is not True or receipt["snapshot"] != entry["sha256"]
            or not re.fullmatch(re.escape(prefix)+r"/[a-f0-9]{64}\.json",receipt["key"])
            or not re.fullmatch("[a-f0-9]{64}",receipt["sha256"])):
        raise ValueError("Invalid delivery receipt")


def sync(base, config, send=push):
    """An acknowledged edition is never rewritten. Failed uploads retry on the next tick."""
    counts = {"uploaded": 0, "skipped": 0, "failed": 0}
    if not config or base is None:
        return counts
    config = Path(config)
    if not config.is_absolute() or config.is_symlink() or not config.is_file() or config.stat().st_mode & 0o077:
        raise ValueError("Private configuration required")
    for file in sorted((base/"reports").glob("*/*.json"), reverse=True):
        if file.is_symlink() or file.parent.is_symlink():
            continue
        try:
            entry = read(file)
            path = location(base, file)
            if path.exists():
                check(read(path)["report"], entry)
                counts["skipped"] += 1
                continue
            receipt = send(config, entry)
            check(receipt, entry)
            save(path, dict(session=file.parent.name,edition=path.stem,verified=True,
                            key=receipt["key"], snapshot=receipt["snapshot"],sha256=receipt["sha256"]))
            counts["uploaded"] += 1
        except (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
            counts["failed"] += 1
            log.warning("Research report delivery failed (%s)",type(exc).__name__)
            if isinstance(exc, (OSError,subprocess.SubprocessError)):
                break
    return counts
