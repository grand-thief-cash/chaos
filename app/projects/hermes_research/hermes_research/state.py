from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import threading
import time
from .periods import now


class State:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        with self.connect() as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, idempotency TEXT UNIQUE NOT NULL,
                period TEXT NOT NULL, status TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, payload TEXT NOT NULL,
                not_before REAL NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS callbacks (
                cron_id INTEGER PRIMARY KEY, run_id TEXT NOT NULL,
                delivered INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt REAL NOT NULL DEFAULT 0, last_error TEXT, exec_type TEXT NOT NULL DEFAULT 'ASYNC');
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(callbacks)")}
            if "exec_type" not in columns:
                db.execute("ALTER TABLE callbacks ADD COLUMN exec_type TEXT NOT NULL DEFAULT 'ASYNC'")
            run_columns = {row[1] for row in db.execute("PRAGMA table_info(runs)")}
            if "not_before" not in run_columns:
                db.execute("ALTER TABLE runs ADD COLUMN not_before REAL NOT NULL DEFAULT 0")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def create(self, value: dict, idempotency: str) -> tuple[dict, bool]:
        with self.lock, self.connect() as db:
            existing = db.execute("SELECT payload FROM runs WHERE idempotency=?", (idempotency,)).fetchone()
            if existing:
                return json.loads(existing[0]), False
            db.execute("INSERT INTO runs(id,idempotency,period,status,created_at,updated_at,payload) VALUES(?,?,?,?,?,?,?)", (
                value["run_id"], idempotency, value["period"], value["status"],
                value["created_at"], value["updated_at"], json.dumps(value, ensure_ascii=False)))
        return value, True

    def get(self, run_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def has_control_pending(self):
        with self.connect() as db:
            return db.execute("SELECT 1 FROM runs WHERE status='control_pending' LIMIT 1").fetchone() is not None

    def save(self, value: dict):
        value["updated_at"] = now()
        with self.lock, self.connect() as db:
            db.execute("UPDATE runs SET status=?,updated_at=?,payload=?,not_before=? WHERE id=?", (
                value["status"], value["updated_at"], json.dumps(value, ensure_ascii=False), value.get("not_before", 0), value["run_id"]))

    def list(self, period: str | None = None) -> list[dict]:
        sql = "SELECT payload FROM runs"
        params = ()
        if period:
            sql += " WHERE period=?"
            params = (period,)
        # ISO timestamps use seconds; insertion order breaks ties for explicit reruns.
        sql += " ORDER BY created_at DESC, rowid DESC"
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute(sql, params)]

    def claim(self, now_ts=None) -> dict | None:
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM runs WHERE status IN ('queued','waiting_quota') AND not_before<=? ORDER BY created_at,rowid LIMIT 1", (time.time() if now_ts is None else now_ts,)).fetchone()
            if not row:
                return None
            value = json.loads(row[0])
            value["status"] = "running"
            value["updated_at"] = now()
            db.execute("UPDATE runs SET status='running',updated_at=?,payload=? WHERE id=?",
                       (value["updated_at"], json.dumps(value, ensure_ascii=False), value["run_id"]))
            return value

    def recover(self, max_attempts=2, workspace=None):
        for value in self.list():
            if value["status"] == "running":
                value["status"] = "queued"
                for item in value["items"]:
                    if item["status"] == "running":
                        item["interrupted_attempt"] = item.get("execution_count", item["attempts"])
                        if workspace:
                            self._recover_execution_context(value, item, workspace)
                        if item["attempts"] >= max_attempts:
                            if item.get("recovery_retries", 0) >= 1 and not item.get("reuse_execution_count"):
                                item["status"] = "failed"
                                item["error"] = "attempt interrupted again after bounded recovery retry"
                                continue
                            item["recovery_retries"] = 1
                            item["attempts"] -= 1
                        item["status"] = "queued"
                        item["error"] = "service restarted during attempt; resuming persisted result or bounded retry"
                self.save(value)

    def _recover_execution_context(self, run, item, workspace):
        from .executor import native_session
        folder = Path(workspace) / run["run_id"] / item["topic_id"] / f"attempt-{item['interrupted_attempt']}"
        evidence_path, report_path = folder / "execution.json", folder / "report.json"
        evidence = {}
        if evidence_path.is_file():
            try:
                evidence = json.loads(evidence_path.read_bytes())
            except (ValueError, OSError):
                evidence = {}
            item["resume_context_path"] = str(evidence_path)
        found = None if evidence.get("session_id") else native_session(folder, item.get("started_at", run["created_at"]))
        session_id = evidence.get("session_id") or (found or {}).get("session_id")
        if session_id:
            item["resume_session_id"] = session_id
        if report_path.is_file():
            item["partial_report_path"] = str(report_path)
            if evidence.get("exit_code") == 0 and not evidence.get("timed_out"):
                item["reuse_execution_count"] = item["interrupted_attempt"]
        if evidence and not item.get("reuse_execution_count"):
            item["restart_execution_path"] = str(evidence_path)

    def bind_callback(self, cron_id: int, run_id: str, exec_type="ASYNC"):
        if cron_id <= 0:
            raise ValueError("cronjob run_id must be a positive integer")
        with self.lock, self.connect() as db:
            existing = db.execute("SELECT run_id FROM callbacks WHERE cron_id=?", (cron_id,)).fetchone()
            if existing and existing[0] != run_id:
                raise ValueError("cronjob run is already bound to another research run")
            db.execute("INSERT OR IGNORE INTO callbacks(cron_id,run_id,exec_type) VALUES(?,?,?)", (cron_id, run_id, exec_type))

    def callbacks(self, due: float | None = None):
        with self.connect() as db:
            if due is None:
                rows = db.execute("SELECT * FROM callbacks WHERE delivered=0")
            else:
                rows = db.execute("SELECT * FROM callbacks WHERE delivered=0 AND next_attempt<=?", (due,))
            return [dict(row) for row in rows]

    def callback_result(self, cron_id, *, delivered=False, next_attempt=0, error=None):
        with self.lock, self.connect() as db:
            db.execute("UPDATE callbacks SET delivered=?,attempts=attempts+1,next_attempt=?,last_error=? WHERE cron_id=?",
                       (int(delivered), next_attempt, error, cron_id))
