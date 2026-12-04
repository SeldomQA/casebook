"""One-shot local Agent diagnostics with an independently recorded tool receipt."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import shlex
import sys
import sqlite3
from threading import Event, Lock, Thread
import time
import uuid
from urllib.parse import urlsplit
from xml.etree import ElementTree

from .config import fcntl
from .contracts import AIError, endpoint, identifier, mapping
from .probes import codex_path, run_command, runner_entry


RESULT_SCHEMA = {
    "type": "object",
    "properties": {"receipt_id": {"type": "string"}},
    "required": ["receipt_id"],
    "additionalProperties": False,
}
ACTIVE = ("queued", "running", "cancelling")


class Diagnostics:
    def __init__(self, settings, http_operation):
        self.settings = settings
        self.http_operation = http_operation
        self.active = {}
        self.guard = Lock()

    @contextmanager
    def database(self):
        path = self.settings.path("executions.sqlite3")
        path.parent.mkdir(exist_ok=True)
        db = sqlite3.connect(path, timeout=3)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute("""CREATE TABLE IF NOT EXISTS diagnostics (
                    id TEXT PRIMARY KEY, request_key TEXT UNIQUE NOT NULL, request_hash TEXT NOT NULL,
                    state TEXT NOT NULL, created REAL NOT NULL, detail TEXT NOT NULL)""")
                db.execute("""CREATE TABLE IF NOT EXISTS diagnostic_events (
                    seq INTEGER PRIMARY KEY, diagnostic_id TEXT NOT NULL, state TEXT NOT NULL,
                    code TEXT NOT NULL, occurred REAL NOT NULL)""")
                yield db
        finally:
            db.close()

    def _transition(self, db, job_id, state, code, fields=None, expected=ACTIVE):
        row = db.execute("SELECT state, detail FROM diagnostics WHERE id = ?", (job_id,)).fetchone()
        if row is None or row["state"] not in expected:
            return False
        detail = json.loads(row["detail"])
        detail.update(fields or {})
        detail["code"] = code
        updated = db.execute(
            "UPDATE diagnostics SET state = ?, detail = ? WHERE id = ? AND state = ?",
            (state, json.dumps(detail), job_id, row["state"]),
        )
        if updated.rowcount != 1:
            return False
        db.execute("INSERT INTO diagnostic_events(diagnostic_id,state,code,occurred) VALUES (?,?,?,?)",
                   (job_id, state, code, time.time()))
        return True

    def start(self, payload, request_key, bridge_url):
        if fcntl is None:
            raise AIError("unsupported_platform", "Diagnostics require a POSIX host.", 501)
        mapping(payload, "Diagnostic request", ("agent_id", "tool_id", "revision"))
        agent_id = identifier(payload.get("agent_id"), "Agent ID")
        tool_id = identifier(payload.get("tool_id"), "Tool ID")
        if not request_key or len(request_key) > 128:
            raise AIError("invalid_request", "An idempotency key is required.")
        if urlsplit(bridge_url).scheme != "http":
            raise AIError("unsupported_transport", "The diagnostic bridge expects local HTTP.")
        shared, local, revision, _ = self.settings.read()
        if payload.get("revision") != revision:
            raise AIError("config_conflict", "Settings changed. Reload before running.", 409)
        agent = shared.get("agents", {}).get(agent_id)
        tool = shared.get("tools", {}).get(tool_id)
        if not agent or not tool or not agent.get("enabled", True) or not tool.get("enabled", True):
            raise AIError("entry_missing", "Choose an enabled Agent and tool.")
        executable = codex_path(local.get("agents", {}).get(agent_id, {}).get("executable"))
        if not executable:
            raise AIError("executable_missing", "Codex executable is unavailable.")
        if tool["kind"] == "http":
            address = endpoint(shared["environments"][tool["environment_ref"]], tool.get("health_path"))
            if not address or not self.http_operation(address, inspect_only=True):
                raise AIError("loopback_required", "Diagnostic HTTP operations require a registered loopback health path.")
            operation = lambda _stop, _directory: self.http_operation(address)
        else:
            python, target = runner_entry(self.settings.root, tool, local)
            operation = lambda stop, directory: self.run_tests(python, target, directory, stop)

        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        lock_path = self.settings.path("ai-diagnostics.lock")
        lock_path.parent.mkdir(exist_ok=True)
        with self.database() as db:
            previous = db.execute("SELECT id, request_hash FROM diagnostics WHERE request_key = ?",
                                  (request_key,)).fetchone()
        if previous:
            return self._existing(previous, digest)

        lease = lock_path.open("a")
        try:
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                with self.database() as db:
                    previous = db.execute("SELECT id, request_hash FROM diagnostics WHERE request_key = ?",
                                          (request_key,)).fetchone()
                if previous:
                    lease.close()
                    return self._existing(previous, digest)
                raise AIError("diagnostic_busy", "Another diagnostic is running.", 409) from None
            with self.database() as db:
                previous = db.execute("SELECT id, request_hash FROM diagnostics WHERE request_key = ?",
                                      (request_key,)).fetchone()
                if previous:
                    lease.close()
                    return self._existing(previous, digest)
                unresolved = db.execute(
                    "SELECT id FROM diagnostics WHERE state IN ('queued','running','cancelling','interrupted')"
                ).fetchall()
                if unresolved:
                    for row in unresolved:
                        self._transition(db, row["id"], "interrupted", "owner_lost")
                else:
                    job_id = uuid.uuid4().hex
                    directory = self.settings.path("diagnostics") / job_id
                    directory.parent.mkdir(exist_ok=True, mode=0o700)
                    directory.mkdir(mode=0o700)
                    detail = {"agent_id": agent_id, "tool_id": tool_id, "revision": revision, "code": "queued"}
                    (directory / "manifest.json").write_text(json.dumps(detail), encoding="utf-8")
                    db.execute("INSERT INTO diagnostics VALUES (?,?,?,?,?,?)",
                               (job_id, request_key, digest, "queued", time.time(), json.dumps(detail)))
                    db.execute("INSERT INTO diagnostic_events(diagnostic_id,state,code,occurred) VALUES (?,?,?,?)",
                               (job_id, "queued", "queued", time.time()))
            if unresolved:
                raise AIError("interrupted_diagnostic", "An interrupted diagnostic requires local cleanup before another run.", 409)
            session = {"token": secrets.token_urlsafe(32), "stop": Event(), "tool_id": tool_id,
                       "operation": operation, "directory": directory, "receipt": None,
                       "claimed": False, "accepting": True, "operation_done": Event()}
            session["operation_done"].set()
            with self.guard:
                self.active[job_id] = session
            try:
                Thread(target=self._work, args=(job_id, session, executable, bridge_url, lease),
                       daemon=True).start()
            except RuntimeError:
                with self.guard:
                    self.active.pop(job_id, None)
                with self.database() as db:
                    self._transition(db, job_id, "failed", "worker_start_failed")
                raise
            return job_id
        except BaseException:
            lease.close()
            raise

    @staticmethod
    def _existing(row, digest):
        if row["request_hash"] != digest:
            raise AIError("request_conflict", "This idempotency key belongs to another request.", 409)
        return row["id"]

    def _work(self, job_id, session, executable, bridge_url, lease):
        directory = session["directory"]
        state, reason = "failed", "diagnostic_error"
        try:
            with self.guard, self.database() as db:
                if not self._transition(db, job_id, "running", "agent_started", expected=("queued",)):
                    raise AIError("cancelled", "The diagnostic was cancelled before launch.")
            schema = directory / "result-schema.json"
            result = directory / "result.json"
            schema.write_text(json.dumps(RESULT_SCHEMA), encoding="utf-8")
            prompt = directory / "task.txt"
            command = shlex.join([sys.executable, "-m", "casebook.cli", "ai", "tool-call"])
            prompt.write_text(
                "Run the single registered local diagnostic operation. "
                f"Use the terminal tool to run `{command}` exactly once. "
                "Return only JSON with receipt_id from its response. Use no other tools.",
                encoding="utf-8",
            )
            env = os.environ.copy()
            env.update(CASEBOOK_DIAGNOSTIC_URL=bridge_url + "/" + job_id + "/tool-calls",
                       CASEBOOK_DIAGNOSTIC_TOKEN=session["token"])
            argv = [executable, "exec", "--skip-git-repo-check", "--sandbox", "read-only",
                    "--json", "--output-schema", str(schema), "--output-last-message", str(result), "-"]
            with prompt.open("rb") as stdin:
                code, _ = run_command(argv, directory, 120, limit=2 * 1024 * 1024,
                                      stdin=stdin, env=env, cancelled=session["stop"].is_set)
            if code:
                raise AIError("agent_exit", "The Agent returned a nonzero exit status.")
            if not result.is_file() or result.is_symlink() or result.stat().st_size > 16384:
                raise AIError("invalid_result", "The Agent did not return a valid result.")
            candidate = json.loads(result.read_text(encoding="utf-8"))
            receipt = session["receipt"]
            if not receipt or candidate != {"receipt_id": receipt["receipt_id"]}:
                raise AIError("receipt_missing", "The Agent result has no matching tool receipt.")
            state, reason = ("succeeded", "tool_verified") if receipt["ok"] else ("failed", "tool_failed")
        except AIError as exc:
            state, reason = "failed", exc.code
        except (OSError, ValueError, sqlite3.Error):
            state, reason = "failed", "diagnostic_error"
        finally:
            with self.guard:
                session["accepting"] = False
            session["operation_done"].wait()
            try:
                with self.guard, self.database() as db:
                    cancelled = session["stop"].is_set()
                    self._transition(db, job_id, "cancelled" if cancelled else state,
                                     "cancelled" if cancelled else reason,
                                     {"receipt": session["receipt"]})
                    self.active.pop(job_id, None)
            finally:
                lease.close()

    def call(self, job_id, token):
        import hmac
        with self.guard:
            session = self.active.get(job_id)
            if not session or not hmac.compare_digest(session["token"].encode(), token.encode()):
                raise AIError("unauthorized", "The diagnostic token is invalid.", 403)
            if session["stop"].is_set() or not session["accepting"]:
                raise AIError("cancelled", "The diagnostic is stopping.", 409)
            if session["receipt"]:
                return session["receipt"]
            if session["claimed"]:
                raise AIError("tool_busy", "The tool operation is already in flight.", 409)
            session["claimed"] = True
            session["operation_done"].clear()
        try:
            try:
                evidence = session["operation"](session["stop"], session["directory"])
            except AIError as error:
                evidence = {"ok": False, "code": error.code}
            except (OSError, ValueError):
                evidence = {"ok": False, "code": "tool_error"}
            receipt = {"receipt_id": uuid.uuid4().hex, "tool_id": session["tool_id"],
                       "recorded_at": time.time(), **evidence}
            (session["directory"] / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
            with self.guard, self.database() as db:
                session["receipt"] = receipt
                row = db.execute("SELECT state FROM diagnostics WHERE id = ?", (job_id,)).fetchone()
                self._transition(db, job_id, row["state"], "tool_completed", {"receipt": receipt})
            return receipt
        finally:
            session["operation_done"].set()

    def get(self, job_id):
        if not self.settings.path("executions.sqlite3").exists():
            raise AIError("diagnostic_missing", "Diagnostic not found.", 404)
        with self.database() as db:
            record = db.execute("SELECT * FROM diagnostics WHERE id = ?", (job_id,)).fetchone()
            if record is None:
                raise AIError("diagnostic_missing", "Diagnostic not found.", 404)
            events = db.execute("SELECT seq,state,code,occurred FROM diagnostic_events WHERE diagnostic_id = ? ORDER BY seq",
                                (job_id,)).fetchall()
        return {"id": job_id, "state": record["state"], "created": record["created"],
                **json.loads(record["detail"]), "events": [dict(event) for event in events]}

    def cancel(self, job_id):
        with self.guard:
            session = self.active.get(job_id)
            if session:
                with self.database() as db:
                    self._transition(db, job_id, "cancelling", "cancel_requested")
                session["stop"].set()
        return self.get(job_id)

    def acknowledge_interruption(self, job_id):
        """Release an interrupted diagnostic after a local operator checks its processes."""
        if fcntl is None or not self.settings.path("executions.sqlite3").exists():
            raise AIError("diagnostic_missing", "Diagnostic not found.", 404)
        with self.settings.path("ai-diagnostics.lock").open("a") as lease:
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise AIError("diagnostic_busy", "An active diagnostic still owns the lock.", 409) from None
            with self.database() as db:
                db.execute("BEGIN IMMEDIATE")
                if not self._transition(db, job_id, "cancelled", "interruption_acknowledged",
                                        expected=("queued", "running", "cancelling", "interrupted")):
                    raise AIError("diagnostic_missing", "No unresolved diagnostic has that ID.", 404)

    def run_tests(self, python, target, directory, stop):
        report = directory / "junit.xml"
        code, _ = run_command([str(python), "-m", "pytest", "-o", "xfail_strict=true", str(target), "--junitxml", str(report)],
                              self.settings.root, 45, cancelled=stop.is_set)
        if not report.is_file() or report.is_symlink() or report.stat().st_size > 2 * 1024 * 1024:
            raise AIError("invalid_report", "The runner report is missing or invalid.")
        raw = report.read_bytes()
        if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
            raise AIError("invalid_report", "The runner report cannot declare entities.")
        try:
            parsed = ElementTree.fromstring(raw)
        except ElementTree.ParseError:
            raise AIError("invalid_report", "The runner report contains invalid XML.") from None
        if parsed.tag not in ("testsuites", "testsuite"):
            raise AIError("invalid_report", "The runner report is not JUnit XML.")
        cases = list(parsed.iter("testcase"))
        counts = {status: 0 for status in ("passed", "failure", "error", "skipped")}
        for case in cases:
            status = next((tag for tag in ("error", "failure", "skipped") if case.find(tag) is not None), "passed")
            counts[status] += 1
        return {"ok": bool(cases) and code == 0 and counts["passed"] == len(cases),
                "counts": counts, "exit_code": code, "report_sha256": hashlib.sha256(raw).hexdigest()}
