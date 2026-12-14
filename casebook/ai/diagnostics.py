"""One-shot local Agent diagnostics with an independently recorded tool receipt."""

from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
from threading import Event, Lock, Thread
import time
import uuid
from urllib.parse import urlsplit
from xml.etree import ElementTree

from .adapters import AGENTS
from .config import fcntl
from .contracts import AIError, endpoint, identifier, mapping
from .probes import agent_path, run_command, runner_entry
from .operations import RegisteredTool, registered_http, validate_inputs


RESULT_SCHEMA = {
    "type": "object",
    "properties": {"receipt_id": {"type": "string"}},
    "required": ["receipt_id"],
    "additionalProperties": False,
}
ACTIVE = ("queued", "running", "cancelling")


class Diagnostics:
    """Coordinate readiness checks with durable state and independently recorded tool receipts."""

    def __init__(self, settings, http_operation):
        self.settings = settings
        self.http_operation = http_operation
        self.active = {}
        self.guard = Lock()

    @contextmanager
    def database(self):
        """Open a transactional diagnostic database and ensure both state and event tables exist."""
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
        """Compare the current state before updating metadata and appending an event in one transaction."""
        row = db.execute(
            "SELECT state, detail FROM diagnostics WHERE id = ?", (job_id,)).fetchone()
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
        """Validate an idempotent readiness request and reserve the project execution lease."""
        if fcntl is None:
            raise AIError("unsupported_platform",
                          "Diagnostics require a POSIX host.", 501)
        mapping(payload, "Diagnostic request", ("agent_id", "tool_id",
                "revision", "operation_id", "environment_ref", "inputs", "template"))
        agent_id = identifier(payload.get("agent_id"), "Agent ID")
        tool_id = identifier(payload.get("tool_id"), "Tool ID")
        if not request_key or len(request_key) > 128:
            raise AIError("invalid_request", "An idempotency key is required.")
        if urlsplit(bridge_url).scheme != "http":
            raise AIError("unsupported_transport",
                          "The diagnostic bridge expects local HTTP.")
        shared, local, revision, _ = self.settings.read()
        if payload.get("revision") != revision:
            raise AIError("config_conflict",
                          "Settings changed. Reload before running.", 409)
        agent = shared.get("agents", {}).get(agent_id)
        tool = shared.get("tools", {}).get(tool_id)
        if not agent or not tool or not agent.get("enabled", True) or not tool.get("enabled", True):
            raise AIError("entry_missing", "Choose an enabled Agent and tool.")
        executable = agent_path(agent["adapter"], local.get("agents", {}).get(
            agent_id, {}).get("executable"))
        if not executable:
            raise AIError("executable_missing",
                          "The Agent executable is unavailable.")
        if payload.get("template", "readiness") != "readiness":
            raise AIError("invalid_template",
                          "The diagnostic template is unsupported.")
        adapter = AGENTS[agent["adapter"]]
        environment_ref = tool.get("environment_ref")
        if payload.get("environment_ref", environment_ref) != environment_ref:
            raise AIError("invalid_environment",
                          "The tool is bound to a different environment.")
        inputs = payload.get("inputs", {})
        explicit = payload.get("operation_id")
        if tool["kind"] == "http":
            environment = shared["environments"][environment_ref]
            if explicit is not None:
                action = registered_http(
                    explicit, tool, shared, local, inputs, self.http_operation)
                if action.effect != "read":
                    raise AIError(
                        "invalid_operation", "Readiness diagnostics require a read-only operation.")
            else:
                address = endpoint(environment, tool.get("health_path"))
                if not address or not self.http_operation(address, inspect_only=True):
                    raise AIError(
                        "loopback_required", "A registered loopback health path is required.")
                action = RegisteredTool("health", environment_ref, "read", {},
                                        lambda _params, _directory, _stop: self.http_operation(address))
        else:
            if explicit not in (None, "run"):
                raise AIError("invalid_operation",
                              "Choose the runner's run operation.")
            python, target = runner_entry(self.settings.root, tool, local)
            expected = local["entrypoints"][tool["entrypoint_ref"]].get(
                "expected_tests", [])
            action = RegisteredTool("run", None, "local_test", {},
                                    lambda _params, directory, stop: self.run_tests(
                                        python, target, directory, stop, expected, lease.fileno()))
        validate_inputs(action.parameters, inputs)

        digest = hashlib.sha256(json.dumps(
            payload, sort_keys=True).encode()).hexdigest()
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
                raise AIError("diagnostic_busy",
                              "Another diagnostic is running.", 409) from None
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
                        self._transition(
                            db, row["id"], "interrupted", "owner_lost")
                else:
                    job_id = uuid.uuid4().hex
                    directory = self.settings.path("diagnostics") / job_id
                    directory.parent.mkdir(exist_ok=True, mode=0o700)
                    directory.mkdir(mode=0o700)
                    detail = {"agent_id": agent_id, "tool_id": tool_id, "revision": revision, "code": "queued",
                              "operation_id": action.name, "environment_ref": action.environment,
                              "effect": action.effect, "template": "readiness",
                              "agent_adapter": agent["adapter"], "tool_kind": tool["kind"],
                              "protocol_version": 1, "declared_capabilities": asdict(adapter.capabilities),
                              "artifact_ids": ["manifest"]}
                    (directory / "manifest.json").write_text(json.dumps(detail),
                                                             encoding="utf-8")
                    db.execute("INSERT INTO diagnostics VALUES (?,?,?,?,?,?)",
                               (job_id, request_key, digest, "queued", time.time(), json.dumps(detail)))
                    db.execute("INSERT INTO diagnostic_events(diagnostic_id,state,code,occurred) VALUES (?,?,?,?)",
                               (job_id, "queued", "queued", time.time()))
            if unresolved:
                raise AIError("interrupted_diagnostic",
                              "An interrupted diagnostic requires local cleanup before another run.", 409)
            session = {"token": secrets.token_urlsafe(32), "stop": Event(), "tool_id": tool_id,
                       "operation": action, "directory": directory, "receipt": None, "inputs": inputs,
                       "adapter": adapter, "expires": time.monotonic() + 150,
                       "call_digest": None, "claimed": False, "accepting": True, "operation_done": Event()}
            session["operation_done"].set()
            with self.guard:
                self.active[job_id] = session
            try:
                Thread(target=self._work, args=(job_id, session, executable, lease),
                       daemon=True).start()
            except RuntimeError:
                with self.guard:
                    self.active.pop(job_id, None)
                with self.database() as db:
                    self._transition(db, job_id, "failed",
                                     "worker_start_failed")
                raise
            return job_id
        except BaseException:
            lease.close()
            raise

    @staticmethod
    def _existing(row, digest):
        """Reuse an idempotent request only when its payload fingerprint matches."""
        if row["request_hash"] != digest:
            raise AIError(
                "request_conflict", "This idempotency key belongs to another request.", 409)
        return row["id"]

    def _work(self, job_id, session, executable, lease):
        """Run the Agent receipt handshake and finalize state after in-flight tool calls finish."""
        directory = session["directory"]
        state, reason = "failed", "diagnostic_error"
        agent_version = None
        try:
            with self.guard, self.database() as db:
                if not self._transition(db, job_id, "running", "agent_started", expected=("queued",)):
                    raise AIError(
                        "cancelled", "The diagnostic was cancelled before launch.")
            agent_version = session["adapter"].probe(
                directory, {}, {"executable": executable}).version
            action = session["operation"]
            binding = {"tool_id": session["tool_id"], "operation_id": action.name,
                       "inputs": session["inputs"], "call_id": job_id}
            prompt = ("Call the Casebook diagnostic MCP tool run_registered_operation exactly once with no arguments. "
                      "Return only JSON with receipt_id from its response.")
            environment = {"PYTHONPATH": str(
                Path(__file__).resolve().parents[2])}
            bridge_done = Event()

            def serve_mcp_call():
                """Serve one task-local MCP request through the same authorized receipt gateway."""
                marker = directory / "mcp-request"
                while not bridge_done.wait(.05):
                    if marker.is_symlink() or not marker.is_file():
                        continue
                    try:
                        reply = self.call(job_id, session["token"], binding)
                        value = {"receipt_id": reply["receipt_id"]}
                    except (AIError, OSError):
                        value = {"error": "tool_unavailable"}
                    temp = directory / "mcp-reply.tmp"
                    with temp.open("x", encoding="utf-8") as handle:
                        json.dump(value, handle)
                    os.replace(temp, directory / "mcp-reply.json")
                    return

            bridge_worker = Thread(target=serve_mcp_call, daemon=True)

            def emit(code):
                """Append normalized Agent events only while the diagnostic is running."""
                with self.database() as db:
                    db.execute(
                        """INSERT INTO diagnostic_events(diagnostic_id,state,code,occurred)
                           SELECT id,state,?,? FROM diagnostics WHERE id = ? AND state = 'running'""",
                        (code, time.time(), job_id),
                    )

            bridge_worker.start()
            try:
                candidate = session["adapter"].execute(
                    executable, directory, prompt, RESULT_SCHEMA, environment,
                    session["stop"].is_set, emit, run=run_command, lease_fd=lease.fileno(),
                )
            finally:
                bridge_done.set()
                bridge_worker.join()
                (directory / "mcp-request").unlink(missing_ok=True)
                (directory / "mcp-reply.json").unlink(missing_ok=True)
            receipt = session["receipt"]
            if not receipt or candidate != {"receipt_id": receipt["receipt_id"]}:
                raise AIError("receipt_missing",
                              "The Agent result has no matching tool receipt.")
            state, reason = ("succeeded", "tool_verified") if receipt["ok"] else (
                "failed", "tool_failed")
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
                                     {"receipt": session["receipt"], "agent_version": agent_version,
                                      "finished_at": time.time()})
                    self.active.pop(job_id, None)
            finally:
                lease.close()

    def call(self, job_id, token, payload=None):
        """Authorize and deduplicate the bound tool call before recording its independent receipt."""
        import hmac
        with self.guard:
            session = self.active.get(job_id)
            if not session or not hmac.compare_digest(session["token"].encode(), token.encode()):
                raise AIError("unauthorized",
                              "The diagnostic token is invalid.", 403)
            if time.monotonic() >= session["expires"]:
                raise AIError(
                    "expired", "The diagnostic token has expired.", 403)
            operation = session["operation"]
            if payload:
                mapping(payload, "Tool call", ("tool_id",
                        "operation_id", "inputs", "call_id"))
                if payload.get("tool_id") != session["tool_id"] or payload.get("operation_id") != operation.name:
                    raise AIError(
                        "unauthorized", "This operation is outside the diagnostic scope.", 403)
                call_id = payload.get("call_id")
                if not isinstance(call_id, str) or not call_id or len(call_id) > 128:
                    raise AIError("invalid_request",
                                  "A bounded call ID is required.")
                requested = payload.get("inputs")
            else:
                if session["inputs"]:
                    raise AIError("invalid_inputs",
                                  "This operation requires the bound inputs.")
                call_id, requested = job_id, {}
            validate_inputs(operation.parameters, requested)
            call_digest = hashlib.sha256(json.dumps(
                [call_id, requested], sort_keys=True).encode()).hexdigest()
            if requested != session["inputs"]:
                raise AIError(
                    "unauthorized", "Tool inputs differ from the approved diagnostic.", 403)
            if session["call_digest"] is not None and session["call_digest"] != call_digest:
                raise AIError(
                    "call_conflict", "This diagnostic has already claimed a different call.", 409)
            if session["stop"].is_set() or not session["accepting"]:
                raise AIError("cancelled", "The diagnostic is stopping.", 409)
            if session["receipt"]:
                return session["receipt"]
            if session["claimed"]:
                raise AIError(
                    "tool_busy", "The tool operation is already in flight.", 409)
            session["claimed"] = True
            session["call_digest"] = call_digest
            session["operation_done"].clear()
        try:
            try:
                evidence = operation.execute(
                    requested, session["directory"], session["stop"])
            except AIError as error:
                evidence = {"ok": False, "code": error.code}
            except (OSError, ValueError):
                evidence = {"ok": False, "code": "tool_error"}
            receipt = {"receipt_id": uuid.uuid4().hex, "tool_id": session["tool_id"],
                       "recorded_at": time.time(), "operation_id": operation.name,
                       "environment_ref": operation.environment, "call_id": call_id, **evidence}
            (session["directory"] /
             "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
            with self.guard, self.database() as db:
                session["receipt"] = receipt
                row = db.execute(
                    "SELECT state FROM diagnostics WHERE id = ?", (job_id,)).fetchone()
                self._transition(db, job_id, row["state"], "tool_completed", {
                    "receipt": receipt, "artifact_ids": ["manifest", "receipt"],
                })
            return receipt
        finally:
            session["operation_done"].set()

    def mark_interrupted(self, job_id):
        """Mark an active record interrupted only after confirming its lease is unowned."""
        if fcntl is None:
            return
        with self.settings.path("ai-diagnostics.lock").open("a") as lease:
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            with self.database() as db:
                self._transition(db, job_id, "interrupted", "owner_lost")

    def get(self, job_id, after=0):
        """Return diagnostic state plus events newer than the supplied sequence cursor."""
        if not self.settings.path("executions.sqlite3").exists():
            raise AIError("diagnostic_missing", "Diagnostic not found.", 404)
        with self.database() as db:
            record = db.execute(
                "SELECT * FROM diagnostics WHERE id = ?", (job_id,)).fetchone()
            if record is None:
                raise AIError("diagnostic_missing",
                              "Diagnostic not found.", 404)
            events = db.execute(
                "SELECT seq,state,code,occurred FROM diagnostic_events WHERE diagnostic_id = ? AND seq > ? ORDER BY seq",
                (job_id, after),
            ).fetchall()
        return {"id": job_id, "state": record["state"], "created": record["created"],
                **json.loads(record["detail"]), "events": [dict(event) for event in events]}

    def verified(self, revision, key):
        """Return the latest successful checks matching the current configuration revision."""
        if not self.settings.path("executions.sqlite3").exists():
            return {}
        with self.database() as db:
            rows = db.execute("""SELECT id, detail FROM diagnostics
                WHERE state = 'succeeded' AND json_extract(detail, '$.revision') = ?
                ORDER BY created DESC""", (revision,)).fetchall()
        verified = {}
        for row in rows:
            detail = json.loads(row["detail"])
            entry_id = detail.get(key)
            if entry_id and entry_id not in verified:
                verified[entry_id] = {field: detail.get(field) for field in (
                    "agent_id", "agent_version", "tool_id", "operation_id", "environment_ref", "finished_at",
                )} | {"diagnostic_id": row["id"]}
        return verified

    def cancel(self, job_id):
        """Signal an active session to stop and persist its cancelling state."""
        with self.guard:
            session = self.active.get(job_id)
            if session:
                with self.database() as db:
                    self._transition(db, job_id, "cancelling",
                                     "cancel_requested")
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
                raise AIError(
                    "diagnostic_busy", "An active diagnostic still owns the lock.", 409) from None
            with self.database() as db:
                db.execute("BEGIN IMMEDIATE")
                if not self._transition(db, job_id, "cancelled", "interruption_acknowledged",
                                        expected=("queued", "running", "cancelling", "interrupted")):
                    raise AIError("diagnostic_missing",
                                  "No unresolved diagnostic has that ID.", 404)

    def run_tests(self, python, target, directory, stop, expected=(), lease_fd=None):
        """Verify JUnit outcomes against pytest collection, expected tests, and expected failures."""
        report = directory / "junit.xml"
        collection = directory / "pytest-collection.json"
        env = os.environ.copy()
        module_root = str(Path(__file__).resolve().parents[2])
        env["PYTHONPATH"] = os.pathsep.join(
            filter(None, (module_root, env.get("PYTHONPATH"))))
        env["CASEBOOK_PYTEST_COLLECTION"] = str(collection)
        env.pop("PYTEST_ADDOPTS", None)
        code, _ = run_command([str(python), "-m", "pytest", "-p", "casebook.ai.pytest_plugin",
                               "-o", "xfail_strict=true", str(target), "--junitxml", str(report)],
                              self.settings.root, 45, env=env, cancelled=stop.is_set,
                              pass_fds=(lease_fd,) if lease_fd is not None else ())
        if not report.is_file() or report.is_symlink() or report.stat().st_size > 2 * 1024 * 1024:
            raise AIError("invalid_report",
                          "The runner report is missing or invalid.")
        raw = report.read_bytes()
        if b"\x00" in raw or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
            raise AIError("invalid_report",
                          "The runner report cannot declare entities.")
        try:
            parsed = ElementTree.fromstring(raw)
        except ElementTree.ParseError:
            raise AIError("invalid_report",
                          "The runner report contains invalid XML.") from None
        if parsed.tag not in ("testsuites", "testsuite"):
            raise AIError("invalid_report",
                          "The runner report is not JUnit XML.")
        cases = list(parsed.iter("testcase"))
        counts = {status: 0 for status in (
            "passed", "failure", "error", "skipped")}
        outcomes = []
        for case in cases:
            status = next((tag for tag in ("error", "failure",
                          "skipped") if case.find(tag) is not None), "passed")
            counts[status] += 1
            test_id = case.get("classname", "") + "::" + case.get("name", "")
            outcomes.append({"id": test_id[:512], "status": status})
        if (not collection.is_file() or collection.is_symlink()
                or collection.stat().st_size > 16 * 1024 * 1024):
            raise AIError("invalid_report",
                          "The pytest collection record is missing or invalid.")
        collected = json.loads(collection.read_text(encoding="utf-8"))
        nodes = collected["node_ids"]
        total = collected["collected_total"]
        expected_failures = collected["expected_failures"]
        found = {item["id"] for item in outcomes} | set(nodes)
        missing = sorted(set(expected) - found)
        return {"ok": bool(cases) and code == 0 and counts["passed"] == len(cases) == total
                and not missing and not expected_failures and len(nodes) == total,
                "counts": counts, "tests": outcomes[:100], "missing_tests": missing,
                "collected_total": total, "node_ids": nodes[:100],
                "expected_failures": expected_failures[:100],
                "observed": bool(cases), "exit_code": code, "report_sha256": hashlib.sha256(raw).hexdigest()}
