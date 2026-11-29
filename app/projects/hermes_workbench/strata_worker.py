"""Windows worker for one fixed RustingStrata executable and its local GGUF files."""
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import time
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

DIRECTORY = Path(r"D:\Softwares\rustingstrata")
EXECUTABLE = DIRECTORY / "rustingstrata-windows-x86_64.exe"
STATE = DIRECTORY / ".leto-strata"
MANAGED = STATE / "managed.json"
CONTROL_URL = "http://192.168.31.72:8083/leto-agent-api/strata/worker/sync"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MODEL_NAME = re.compile(r"[\w.-][\w .()+-]{0,190}\.gguf", re.ASCII)
HTTP = build_opener(ProxyHandler({}))
PROCESS_QUERY = (
    "Get-CimInstance Win32_Process -Filter "
    "\"Name='rustingstrata-windows-x86_64.exe'\" | "
    "Select-Object ProcessId, ExecutablePath, CommandLine, CreationDate | ConvertTo-Json -Compress"
)


def request(url, payload=None, token=None, timeout=4):
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(payload).encode() if payload is not None else None
    with HTTP.open(Request(url, data=data, headers=headers), timeout=timeout) as response:
        return json.load(response)


def stats(port):
    try:
        return request(f"http://127.0.0.1:{int(port)}/api/stats", timeout=2)
    except (OSError, ValueError):
        return {}


def processes():
    query = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); " + PROCESS_QUERY
    raw = subprocess.check_output(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", query],
        creationflags=NO_WINDOW, timeout=8, encoding="utf-8",
    ).strip()
    records = json.loads(raw) if raw else []
    if isinstance(records, dict):
        records = [records]
    return [row for row in records if str(row["ExecutablePath"]).casefold() == str(EXECUTABLE).casefold()
            and re.search(r"\sserve(?:\s|$)", row.get("CommandLine") or "")]


def model_files():
    return sorted(path.name for path in DIRECTORY.iterdir()
                  if MODEL_NAME.fullmatch(path.name) and path.is_file() and not path.is_symlink())[:200]


def valid(settings):
    model = settings.get("model", "")
    return (isinstance(model, str) and MODEL_NAME.fullmatch(model)
            and all(type(settings.get(name)) is int and lo <= settings[name] <= hi for name, lo, hi in
                    (("port", 1024, 65535), ("ctx", 2048, 1048576), ("parallel", 1, 32)))
            and type(settings.get("gpu")) is bool and settings.get("kv") in ("default", "q8"))


def actual_settings(record):
    command = record["CommandLine"]
    port_match = re.search(r"\s--addr\s+(?:0\.0\.0\.0|127\.0\.0\.1|192\.168\.31\.170):(\d+)(?:\s|$)", command)
    if not port_match:
        return None
    port = int(port_match[1])
    info = stats(port)
    if not info or info.get("loading") or info.get("unloaded"):
        return None
    name = str(info.get("model", "")) + ".gguf"
    value = {"model": name, "port": port, "ctx": info.get("ctx"), "parallel": info.get("slots"),
             "gpu": bool(re.search(r"\s--gpu(?:\s|$)", command)),
             "kv": "q8" if re.search(r"\s--kv\s+q8(?:\s|$)", command) else "default"}
    return value if valid(value) and name in model_files() else None


def snapshot(worker_id, result):
    running = processes()
    report = {"worker_id": worker_id, "state": "stopped", "files": model_files(), "result": result}
    if len(running) > 1:
        report["state"] = "multiple"
    elif running:
        row = running[0]
        try:
            owned = json.loads(MANAGED.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            owned = {}
        same = owned.get("pid") == row["ProcessId"] and owned.get("created") == row["CreationDate"]
        settings = actual_settings(row)
        report.update(state=("running" if settings else "starting") if same else "external",
                      pid=row["ProcessId"], active_settings=settings)
    return report, running


def stop(row):
    pid = row["ProcessId"]
    if row not in processes():
        return False
    os.kill(pid, signal.SIGTERM)
    for _ in range(30):
        if row not in processes():
            MANAGED.unlink(missing_ok=True)
            return True
        time.sleep(.25)
    return False


def launch(settings):
    if settings["model"] not in model_files():
        return "MODEL_MISSING"
    with socket.socket() as probe:
        probe.settimeout(.5)
        if probe.connect_ex(("127.0.0.1", settings["port"])) == 0:
            return "PORT_IN_USE"
    args = [str(EXECUTABLE), "serve", "--model", settings["model"], "--addr", f'0.0.0.0:{settings["port"]}',
            "--allowed-hosts", "192.168.31.170", "--ctx", str(settings["ctx"]),
            "--parallel", str(settings["parallel"])]
    if settings["gpu"]:
        args.append("--gpu")
    if settings["kv"] == "q8":
        args += ["--kv", "q8"]
    with (STATE / "model.out.log").open("wb") as out, (STATE / "model.err.log").open("wb") as err:
        child = subprocess.Popen(args, cwd=DIRECTORY, creationflags=NO_WINDOW, stdout=out, stderr=err)
    deadline = time.monotonic() + 85
    while time.monotonic() < deadline:
        if child.poll() is not None:
            return "FAILED_TO_START"
        observed = stats(settings["port"])
        if (observed.get("ctx") == settings["ctx"] and
                observed.get("model") == Path(settings["model"]).stem and
                not (observed.get("loading") or observed.get("unloaded"))):
            row = next((row for row in processes() if row["ProcessId"] == child.pid), None)
            if row:
                temporary = MANAGED.with_suffix(".next")
                temporary.write_text(json.dumps({"pid": child.pid, "created": row["CreationDate"]}), encoding="utf-8")
                temporary.replace(MANAGED)
                return "STARTED"
        time.sleep(2)
    child.terminate()
    child.wait(timeout=10)
    return "FAILED_TO_START"


def control(command, worker_id):
    settings = command["settings"]
    action = command["action"]
    if action not in {"start", "stop", "restart"} or not isinstance(settings, dict) or not valid(settings):
        return "INVALID_COMMAND"
    observed, running = snapshot(worker_id, None)
    if observed["state"] == "multiple":
        return "MULTIPLE_PROCESSES"
    if action != "stop" and settings["model"] not in model_files():
        return "MODEL_MISSING"
    if not running:
        return "STOPPED" if action == "stop" else launch(settings)
    if action == "start":
        return "ALREADY_RUNNING"
    previous = observed.get("active_settings")
    if not previous or (observed["state"] == "external" and (action != "restart" or command.get("take_over") is not True)):
        return "EXTERNAL_PROCESS"
    current = stats(previous["port"])
    if not current or current.get("loading") or current.get("busy") != 0:
        return "MODEL_BUSY"
    if not stop(running[0]):
        return "STOP_FAILED"
    if action == "stop":
        return "STOPPED"
    try:
        result = launch(settings)
    except (OSError, subprocess.SubprocessError):
        result = "FAILED_TO_START"
    if result != "STARTED" and launch(previous) == "STARTED":
        return "ROLLED_BACK"
    return result


def main():
    import msvcrt

    # A local lock is released automatically if the scheduled task exits.
    with (STATE / "worker.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return
        config = json.loads((STATE / "worker.json").read_text(encoding="utf-8-sig"))
        worker = str(uuid4())
        result = None
        while True:
            try:
                report, _ = snapshot(worker, result)
                response = request(CONTROL_URL, report, config["token"], timeout=8)
                command = response.get("command")
                if command and (not result or command["id"] != result["id"]):
                    try:
                        code = control(command, worker)
                    except (OSError, ValueError, subprocess.SubprocessError):
                        code = "FAILED_TO_START"
                    result = {"id": command["id"], "code": code}
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                with (STATE / "worker.log").open("a", encoding="utf-8") as log:
                    if log.tell() < 512 * 1024:
                        log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {type(error).__name__}\n")
            time.sleep(4)


if __name__ == "__main__":
    main()
