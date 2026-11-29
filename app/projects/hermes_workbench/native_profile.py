"""Bind the pinned Hermes package manager to the writable Leto profile."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import site
import tempfile

BUNDLED = Path("/opt/hermes")


def prepare_native_profile(home: Path) -> None:
    """Use the bundled toolchain and PM runtime without writing to the image."""
    data = home / ".package-runtime"
    tools = data / "tools"
    tools.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (data / ".bootstrap.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stamp = data / "install-stamp.json"
        if not stamp.exists():
            bundled_store = BUNDLED / "tools"
            facts = json.loads((bundled_store / "facts.json").read_text(encoding="utf-8"))
            for record in facts["packages"].values():
                name = record.get("entry", "")
                if name and Path(name).name == name and (source := bundled_store / name).is_dir():
                    target = tools / name
                    if not target.exists():
                        target.symlink_to(source, target_is_directory=True)
            if not (tools / "facts.json").exists():
                shutil.copyfile(bundled_store / "facts.json", tools / "facts.json")
            cache = data / "uv-cache"
            if not cache.exists():
                cache.symlink_to(BUNDLED / "uv-cache", target_is_directory=True)
            original = json.loads((BUNDLED / "install-stamp.json").read_text(encoding="utf-8"))
            original.update(pmRuntime=str(BUNDLED / "pm-runtime"), runtimeDir=str(tools))
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=data, delete=False) as stream:
                json.dump(original, stream)
                temporary = Path(stream.name)
            temporary.replace(stamp)
    os.environ.update(HERMES_INSTALL_ROOT=str(data), HERMES_RUNTIME_DIR=str(tools))
    from pm.environments import committed_venv, site_packages
    environment = committed_venv(BUNDLED)
    if environment:
        site.addsitedir(str(site_packages(environment)))
