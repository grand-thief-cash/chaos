"""Use Hermes' official offline assembler for a headless CLI-only payload."""
from pathlib import Path
import sys
sys.path.insert(0, "/opt/hermes")
from scripts.build.agent import assemble
from scripts.build.inputs import AgentInputs, RESOURCE_ENV
from pm.store import current_target
root=Path("/opt/hermes")
env=root/".venv"
site=next((env/"lib").glob("python*/site-packages"))
assemble(AgentInputs(project=root/"pyproject.toml", code=root, repo=".", placement="fixed", target=current_target(), python=env/"bin/python", site_packages=site, environment=env, tools=root/"tools", pm_runtime=root/"pm-runtime", bin_dir="libexec", resources={name:root/name for name in RESOURCE_ENV}, frontends={}),root)
