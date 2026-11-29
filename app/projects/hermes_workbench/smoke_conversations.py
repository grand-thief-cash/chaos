"""Run native skills, plugins and conversations in the pinned Hermes container."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
from http.server import ThreadingHTTPServer
from uuid import uuid4

from fastapi.testclient import TestClient
from smoke_runtime import ModelFixture
from workbench import create_app
from native_runner import configured_extra_body

TRACKED = []


class HistoryFixture(ModelFixture):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        TRACKED.append({
            "messages": [row.get("content") for row in body.get("messages", []) if row.get("role") == "user"],
            "thinking": body.get("chat_template_kwargs", {}).get("enable_thinking"),
            "tools": [row["function"]["name"] for row in body.get("tools", [])],
        })
        messages = TRACKED[-1]["messages"]
        answer = "history-present" if any("native smoke first" in str(item) for item in messages[:-1]) else "first-answer"
        event = {"id": "chatcmpl-history", "model": "fixture-model", "created": int(time.time()),
                 "object": "chat.completion.chunk"}
        payloads = [
            {"choices": [{"index": 0, "delta": {"role": "assistant", "content": answer[:4]}, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {"content": answer[4:8]}, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {"content": answer[8:10]}, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {"content": answer[10:]}, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 5226, "completion_tokens": 17, "total_tokens": 5243,
                                      "prompt_tokens_details": {"cached_tokens": 1024}}},
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for payload in payloads:
            self.wfile.write(("data: " + json.dumps({**event, **payload}) + "\n\n").encode())
            self.wfile.flush()
            time.sleep(0.12)
        self.wfile.write(b"data: [DONE]\n\n")


def until(client, url, field, expected, attempts=100):
    for _ in range(attempts):
        response = client.get(url)
        if response.status_code != 200:
            raise AssertionError((url, response.status_code, response.text))
        value = response.json()
        if value[field] not in expected:
            return value
        time.sleep(.35)
    raise AssertionError((url, value))


def change(client, family, payload):
    operation = client.post("/extensions/" + family, json=payload)
    assert operation.status_code == 202, operation.text
    result = until(client, "/extension-operations/" + operation.json()["id"], "status", {"running"})
    assert result["status"] == "succeeded", result


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), HistoryFixture)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            token = "fixture-" + uuid4().hex
            launcher = root / "native-python"
            launcher.write_text('#!/bin/sh\nexec hermes-python "$@" 2>> "$HERMES_HOME/smoke.err"\n')
            launcher.chmod(0o700)
            with TestClient(create_app(root, token, str(launcher), warm=True,
                                       capabilities=Path(__file__).with_name("hermes-capabilities.json")), headers={"Authorization": f"Bearer {token}"}) as client:
                def checked(path):
                    value = client.get(path)
                    assert value.status_code == 200, (path, value.text,
                        (root / "hermes-profile/smoke.err").read_text(errors="replace") if
                            (root / "hermes-profile/smoke.err").exists() else '')
                    return value.json()
                skills = checked("/extensions/skills")["entries"]
                plugins = checked("/extensions/plugins")["entries"]
                catalog = checked("/extensions/skills?catalog=true")["entries"]
                assert skills and plugins and catalog, (len(skills), len(plugins), len(catalog))
                assert configured_extra_body("https://openrouter.ai/api/v1", "on") == {"reasoning": {"enabled": True}}
                assert configured_extra_body("https://openrouter.ai/api/v1", "off") == {"reasoning": {"enabled": False}}
                assert checked("/extensions/plugins?catalog=true")["entries"]
                plugin = root / "hermes-profile/plugins/leto-smoke-plugin"
                plugin.mkdir(parents=True)
                (plugin / "plugin.yaml").write_text(
                    chr(10).join(("name: leto-smoke-plugin", "version: 1.0.0", "description: Local smoke test plugin", "")))
                (plugin / "__init__.py").write_text(chr(10).join(("def register(ctx):", "    pass", "")))
                change(client, "plugins", {"action": "enable", "name": "leto-smoke-plugin"})
                assert next(row for row in checked("/extensions/plugins")["entries"]
                            if row["name"] == "leto-smoke-plugin")["status"] == "enabled"
                change(client, "plugins", {"action": "disable", "name": "leto-smoke-plugin"})
                assert next(row for row in checked("/extensions/plugins")["entries"]
                            if row["name"] == "leto-smoke-plugin")["status"] == "disabled"
                optional = next((row for row in catalog if row["name"] == "concept-diagrams"), None)
                assert optional, "Bundled optional skill missing"
                change(client, "skills", {"action": "install", "name": optional["key"]})
                assert any(row["name"] == "concept-diagrams" for row in checked("/extensions/skills")["entries"])
                change(client, "skills", {"action": "remove", "name": "concept-diagrams"})
                name = "leto-native-smoke"
                content = "---\nname: leto-native-smoke\ndescription: Smoke test instructions\n---\n\nUse only for this test.\n"
                change(client, "skills", {"action": "create", "name": name, "content": content})
                assert "Smoke test instructions" in checked("/extensions/skills/content?name=" + name)["content"]
                change(client, "skills", {"action": "disable", "name": name})
                assert next(row for row in checked("/extensions/skills")["entries"] if row["name"] == name)["enabled"] is False

                settings = client.get("/settings").json()
                connection = str(uuid4())
                settings.update(default_connection=connection, max_output_tokens=128, connections=[{
                    "id": connection, "name": "fixture", "model": "fixture-model", "context_length": 65536,
                    "base_url": f"http://127.0.0.1:{server.server_port}/v1", "mode": "hermes", "thinking": "off"}])
                assert client.put("/settings", json=settings).status_code == 200
                conversation = client.post("/conversations", json={"connection_id": connection}).json()["id"]
                for prompt, thinking, answer in (("native smoke first", "on", "first-answer"),
                                                  ("native smoke follow-up", "off", "history-present")):
                    response = client.post(f"/conversations/{conversation}/turns", json={"prompt": prompt, "thinking": thinking})
                    assert response.status_code == 202, response.text
                    run_id = response.json()["id"]
                    stream = client.get("/runs/" + run_id + "/stream")
                    result = until(client, "/runs/" + run_id, "status", {"running"})
                    log = root / "hermes-profile/smoke.err"
                    assert result["status"] == "succeeded" and result["output"] == answer, (
                        result, len(TRACKED), log.read_text(errors="replace")[-9000:] if log.exists() else "")
                    frames = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")]
                    partials = {frame["output"] for frame in frames if frame["status"] == "running"
                                and frame["output"] and frame["output"] != answer}
                    assert len(partials) >= 2 and all(answer.startswith(text) for text in partials), partials
                    assert result.get("context") == {"limit": 65536, "used": 5243, "remaining": 60293}, result
                    assert result.get("usage", {}).get("input") == 5226 and result["usage"]["output"] == 17, result
                    assert result["usage"]["cache_read"] == 1024, result
                    assert result["created_at"] <= result["first_output_at"] <= result["finished_at"], result
                    phases = {row["phase"] for row in result["activity"]}
                    assert {"setup", "agent_init", "preflight", "model_request", "first_output", "model_returned", "saving"} <= phases, phases
                    assert "text/event-stream" in stream.headers["content-type"] and "data:" in stream.text
                assert TRACKED[0]["thinking"] is True and TRACKED[-1]["thinking"] is False, TRACKED
                assert {"skill_view", "web_search", "web_extract"} <= set(TRACKED[-1]["tools"]), TRACKED
                current = checked("/conversations/" + conversation)
                assert len(current["turns"]) == 2
                assert client.patch("/conversations/" + conversation, json={"title": "Renamed"}).json()["title"] == "Renamed"
                assert client.delete("/conversations/" + conversation).json()["deleted"]
                manual = client.post("/runs", json={"prompt": "isolated manual smoke"})
                assert manual.status_code == 202, manual.text
                result = until(client, "/runs/" + manual.json()["id"], "status", {"running"})
                assert result["status"] == "succeeded" and result["output"] == "first-answer", result
                assert TRACKED[-1]["messages"] == ["isolated manual smoke"], TRACKED[-1]
                assert {"skill_view", "web_search", "web_extract"} <= set(TRACKED[-1]["tools"])
                change(client, "skills", {"action": "remove", "name": name})
                print(json.dumps({"native_skills": len(skills), "native_plugins": len(plugins), "official_skills": len(catalog),
                                  "two_turns": True, "SSE": True, "thinking_mapping": True, "skill_mutations": True}))
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
