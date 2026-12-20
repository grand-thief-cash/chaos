"""Local opt-in settings for the two personal research APIs."""
import json
import os
from pathlib import Path
import stat


def setting(name):
    if name in os.environ:
        return os.environ[name]
    path = Path.home()/".config/chaos/us-research/api.json"
    try:
        if path.is_symlink():
            return None
        with path.open(encoding="utf-8") as f:
            info = os.fstat(f.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_size > 8192):
                return None
            values = json.load(f)
        if isinstance(values, dict) and isinstance(values.get(name), str):
            return values[name]
    except (OSError, ValueError, AttributeError):
        return None
    return None
