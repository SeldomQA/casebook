"""Local settings and explicit capability checks."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
import json
import re
import hmac
import ipaddress
import secrets
from threading import Lock
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

from flask import Blueprint, Response, jsonify, request

from .config import SettingsStore
from .contracts import AIError, ProbeResult, endpoint, mapping
from .probes import probe_agent, runner_entry
from .diagnostics import Diagnostics
from .case_execution import CaseExecution


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def probe_tool(root, tool, shared, local, mode):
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


def http_operation(address, inspect_only=False, include_body=False):
    allowed = loopback(urlsplit(address).hostname)
    if inspect_only:
        return allowed
    if not allowed:
        return {"ok": False, "state": "unknown", "code": "loopback_required"}
    # Use an IP literal rather than resolving a name for local probes.
    target = urlsplit(address)
    if target.hostname == "localhost":
        netloc = "127.0.0.1" + (f":{target.port}" if target.port else "")
        address = target._replace(netloc=netloc).geturl()

    def observe(response, status):
        result = {"ok": 200 <= status < 300, "state": "available" if status < 300 else "unavailable",
                  "code": f"http_{status}", "http_status": status}
        if include_body:
            result["observed"] = True
            if response.headers.get_content_type() == "application/json":
                # The registered fixture should provide a small JSON response.
                chunk = response.read1(4097)
                if len(chunk) <= 4096:
                    try:
                        result["json"] = json.loads(chunk)
                    except (ValueError, UnicodeError):
                        pass
        return result
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(address, timeout=3) as response:
            return observe(response, response.status)
    except HTTPError as exc:
        with exc:
            return observe(exc, exc.code)
    except (OSError, URLError):
        return {"ok": False, "state": "unavailable", "code": "target_unreachable"}


def create_blueprint(root, cases, runs, broker):
    api = Blueprint("ai_settings", __name__)
    store = SettingsStore(root)
    diagnostics = Diagnostics(store, http_operation)
    case_execution = CaseExecution(store, cases, runs, diagnostics, http_operation)
    case_lock = Lock()
    token = secrets.token_urlsafe(32)
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="casebook-ai")
    lock = Lock()
    checks = {}
    latest = {}
    ttl = 300

    @api.before_request
    def authorize():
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
        return jsonify(code=error.code, error=str(error)), error.status

    @api.errorhandler(OSError)
    def disk_error(_error):
        return jsonify(code="io_error", error="Unable to read or write the local AI files."), 500

    @api.get("/api/ai/settings")
    def settings():
        return jsonify(**store.public(), token=token)

    @api.put("/api/ai/settings")
    def update():
        payload = mapping(request.get_json(silent=True), "Request", ("revision", "changes"))
        return jsonify(**store.update(payload.get("revision"), payload.get("changes")), token=token)

    def describe(group):
        config = store.public()
        with lock:
            recorded = dict(latest)
        return jsonify(items={
            key: {**entry, "probe": {
                mode: {k: v for k, v in result.items() if k != "expires"} for mode in ("static", "connectivity")
                if (result := recorded.get((group, key, mode)))
                and result["revision"] == config["revision"] and result["expires"] > time.monotonic()
            }, **({"authentication": "not_checked", "tool_execution": "not_checked",
                   "executable_source": "local_override" if key in config["local_agents"] else "path"}
                  if group == "agents" else {})}
            for key, entry in config[group].items()
        })

    @api.get("/api/agents")
    def agents():
        return describe("agents")

    @api.get("/api/tools")
    def tools():
        return describe("tools")

    def start(group, key):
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
            try:
                result = (probe_agent(store.root, entry, local.get("agents", {}).get(key, {}))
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
        return start("agents", key)

    @api.post("/api/tools/<key>/probe")
    def check_tool(key):
        return start("tools", key)

    @api.get("/api/ai/checks/<job_id>")
    def check_status(job_id):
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
        bridge = request.host_url.rstrip("/") + "/api/ai/diagnostics"
        job_id = diagnostics.start(request.get_json(silent=True), request.headers.get("Idempotency-Key"), bridge)
        return jsonify(id=job_id), 202

    @api.get("/api/ai/diagnostics/<job_id>")
    def diagnostic_status(job_id):
        return jsonify(diagnostics.get(job_id))

    @api.post("/api/ai/diagnostics/<job_id>/cancel")
    def cancel_diagnostic(job_id):
        return jsonify(diagnostics.cancel(job_id))

    @api.post("/api/ai/diagnostics/<job_id>/tool-calls")
    def invoke_tool(job_id):
        supplied = request.headers.get("Authorization", "")
        if not supplied.startswith("Bearer "):
            raise AIError("unauthorized", "A diagnostic token is required.", 403)
        return jsonify(diagnostics.call(job_id, supplied.removeprefix("Bearer ")))

    @api.get("/api/ai/diagnostics/<job_id>/events")
    def diagnostic_events(job_id):
        cursor = request.headers.get("Last-Event-ID", request.args.get("after", "0"))
        if not re.fullmatch(r"[0-9]{1,18}", cursor):
            raise AIError("invalid_cursor", "Invalid event cursor.")
        events = diagnostics.get(job_id)["events"]
        body = "".join(f"id: {event['seq']}\ndata: {json.dumps(event)}\n\n"
                       for event in events if event["seq"] > int(cursor))
        return Response(body or ": no new events\n\n", mimetype="text/event-stream")

    @api.post("/api/ai/cases/preview")
    def preview_case():
        return jsonify(case_execution.preview(request.get_json(silent=True)))

    @api.post("/api/ai/cases/start")
    def start_case():
        body = mapping(request.get_json(silent=True), "Case request", ("selection", "inputs"))
        with case_lock:
            return jsonify(case_execution.start(body.get("selection"), body.get("inputs"))), 202

    @api.post("/api/ai/cases/status")
    def case_status():
        selection = mapping(request.get_json(silent=True), "Case selection", ("run_id", "file_path", "case_id"))
        values = [selection.get(key) for key in ("run_id", "file_path", "case_id")]
        if any(not isinstance(value, str) or not value for value in values):
            raise AIError("invalid_request", "Select a plan and case.")
        case_execution.case(*values)
        return jsonify(record=case_execution.status(selection))

    @api.post("/api/ai/cases/review")
    def review_case():
        body = mapping(request.get_json(silent=True), "Case review", ("selection", "id", "accept"))
        if type(body.get("accept")) is not bool:
            raise AIError("invalid_request", "Choose whether to accept the candidate.")
        selection = body.get("selection")
        with case_lock:
            record = case_execution.review(selection, body.get("id"), body["accept"])
        if body["accept"]:
            broker.publish({"type": "test_run", "action": "result_updated", **selection})
        return jsonify(record)

    return api
