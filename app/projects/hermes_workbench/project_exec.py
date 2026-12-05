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
    r"For requests involving 192.168.31.170 (Windows 170), D:\projects, or its subdirectories, "
    "call windows_project_exec. The ordinary terminal runs on Linux and cannot reach this host. "
    "The Windows tool runs CMD commands or Python 3 code at the project root by default. "
    r"Use Python for parsing JSON and filtering versioned directories, or dir /s /b for raw listings. Use forward slashes for Windows paths such as D:/projects on this host. "
    "Check the actual exit status and return the tool's findings. Do not try SSH or SMB yourself. "
    "If the user needs a long list as a file, supply export_name to attach the command output."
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
        r"Run a Windows CMD command or Python program on 192.168.31.170 in the authorized D:\projects tree. "
        "Use this for listing, reading, editing or generating Windows project files. "
        "Optional export_name attaches the command's text output to the Leto conversation."
    )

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
        result = invoke(path, args["command"], args.get("cwd", "."), args.get("timeout", 45), args.get("engine", "cmd"))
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
                    "engine": {"type": "string", "enum": ["cmd", "python"], "description": "Runtime, defaults to cmd."},
                    "cwd": {"type": "string", "description": r"Working directory inside D:\projects. Defaults to the root."},
                    "timeout": {"type": "integer", "minimum": 1, "maximum": 120},
                    "export_name": {"type": "string", "description": "Optional file name for the command output attachment."},
                },
                "required": ["command"], "additionalProperties": False,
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
