import json
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from workbench import create_app, read_json, write_json

from artifact_storage import RunArtifacts
from telemetry import describe_tool


class MemoryArtifactStore:
    def __init__(self):
        self.objects = {}
        self.available = True

    def put_bytes(self, key, data, media_type):
        if not self.available:
            raise OSError("storage offline")
        self.objects[key] = data

    def get_bytes(self, key):
        return self.objects[key]


class WorkbenchTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        launcher = self.root / "fake-hermes"
        launcher.write_text('#!/usr/bin/env python3\n' + textwrap.dedent('''
            import json, os, sys, time
            from pathlib import Path
            assert "HERMES_WORKBENCH_TOKEN" not in os.environ
            assert os.environ["OPENAI_BASE_URL"] == "https://example.test/v1"
            home = Path(os.environ["HERMES_HOME"])
            config = json.loads((home / "config.yaml").read_text())
            assert config["toolsets"] == ["bot_room"]
            prompt = Path(sys.argv[2]).read_text()
            if prompt == "wait":
                time.sleep(10)
            if prompt == "create report":
                assert "output/" in config["workbench"]["system_prompt"]
                Path("output/报告.md").write_text("# Report", encoding="utf-8")
                Path("temporary.json").write_text("{}")
                Path("output/link.md").symlink_to(Path("temporary.json").resolve())
            for command in ("printf hello", "curl -H 'Authorization: private-value' https://example.test"):
                print(json.dumps({"type": "tool_use", "name": "terminal", "input": {"command": command}}), flush=True)
                print(json.dumps({"type": "tool_result", "name": "terminal", "duration_ms": 75}), flush=True)
            print(json.dumps({"type": "text", "text": "there"}), flush=True)
            print(json.dumps({"type": "result", "text": "answer " + os.environ["OPENAI_API_KEY"], "exit_code": 0}))
        '''))
        launcher.chmod(0o700)
        token = "t" * 43
        self.headers = {"Authorization": f"Bearer {token}"}
        self.store = MemoryArtifactStore()
        context = TestClient(create_app(self.root / "state", token, str(launcher), worker_token="w" * 43,
                                        research_projection=self.root / "research" / "connection.json",
                                        artifacts=RunArtifacts(self.store), workspace_root=self.root,
                                        project_socket=self.root / "test.sock", project_token="p" * 43))
        self.client = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.settings = self.client.get("/settings", headers=self.headers).json()
        self.connection = str(uuid4())

    def configure(self):
        self.settings["connections"] = [{"id": self.connection, "name": "test",
                                         "model": "fixture", "base_url": "https://example.test/v1",
                                         "api_key": "fixture-secret"}]
        self.settings["default_connection"] = self.connection
        response = self.client.put("/settings", headers=self.headers, json=self.settings)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def await_run(self, run_id):
        result = {}
        for _ in range(150):
            result = self.client.get(f"/runs/{run_id}", headers=self.headers).json()
            if result["status"] != "running":
                return result
            time.sleep(.04)
        self.fail(f"run did not finish: {result}")

    def test_native_tool_observations_report_safe_details(self):
        values = {"data": {"web": [
            {"url": "https://example.test/report?access_token=abc", "title": "Report"},
            {"url": "javascript:alert(1)", "title": "Ignore"},
            {"url": "https://name:password@example.test/reject"},
        ]}}
        web = describe_tool("web_search", {"query": "weekly update"}, values, None)
        self.assertEqual(web["query"], "weekly update")
        self.assertEqual(web["sources"], [{"url": "https://example.test/report", "title": "Report", "error": None}])
        skill = describe_tool("skill_view", {"name":"short", "file_path":"reference.md"}, {"name":"full-skill"}, None)
        self.assertEqual(skill, {"skill": "full-skill", "skill_file": "reference.md"})
        cli = describe_tool("terminal", {"command":"printf hello"}, {
            "output":"hello" + chr(10) + "Authorization: private" + chr(10) + "visible", "exit_code":0}, None)
        self.assertEqual(cli["exit_code"], 0)
        self.assertNotIn("private", cli["output"])
        hidden = describe_tool("terminal", {"command":"export API_KEY=secret"}, {"output":"sensitive"}, None)
        self.assertTrue(hidden["command_hidden"])
        self.assertNotIn("output", hidden)
        self.assertEqual(describe_tool("mcp_reader_search", {}, None, None, mcp_server="reader"), {
            "mcp": True, "server": "reader",
        })

    def test_settings_revision_and_credential_binding(self):
        self.assertEqual(self.client.get("/settings").status_code, 401)
        public = self.configure()
        self.assertTrue(public["connections"][0].pop("has_key"))
        self.assertNotIn("api_key", public["connections"][0])
        self.assertEqual(self.client.put("/settings", headers=self.headers, json=self.settings).status_code, 409)
        public["connections"][0]["base_url"] = "https://different.test/v1"
        response = self.client.put("/settings", headers=self.headers, json=public)
        self.assertEqual(response.json()["detail"], "REENTER_KEY_FOR_NEW_ENDPOINT")

    def test_weekly_report_uses_saved_connection_without_returning_its_key(self):
        settings = self.configure()
        settings["connections"][0].pop("has_key")
        settings["research_connection"] = self.connection
        result = self.client.put("/settings", headers=self.headers, json=settings)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["research_connection"], self.connection)
        self.assertNotIn("fixture-secret", result.text)
        export = self.root / "research" / "connection.json"
        self.assertEqual(read_json(export)["api_key"], "fixture-secret")
        self.assertEqual(export.stat().st_mode & 0o777, 0o600)

    def test_execute_and_clean_up(self):
        self.configure()
        response = self.client.post("/runs", headers=self.headers, json={"prompt": "hello"})
        self.assertEqual(response.status_code, 202, response.text)
        run_id = response.json()["id"]
        result = self.await_run(run_id)
        self.assertEqual(result["status"], "succeeded", result)
        self.assertEqual(result["output"], "answer [已隐藏]")
        commands = [event for event in result["activity"] if event["phase"] == "tool_use"]
        self.assertEqual(commands[0]["command"], "printf hello")
        self.assertTrue(commands[1]["command_hidden"])
        self.assertNotIn("private-value", json.dumps(result))
        self.assertIn(75, [event.get("duration_ms") for event in result["activity"]])
        self.assertEqual(self.client.post(f"/runs/{run_id}/cleanup", headers=self.headers, json={}).json(),
                         {"cleaned": True})
        self.assertEqual(self.client.get(f"/runs/{run_id}/files/prompt.txt", headers=self.headers).status_code, 404)
        self.assertEqual(self.client.get(f"/runs/{run_id}/files/answer.md", headers=self.headers).text,
                         "answer [已隐藏]")
        self.assertEqual(self.client.post(f"/runs/{run_id}/cleanup", headers=self.headers, json={}).json(),
                         {"cleaned": False})

    def test_artifacts_retry_and_survive_temporary_cleanup(self):
        self.configure()
        self.store.available = False
        response = self.client.post("/runs", headers=self.headers, json={"prompt": "create report"})
        run_id = response.json()["id"]
        record = self.await_run(run_id)
        self.assertEqual(record["status"], "succeeded", record)
        self.assertEqual(record["artifact_error"], "ARTIFACT_STORE_UNAVAILABLE")
        self.assertFalse((self.root / "state" / "runs" / run_id / "scratch").exists())

        self.store.available = True
        retry = self.client.post(f"/runs/{run_id}/artifacts/retry", headers=self.headers, json={})
        record = retry.json()
        self.assertEqual(record["artifact_error"], "ARTIFACT_REJECTED")
        self.assertIn({"name": "报告.md", "bytes": 8, "preview": True}, record["artifacts"])
        self.assertEqual(self.store.objects, {f"runs/{run_id}/报告.md": b"# Report"})
        self.assertFalse((self.root / ("leto-turn-" + run_id)).exists())

        self.client.post(f"/runs/{run_id}/cleanup", headers=self.headers, json={}).raise_for_status()
        report = self.client.get(f"/runs/{run_id}/files/报告.md", headers=self.headers)
        self.assertEqual(report.text, "# Report")
        self.assertIn("attachment", report.headers["content-disposition"])
        self.assertEqual(self.client.get(f"/runs/{run_id}/files/link.md", headers=self.headers).status_code, 404)

    def test_writes_and_artifacts_in_private_windows_conversation_are_hidden(self):
        self.configure()
        project = {"Authorization": "Bearer " + "p" * 43}
        conversation = self.client.post("/conversations", headers=project, json={}).json()
        conv = "/conversations/" + conversation["id"]
        self.assertTrue(conversation["project_exec"])
        self.assertEqual(self.client.get("/conversations", headers=self.headers).json(), [])
        self.assertEqual(self.client.get(conv, headers=self.headers).status_code, 404)
        self.assertEqual(self.client.post(conv + "/turns", headers=self.headers,
                                          json={"prompt": "ignored"}).status_code, 404)
        run_id = self.client.post(conv + "/turns", headers=project, json={"prompt": "hello"}).json()["id"]
        self.assertEqual(self.client.get(f"/runs/{run_id}", headers=self.headers).status_code, 404)
        self.assertEqual(self.client.get(f"/runs/{run_id}/stream", headers=self.headers).status_code, 404)
        self.assertEqual(self.client.get(f"/runs/{run_id}/files/answer.md", headers=self.headers).status_code, 404)
        self.assertTrue(self.client.get(f"/runs/{run_id}", headers=project).json()["project_exec"])

    def test_active_run_is_protected_and_cancellable(self):
        self.configure()
        run_id = self.client.post("/runs", headers=self.headers, json={"prompt": "wait"}).json()["id"]
        self.assertEqual(self.client.post(f"/runs/{run_id}/cleanup", headers=self.headers, json={}).status_code, 409)
        self.assertEqual(self.client.post("/runs", headers=self.headers, json={"prompt": "wait"}).status_code, 409)
        self.assertEqual(self.client.post(f"/runs/{run_id}/cancel", headers=self.headers, json={}).status_code, 200)
        self.assertEqual(self.await_run(run_id)["status"], "cancelled")

    def test_cleanup_expired_leaves_recent_work_and_preserves_results(self):
        self.configure()
        headers = self.headers
        expired = self.client.post("/runs", headers=headers, json={"prompt": "expired"}).json()["id"]
        self.assertEqual(self.await_run(expired)["status"], "succeeded")
        metadata = self.root / "state" / "runs" / expired / "run.json"
        record = read_json(metadata)
        record["finished_at"] -= 8 * 86400
        write_json(metadata, record)
        recent = self.client.post("/runs", headers=headers, json={"prompt": "recent"}).json()["id"]
        self.assertEqual(self.await_run(recent)["status"], "succeeded")
        response = self.client.post("/storage/cleanup", headers=headers, json={})
        self.assertEqual(response.json()["cleaned"], 1)
        self.assertEqual(self.client.get(f"/runs/{expired}/files/prompt.txt", headers=headers).status_code, 404)
        self.assertEqual(self.client.get(f"/runs/{expired}/files/answer.md", headers=headers).status_code, 200)
        self.assertEqual(self.client.get(f"/runs/{recent}/files/prompt.txt", headers=headers).status_code, 200)

    def test_strata_controls_are_scoped_to_the_connected_worker(self):
        worker_id = str(uuid4())
        report = {"worker_id": worker_id, "state": "external", "pid": 123}
        path = "/strata/worker/sync"
        worker_headers = {"Authorization": "Bearer " + "w" * 43}
        self.assertEqual(self.client.post(path, headers=self.headers, json=report).status_code, 401)
        self.assertEqual(self.client.post(path, headers=worker_headers, json=report).json(), {"command": None})
        settings = self.client.get("/strata", headers=self.headers).json()["settings"]
        settings.update(ctx=65536, kv="q8")
        saved = self.client.put("/strata", headers=self.headers, json=settings)
        self.assertEqual(saved.status_code, 200)
        attempt = self.client.post("/strata/control", headers=self.headers, json={"action": "restart"})
        self.assertEqual(attempt.json()["detail"], "EXTERNAL_PROCESS")
        approved = self.client.post("/strata/control", headers=self.headers, json={"action": "restart", "take_over": True})
        self.assertEqual(approved.status_code, 202)
        received = self.client.post(path, headers=worker_headers, json=report).json()["command"]
        self.assertEqual((received["settings"]["ctx"], received["settings"]["kv"]), (65536, "q8"))
        report.update(state="running", result={"id": received["id"], "code": "STARTED"})
        self.assertEqual(self.client.post(path, headers=worker_headers, json=report).json(), {"command": None})
        self.assertEqual(self.client.get("/strata", headers=self.headers).json()["result"]["code"], "STARTED")

    def test_proxy_access_requires_published_host_and_browser_origin(self):
        context = TestClient(create_app(self.root / "proxy-test", "x" * 43, trusted_proxy="testclient"))
        with context as client:
            endpoint = "/settings"
            host = {"Host": "192.168.31.72"}
            self.assertEqual(client.get(endpoint, headers=host).status_code, 200)
            self.assertEqual(client.get(endpoint, headers={"Host": "unexpected.local"}).status_code, 403)
            self.assertEqual(client.get(endpoint, headers={**host, "Sec-Fetch-Site": "cross-site"}).status_code, 403)
            self.assertEqual(client.get(endpoint, headers={**host, "Origin": "http://malicious.invalid"}).status_code, 403)

    def test_short_context_connection_streams_without_starting_hermes(self):
        from http.server import ThreadingHTTPServer
        from threading import Thread
        from smoke_runtime import ANSWER, ModelFixture

        server = ThreadingHTTPServer(("127.0.0.1", 0), ModelFixture)
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            self.settings["connections"] = [{"id": self.connection, "name": "Local 20K",
                                             "model": "fixture-model", "mode": "direct",
                                             "base_url": f"http://127.0.0.1:{server.server_port}/v1",
                                             "context_length": 20000}]
            self.settings["default_connection"] = self.connection
            self.assertEqual(self.client.put("/settings", headers=self.headers, json=self.settings).status_code, 200)
            submitted = self.client.post("/runs", headers=self.headers, json={"prompt": "hello"})
            result = self.await_run(submitted.json()["id"])
            self.assertEqual((result["status"], result["mode"], result["output"]), ("succeeded", "direct", ANSWER))
        finally:
            server.shutdown()
            server.server_close()
