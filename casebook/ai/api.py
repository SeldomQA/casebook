"""Local settings and capability checks."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
import re
import hmac
import secrets
import shlex
import subprocess
from threading import Lock
import time
from urllib.parse import urlsplit

from flask import Blueprint, Response, jsonify, request, send_file

from .config import SettingsStore
from .contracts import AIError, ProbeResult, endpoint, mapping
from .probes import agent_path, runner_entry
from .adapters import AGENTS
from .diagnostics import Diagnostics
from .case_execution import CaseExecution
from .batches import CaseBatches
from .browser_bridge import probe_browser, ego_path
from .http_tools import http_operation, loopback
from .qoder import QoderLoginManager
from .workbuddy import WorkBuddyLoginManager


def probe_tool(root, tool, shared, local, mode):
    """Distinguish configuration checks from live tool connectivity checks."""
    if not tool.get("enabled", True):
        return ProbeResult("disabled", "disabled")
    if tool["kind"] == "runner":
        if mode != "static":
            return ProbeResult("unknown", "unsupported_check")
        runner_entry(root, tool, local)
        return ProbeResult("available", "entrypoint_checked")
    if mode == "static":
        return ProbeResult("available", "configuration_checked")
    address = endpoint(shared["environments"][tool["environment_ref"]], tool.get("health_path"))
    if address is None:
        return ProbeResult("unknown", "health_path_missing")
    result = http_operation(address)
    return ProbeResult(result["state"], result["code"])


def create_blueprint(root, cases, runs, broker):
    """Bind local AI configuration, capability checks, and execution routes to one project."""
    api = Blueprint("ai_settings", __name__)
    store = SettingsStore(root)
    qoder_login = QoderLoginManager(store)
    workbuddy_login = WorkBuddyLoginManager(store)
    diagnostics = Diagnostics(store, http_operation)
    case_execution = CaseExecution(store, cases, runs, diagnostics, http_operation)
    batches = CaseBatches(case_execution)
    case_lock = Lock()
    token = secrets.token_urlsafe(32)
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="casebook-ai")
    connection_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="casebook-connection")
    lock = Lock()
    checks = {}
    latest = {}
    connections = {}
    ttl = 300

    def connection(key=None, *, retry=False):
        """Cache bounded asynchronous Agent checks by adapter and local executable identity."""
        shared, local, _, _ = store.read()
        key = key or shared.get("default_agent")
        if key is None:
            return None
        entry = shared.get("agents", {}).get(key)
        if entry is None:
            raise AIError("entry_missing", "The configured Agent does not exist.", 404)
        if not entry.get("enabled", True):
            return ProbeResult("disabled", "disabled")
        override = local.get("agents", {}).get(key, {})
        identity = (entry["adapter"], override.get("executable"))
        with lock:
            now = time.monotonic()
            for item, (future, started) in tuple(connections.items()):
                if not future.done():
                    continue
                available = future.result().state == "available"
                if now - started > (120 if available else 45) or (retry and item == identity):
                    del connections[item]
            if identity in connections:
                future, _ = connections[identity]
                if future.done():
                    return future.result()
            elif sum(not future.done() for future, _ in connections.values()) < 2:
                future = connection_pool.submit(AGENTS[entry["adapter"]].connect, store.root, entry, override)
                connections[identity] = future, now
            return ProbeResult("checking", "checking")

    browser_checks = {}

    def browser_connection():
        """Cache asynchronous blank-task browser checks without blocking settings responses."""
        local = store.read()[1]
        identity = ego_path(local)
        with lock:
            now = time.monotonic()
            for key, (future, started) in tuple(browser_checks.items()):
                if future.done() and now - started > (120 if future.result().state == "available" else 45):
                    del browser_checks[key]
            if identity in browser_checks:
                future, _ = browser_checks[identity]
                if future.done():
                    return future.result()
            elif sum(not future.done() for future, _ in browser_checks.values()) < 2:
                future = connection_pool.submit(probe_browser, store.root, local)
                browser_checks[identity] = future, now
            return ProbeResult("checking", "checking")

    def check_default_connection():
        """Warm connection checks while keeping configuration errors local to the settings UI."""
        try:
            if connection() is not None:
                browser_connection()
        except (AIError, OSError):
            # A local configuration error is shown in settings; it must not stop the workbench.
            pass

    check_default_connection()

    @api.before_request
    def authorize():
        """Require loopback clients, same-origin browser writes, and the current CSRF token."""
        try:
            target = urlsplit(request.host_url)
            origin = request.headers.get("Origin")
            if (not loopback(target.hostname) or not loopback(request.remote_addr)
                    or origin and origin != request.host_url.rstrip("/")):
                raise ValueError
        except ValueError:
            raise AIError("local_only", "AI settings require a same-origin loopback connection.", 403) from None
        request.max_content_length = 256 * 1024
        if request.endpoint == "ai_settings.invoke_tool":
            if origin:
                raise AIError("unauthorized", "Browser requests cannot use the diagnostic bridge.", 403)
            return
        if request.method != "GET":
            supplied = request.headers.get("X-Casebook-AI-Token", "")
            if not request.headers.get("Origin") or not hmac.compare_digest(supplied.encode(), token.encode()):
                raise AIError("unauthorized", "Reload the local settings panel before trying again.", 403)

    @api.errorhandler(AIError)
    def known_error(error):
        """Return a stable error code and its intended HTTP status."""
        return jsonify(code=error.code, error=str(error)), error.status

    @api.errorhandler(OSError)
    def disk_error(_error):
        """Hide local filesystem details behind a generic storage error."""
        return jsonify(code="io_error", error="Unable to read or write the local AI files."), 500

    @api.get("/api/ai/settings")
    def settings():
        """Return editable settings and the token required for same-origin mutations."""
        return jsonify(**store.public(), token=token)

    @api.put("/api/ai/settings")
    def update():
        """Save a revision-checked patch and refresh affected connection checks."""
        payload = mapping(request.get_json(silent=True), "Request", ("revision", "changes"))
        config = store.update(payload.get("revision"), payload.get("changes"))
        if "default_agent" in payload["changes"] or "agents" in payload["changes"] or "agent_paths" in payload["changes"]:
            check_default_connection()
        if "browser" in payload["changes"]:
            browser_connection()
        return jsonify(**config, token=token)

    @api.post("/api/ai/browser/connection")
    def check_browser_connection():
        """Return the current browser check and resolved local executable."""
        result = asdict(browser_connection())
        result["executable"] = ego_path(store.read()[1])
        return jsonify(result)

    @api.post("/api/agents/<key>/connection")
    def agent_connection(key):
        """Return or start the selected Agent connection check."""
        result = asdict(connection(key, retry=request.args.get("retry") == "1"))
        if result["code"] in ("authentication_required", "quota_exceeded", "unsupported_cli"):
            shared, local, _, _ = store.read()
            adapter = shared["agents"][key]["adapter"]
            executable = agent_path(adapter, local.get("agents", {}).get(key, {}).get("executable"))
            if executable:
                result["command"] = (
                    "& " + subprocess.list2cmdline([executable])
                    if os.name == "nt" else shlex.quote(executable)
                )
                if adapter == "qoder" and os.path.basename(executable).lower() in ("qoderclicn", "qodercn"):
                    result["variant"] = "qoder-cn"
        return jsonify(result)

    @api.route("/api/agents/<key>/login", methods=["GET", "POST"])
    def agent_login(key):
        """Start a supported Agent's browser login or report its current authorization state."""
        shared, _, _, _ = store.read()
        adapter = shared.get("agents", {}).get(key, {}).get("adapter")
        manager = workbuddy_login if adapter == "workbuddy" else qoder_login
        if request.method == "POST":
            return jsonify(manager.start(key)), 202
        return jsonify(manager.status(key))

    def describe(group):
        """Combine configured entries with fresh probes and revision-matched diagnostic evidence."""
        config = store.public()
        with lock:
            recorded = dict(latest)
        verified = diagnostics.verified(config["revision"], "agent_id" if group == "agents" else "tool_id")
        return jsonify(items={
            key: {**entry, "verified": verified.get(key), "probe": {
                mode: {k: v for k, v in result.items() if k != "expires"} for mode in ("static", "connectivity")
                if (result := recorded.get((group, key, mode)))
                and result["revision"] == config["revision"] and result["expires"] > time.monotonic()
            }, **({"authentication": "verified" if key in verified else "not_checked",
                   "tool_execution": "verified" if key in verified else "not_checked",
                   "executable_source": "local_override" if key in config["local_agents"] else "path"}
                  if group == "agents" else {})}
            for key, entry in config[group].items()
        })

    @api.get("/api/agents")
    def agents():
        """List configured Agents and their observed readiness."""
        return describe("agents")

    @api.get("/api/tools")
    def tools():
        """List registered tools and their observed readiness."""
        return describe("tools")

    def start(group, key):
        """Queue a capability check and retain its result against the settings revision."""
        payload = mapping(request.get_json(silent=True), "Check request", ("mode",))
        mode = payload.get("mode", "static")
        if mode not in (("static",) if group == "agents" else ("static", "connectivity")):
            raise AIError("unsupported_check", "This capability check is unsupported.")
        shared, local, revision, _ = store.read()
        entry = shared.get(group, {}).get(key)
        if entry is None:
            raise AIError("entry_missing", "The configured entry does not exist.", 404)
        job_id = secrets.token_hex(16)

        def check():
            """Normalize capability failures and publish the completed bounded probe result."""
            try:
                result = (AGENTS[entry["adapter"]].probe(store.root, entry, local.get("agents", {}).get(key, {}))
                          if group == "agents" else probe_tool(store.root, entry, shared, local, mode))
            except AIError as exc:
                result = ProbeResult("unavailable", exc.code)
            except OSError:
                result = ProbeResult("unavailable", "io_error")
            record = {**asdict(result), "checked_at": datetime.now(timezone.utc).isoformat(),
                      "revision": revision, "expires": time.monotonic() + ttl}
            with lock:
                latest[group, key, mode] = record
            return record

        with lock:
            now = time.monotonic()
            for item in list(checks):
                future, started = checks[item]
                if future.done() and now - started > ttl:
                    del checks[item]
            for item in list(latest):
                if latest[item]["expires"] <= now:
                    del latest[item]
            if len(checks) >= 256 or sum(not future.done() for future, _ in checks.values()) >= 2:
                raise AIError("check_busy", "Capability checks are busy. Try again shortly.", 429)
            checks[job_id] = pool.submit(check), now
        return jsonify(check_id=job_id), 202

    @api.post("/api/agents/<key>/probe")
    def check_agent(key):
        """Start an installation check for a configured Agent."""
        return start("agents", key)

    @api.post("/api/tools/<key>/probe")
    def check_tool(key):
        """Start a supported configuration or connectivity check for a registered tool."""
        return start("tools", key)

    @api.get("/api/ai/checks/<job_id>")
    def check_status(job_id):
        """Return an asynchronous capability check without retaining expired results."""
        with lock:
            job = checks.get(job_id)
        if job is None:
            raise AIError("check_missing", "The capability check has expired.", 404)
        future, _ = job
        if not future.done():
            return jsonify(state="pending")
        result = {key: value for key, value in future.result().items() if key != "expires"}
        if result["revision"] != store.public()["revision"]:
            raise AIError("config_conflict", "Settings changed during the check.", 409)
        return jsonify(result)

    @api.post("/api/ai/diagnostics")
    def run_diagnostic():
        """Start an idempotent Agent-to-tool readiness diagnostic."""
        bridge = request.host_url.rstrip("/") + "/api/ai/diagnostics"
        job_id = diagnostics.start(request.get_json(silent=True), request.headers.get("Idempotency-Key"), bridge)
        return jsonify(id=job_id), 202

    @api.get("/api/ai/diagnostics/<job_id>")
    def diagnostic_status(job_id):
        """Return persisted diagnostic state after checking for a lost owner."""
        record = diagnostics.get(job_id)
        if record["state"] in ("queued", "running", "cancelling"):
            diagnostics.mark_interrupted(job_id)
            record = diagnostics.get(job_id)
        return jsonify(record)

    @api.post("/api/ai/diagnostics/<job_id>/cancel")
    def cancel_diagnostic(job_id):
        """Request cancellation of a diagnostic and return its latest state."""
        return jsonify(diagnostics.cancel(job_id))

    @api.post("/api/ai/diagnostics/<job_id>/tool-calls")
    def invoke_tool(job_id):
        """Authorize a token-bound diagnostic tool call from the local bridge."""
        supplied = request.headers.get("Authorization", "")
        if not supplied.startswith("Bearer "):
            raise AIError("unauthorized", "A diagnostic token is required.", 403)
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise AIError("invalid_request", "The bridge expects a JSON object.")
        return jsonify(diagnostics.call(job_id, supplied.removeprefix("Bearer "), payload))

    @api.get("/api/ai/diagnostics/<job_id>/events")
    def diagnostic_events(job_id):
        """Stream ordered diagnostic events until execution reaches a terminal state."""
        cursor = request.headers.get("Last-Event-ID", request.args.get("after", "0"))
        if not re.fullmatch(r"[0-9]{1,18}", cursor):
            raise AIError("invalid_cursor", "Invalid event cursor.")
        diagnostics.get(job_id, after=int(cursor))

        def stream():
            """Emit new diagnostic events after the client cursor without replaying older events."""
            position = int(cursor)
            expires = time.monotonic() + 25
            yield ": connected\n\n"
            while time.monotonic() < expires:
                record = diagnostics.get(job_id, after=position)
                for event in record["events"]:
                    position = event["seq"]
                    yield f"id: {position}\ndata: {json.dumps(event)}\n\n"
                if record["state"] not in ("queued", "running", "cancelling"):
                    yield "event: complete\ndata: {}\n\n"
                    return
                time.sleep(.25)
            yield ": reconnect\n\n"

        return Response(stream(), mimetype="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @api.get("/api/ai/diagnostics/<job_id>/artifacts/<artifact_id>")
    def diagnostic_artifact(job_id, artifact_id):
        """Serve only the named, bounded artifacts belonging to a diagnostic."""
        record = diagnostics.get(job_id)
        files = {"manifest": "manifest.json", "receipt": "receipt.json"}
        if artifact_id not in record.get("artifact_ids", []) or artifact_id not in files:
            raise AIError("artifact_missing", "Diagnostic artifact not found.", 404)
        directory = store.path("diagnostics") / record["id"]
        path = directory / files[artifact_id]
        if directory.is_symlink() or path.is_symlink() or not path.is_file():
            raise AIError("artifact_missing", "Diagnostic artifact not found.", 404)
        return send_file(path, mimetype="application/json", as_attachment=True, conditional=False)

    @api.post("/api/ai/cases/preview")
    def preview_case():
        """Return the scoped case inputs and current execution candidate."""
        return jsonify(case_execution.preview(request.get_json(silent=True)))

    @api.post("/api/ai/batches/preview")
    def preview_batch():
        """Fingerprint the selected cases and their shared execution context."""
        return jsonify(batches.preview(request.get_json(silent=True)))

    @api.post("/api/ai/batches")
    def start_batch():
        """Launch an idempotent batch against the previewed input fingerprint."""
        body = mapping(request.get_json(silent=True), "Batch request", ("selection", "inputs", "replace_pending"))
        with case_lock:
            result = batches.start(body.get("selection"), body.get("inputs"),
                                   request.headers.get("Idempotency-Key"), body.get("replace_pending", False))
        return jsonify(result), 202

    @api.get("/api/ai/batches/<batch_id>")
    def batch_status(batch_id):
        """Return batch progress and reconcile per-case candidate state."""
        return jsonify(batches.get(batch_id))

    @api.post("/api/ai/batches/<batch_id>/stop")
    def stop_batch(batch_id):
        """Persist a stop request for the selected batch."""
        return jsonify(batches.stop(batch_id))

    @api.post("/api/ai/cases/start")
    def start_case():
        """Launch a scoped execution against the supplied preview fingerprint."""
        body = mapping(request.get_json(silent=True), "Case request", ("selection", "inputs"))
        with case_lock:
            return jsonify(case_execution.start(body.get("selection"), body.get("inputs"))), 202

    @api.post("/api/ai/cases/status")
    def case_status():
        """Return one case execution or its requested historical record."""
        body = mapping(request.get_json(silent=True), "Case selection", ("run_id", "file_path", "case_id", "id"))
        record_id = body.get("id")
        selection = {key: body.get(key) for key in ("run_id", "file_path", "case_id")}
        values = [selection.get(key) for key in ("run_id", "file_path", "case_id")]
        if any(not isinstance(value, str) or not value for value in values):
            raise AIError("invalid_request", "Select a plan and case.")
        case_execution.case(*values)
        return jsonify(record=case_execution.read(selection, record_id) if record_id else case_execution.status(selection))

    @api.post("/api/ai/cases/review")
    def review_case():
        """Accept or reject a specific execution without preventing later reruns."""
        body = mapping(request.get_json(silent=True), "Case review", ("selection", "id", "accept"))
        if type(body.get("accept")) is not bool:
            raise AIError("invalid_request", "Choose whether to accept the candidate.")
        selection = body.get("selection")
        with case_lock:
            record = case_execution.review(selection, body.get("id"), body["accept"])
        if body["accept"]:
            broker.publish({"type": "test_run", "action": "result_updated", **selection})
        return jsonify(record)

    @api.get("/api/ai/cases/screenshots/<screenshot_id>")
    def browser_screenshot(screenshot_id):
        """Serve a stored browser evidence screenshot by its validated ID."""
        return send_file(case_execution.screenshot_path(screenshot_id), mimetype="image/png", max_age=0)

    return api
