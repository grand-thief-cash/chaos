"""Bridge the native Hermes tool to the private Windows project launcher."""
import argparse
import json
import os
from pathlib import Path
import socket
import socketserver
import subprocess


TOOLSET = "windows_project"
TOOL_NAME = "windows_project_exec"
MAX_REQUEST = 16 * 1024
MAX_RESPONSE = 700 * 1024
INSTRUCTION = (
    "For work on Windows host 192.168.31.170 or its D:/ drive, call windows_project_exec directly. "
    "For file discovery, reading JSON, selecting latest versions, or building a listing, use engine=python "
    "in the first call and send a Python 3 script. Put the directory in cwd using forward slashes, then start "
    "the script with 'from pathlib import Path' and use Path.cwd(). Use print() for the result and set "
    "export_name for a downloadable list. For example, cwd='D:/projects/example', engine='python', "
    "command='from pathlib import Path; print(*(p.name for p in Path.cwd().iterdir()), sep=chr(10))'. "
    "Use engine=cmd when the user asks for a specific CMD command. Do not use Linux terminal, SSH or SMB "
    "for the Windows host. If a call fails, inspect its exit status and stderr and change the command or engine. "
    "Never repeat an unchanged call just to gather the same output."
)


def encode(data):
    return (json.dumps(data, ensure_ascii=True) + "\n").encode()


def invoke(path, command, cwd=".", timeout=45, engine="cmd"):
    if type(timeout) is not int or not 1 <= timeout <= 120:
        return {"error": "The timeout must be 1–120 seconds"}
    payload = encode({"command": command, "cwd": cwd, "timeout": timeout, "engine": engine})
    if len(payload) > MAX_REQUEST:
        return {"error": "The command is too large"}
    try:
        with socket.socket(socket.AF_UNIX) as connection:
            connection.settimeout(timeout + 12)
            connection.connect(str(path))
            connection.sendall(payload)
            connection.shutdown(socket.SHUT_WR)
            with connection.makefile("rb") as result:
                raw = result.readline(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                return {"error": "The bridge response exceeded its limit"}
            return json.loads(raw)
    except (OSError, ValueError):
        return {"error": "The Windows project executor is unavailable"}


def register_tool(path: str):
    from artifact_storage import RunArtifacts
    from tools.registry import registry
    from tools import tool_search

    # Keep the native Windows tool directly callable. The generic deferred bridge
    # requires a second layer of JSON encoding for scripts and Windows paths.
    core_tool_names = tool_search._core_tool_names
    tool_search._core_tool_names = lambda: core_tool_names() | {TOOL_NAME}

    description = (
        r"Run a Windows CMD command or Python program on 192.168.31.170 in the authorized D:/ drive. "
        "Use this for listing, reading, editing or generating Windows project files. "
        "Optional export_name attaches the command's text output to the Leto conversation."
    )

    failed_calls = {}

    def handle(args, **_context):
        name = args.get("export_name")
        output_dir = Path.cwd() / "output"
        if name is not None:
            try:
                RunArtifacts.key("0" * 32, name)
                if not name.lower().endswith((".txt", ".md", ".csv", ".json", ".log")):
                    raise ValueError
                if not output_dir.is_dir():
                    return json.dumps({"error": "Leto artifact storage is not available"})
            except (TypeError, ValueError):
                return json.dumps({"error": "Provide a plain file name such as files.txt"})
        command = args.get("command")
        cwd = args.get("cwd", ".")
        engine = args.get("engine", "cmd")
        timeout = args.get("timeout", 45)
        if not all(isinstance(value, str) for value in (command, cwd, engine)) or engine not in {"cmd", "python"}:
            return json.dumps({"error": "Provide a command, a working directory, and the cmd or python engine"})
        call = (engine, cwd, command)
        if call in failed_calls:
            hint = "Try engine=python, set cwd separately, and use pathlib.Path.cwd() to read files." if engine == "cmd" else (
                "Use the reported stderr to correct the Python script or check the working directory."
            )
            return json.dumps({**failed_calls[call], "hint": "This exact call already failed. " + hint}, ensure_ascii=False)
        result = invoke(path, command, cwd, timeout, engine)
        if result.get("timed_out"):
            result["error"] = "Windows command timed out. Use a bounded script or a narrower working directory."
        elif result.get("exit_code") not in {None, 0}:
            result["error"] = "Windows command exited unsuccessfully. Check stderr and revise the command."
            if engine == "cmd":
                result["hint"] = "For project file work, switch to engine=python and use pathlib.Path.cwd()."
        if result.get("error") and result.get("exit_code") not in {None, 0}:
            failed_calls[call] = {key: result[key] for key in ("exit_code", "error", "stderr") if key in result}
        if name and result.get("exit_code") == 0:
            try:
                with (output_dir / name).open("x", encoding="utf-8", newline="") as artifact:
                    artifact.write(result["output"])
                result["attachment"] = name
            except OSError:
                result["attachment_error"] = "The output attachment could not be created"
        if len(result.get("output", "")) > 4200:
            result["output"] = result["output"][:4200]
            result["preview_truncated"] = True
        return json.dumps(result, ensure_ascii=False)

    registry.register(
        name=TOOL_NAME, toolset=TOOLSET, handler=handle, description=description, execution_timeout=140,
        schema={
            "name": TOOL_NAME, "description": description,
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Windows CMD command or Python source."},
                    "engine": {"type": "string", "enum": ["cmd", "python"], "description": "Use python for browsing files, JSON, filtering and exports. Use cmd for native Windows CMD commands."},
                    "cwd": {"type": "string", "description": r"Working directory on D:/ (for example D:/Softwares). Relative paths start at D:/projects."},
                    "timeout": {"type": "integer", "minimum": 1, "maximum": 120},
                    "export_name": {"type": "string", "description": "Optional file name for the command output attachment."},
                },
                "required": ["command", "engine"], "additionalProperties": False,
            },
        },
    )
    return TOOLSET


class WindowsBridge(socketserver.UnixStreamServer):
    # A single Windows job at a time prevents concurrent writes from this bridge.
    def __init__(self, path, key, known_hosts):
        self.ssh = [
            "/usr/bin/ssh", "-T", "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
            "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={known_hosts}",
            "-o", "ConnectTimeout=5", "-i", str(key), "Jarvis@192.168.31.170",
        ]
        super().__init__(str(path), WindowsRequest)
        os.chmod(path, 0o600)


class WindowsRequest(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(8)
        try:
            data = self.rfile.readline(MAX_REQUEST + 1)
            command = json.loads(data)
            timeout = command.get("timeout", 45)
            if len(data) > MAX_REQUEST or type(timeout) is not int or not 1 <= timeout <= 120:
                raise ValueError
            completed = subprocess.run(self.server.ssh, input=encode(command),
                                       capture_output=True, timeout=timeout + 8)
            if len(completed.stdout) > MAX_RESPONSE:
                result = {"error": "The Windows executor response exceeded its limit"}
            else:
                result = json.loads(completed.stdout)
                if not isinstance(result, dict):
                    raise ValueError
        except subprocess.TimeoutExpired:
            result = {"error": "The connection to the Windows executor timed out"}
        except (AttributeError, OSError, ValueError):
            result = {"error": "The Windows executor declined the request or is offline"}
        try:
            self.wfile.write(encode(result))
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--known-hosts", type=Path, required=True)
    args = parser.parse_args()
    if args.socket.is_socket():
        args.socket.unlink()
    with WindowsBridge(args.socket, args.key, args.known_hosts) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
