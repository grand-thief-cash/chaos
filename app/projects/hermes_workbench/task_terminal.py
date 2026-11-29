"""Bind Hermes' native terminal, including background commands, to a task workspace."""
import atexit
import os
from pathlib import Path
import shlex
import sys
from tempfile import TemporaryDirectory


def configure_terminal(workspace: Path, references: Path | None = None) -> None:
    from tools.environments import local
    from tools import process_registry

    workspace = workspace.resolve(strict=True)
    folder = workspace / ".hermes-terminal"
    folder.mkdir(mode=0o700, exist_ok=True)
    launch_dir = TemporaryDirectory(prefix="hermes-terminal-")
    atexit.register(launch_dir.cleanup)
    shell = Path(launch_dir.name) / "bash"
    launcher = Path(__file__).with_name("task_shell.py").resolve()
    # Use the sealed interpreter even when a captured terminal PATH changes later.
    command = shlex.join((sys.executable, "-I", str(launcher), str(workspace), str(references or workspace)))
    shell.write_text('#!/bin/sh\nexec ' + command + ' "$@"\n', encoding="utf-8")
    shell.chmod(0o700)
    os.environ.update(TERMINAL_ENV="local", TERMINAL_CWD=str(Path.cwd()), TERMINAL_TEMP_DIR=str(folder),
                      TZ="Asia/Shanghai")
    local._find_bash = lambda: str(shell)
    # The background dispatcher has its own launcher and must use the same boundary.
    def scope_argv(self, session, safe_command, unit_suffix, label):
        return [str(shell), "-c", safe_command]
    process_registry.ProcessRegistry._scope_argv = scope_argv
