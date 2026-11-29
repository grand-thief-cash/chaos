"""Exercise the Hermes CLI image inside an isolated container with a local protocol fixture."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

from fastapi.testclient import TestClient
from workbench import create_app

ANSWER = "hermes-workbench-native-smoke"
KEY = "native-smoke-key"
CALLS = []


class ModelFixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, payload, media_type="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", media_type)
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path != "/v1/models" or self.headers.get("Authorization") != "Bearer " + KEY:
            self.send_error(404)
            return
        self.reply(b'{"object":"list","data":[{"id":"fixture-model","object":"model"}]}')

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        CALLS.append({"path": self.path, "model": request.get("model"),
                      "auth": self.headers.get("Authorization") == "Bearer " + KEY,
                      "tools": [tool["function"]["name"] for tool in request.get("tools", [])]})
        if self.path != "/v1/chat/completions" or request.get("model") != "fixture-model":
            self.send_error(404)
            return
        common = {"id": "chatcmpl-smoke", "model": "fixture-model", "created": int(time.time())}
        if request.get("stream"):
            chunks = []
            for delta, reason in (({"role": "assistant", "content": ANSWER}, None), ({}, "stop")):
                chunk = {**common, "object": "chat.completion.chunk",
                         "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
                chunks.append(f"data: {json.dumps(chunk)}\n\n".encode())
            self.reply(b"".join(chunks) + b"data: [DONE]\n\n", "text/event-stream")
        else:
            result = {**common, "object": "chat.completion", "choices": [
                {"index": 0, "message": {"role": "assistant", "content": ANSWER}, "finish_reason": "stop"},
            ]}
            self.reply(json.dumps(result).encode())


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), ModelFixture)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with TemporaryDirectory() as directory:
            token = "fixture-" + uuid4().hex
            launcher = Path(directory) / "hermes-fixture-launcher"
            launcher.write_text('#!/bin/sh\nexec hermes-python "$@" 2> "$HERMES_HOME/fixture.log"\n')
            launcher.chmod(0o700)
            with TestClient(create_app(Path(directory), token, str(launcher)), headers={"Authorization": "Bearer " + token}) as client:
                settings = client.get("/settings").json()
                connection = str(uuid4())
                settings.update(default_connection=connection, timeout_seconds=35, connections=[{
                    "id": connection, "name": "fixture", "model": "fixture-model",
                    "base_url": f"http://127.0.0.1:{server.server_port}/v1",
                    "api_key": KEY, "context_length": 65536,
                }])
                assert client.put("/settings", json=settings).status_code == 200
                assert client.post(f"/connections/{connection}/check", json={}).json() == {"ok": True, "status": 200}
                submitted = client.post("/runs", json={"prompt": "Reply with the fixture answer."})
                assert submitted.status_code == 202, submitted.text
                run_id = submitted.json()["id"]
                for _ in range(90):
                    run = client.get(f"/runs/{run_id}").json()
                    if run["status"] != "running":
                        break
                    time.sleep(.5)
                if run["status"] != "succeeded":
                    import sys
                    for path in (Path(directory) / "runs" / run_id / "scratch" / "home").rglob("*.log"):
                        print(path.name, path.read_text(errors="replace")[-10000:], file=sys.stderr)
                assert run["status"] == "succeeded" and ANSWER in run["output"], (run, CALLS)
                assert CALLS and all(post["auth"] and not post["tools"] for post in CALLS), CALLS
                assert client.post(f"/runs/{run_id}/cleanup", json={}).json()["cleaned"] is True
                assert client.get(f"/runs/{run_id}/files/prompt.txt").status_code == 404
                assert ANSWER in client.get(f"/runs/{run_id}/files/answer.md").text
                print(json.dumps({"native_hermes": True, "provider_requests": CALLS, "cleanup": "passed"}))
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
