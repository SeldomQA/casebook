"""Launch WorkBuddy's own Agent through its bundled CodeBuddy headless CLI."""

import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
from tempfile import TemporaryDirectory
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .contracts import AIError, ProbeResult
from .events import CodexEvents, classify_failure
from .operations import CapabilitySet
from .probes import _terminate_command, run_command, workbuddy_command, workbuddy_path


REQUIRED_FLAGS = ("--print", "--output-format", "--tools", "--allowedTools", "--strict-mcp-config",
                  "--mcp-config", "--setting-sources", "--settings", "--permission-mode",
                  "--no-session-persistence", "--max-turns", "--disallowedTools", "--append-system-prompt")

# The CLI's init event can enumerate built-ins even with an empty --tools list.
# Deny side effects explicitly as well as restricting the available tool set.
DENIED_TOOLS = (
    "Agent,Task,Read,Write,Edit,MultiEdit,Bash,PowerShell,Glob,Grep,EnterPlanMode,ExitPlanMode,"
    "TaskCreate,TaskGet,TaskUpdate,TaskList,WebFetch,WebSearch,TaskStop,TaskOutput,Skill,SkillManage,"
    "Component,Mods,AskUserQuestion,AskUserForStructuredInput,ToolSearch,DeferExecuteTool,SendMessage,"
    "SendUserMessage,TeamCreate,TeamDelete,NotebookEdit,LSP,ImageGen,ViewImage,LibraryUpload,VideoGen,"
    "AudioTranscribe,Artifact,ArtifactControl,EnterWorktree,LeaveWorktree,CronCreate,CronDelete,CronList,"
    "WeChatReply,WeComReply,WeComChannel,PushNotification,ReportFindings,ComputerUse,ListMcpResources,"
    "ReadMcpResource,Workflow,Monitor,REPL,A2AGetAgentCard,A2ASendMessage,A2AGetTask,A2ACancelTask,"
    "MessageColleague,SpeakInChannel,ChannelTasks,CreateColleague,CreateChannel,ListColleagues,"
    "ManageChannel,DeleteColleague,ManageColleague"
)


def launch_environment(executable):
    """Select the app's shipped headless bundle and its separate configuration directory."""
    environment = {}
    bundle = Path(executable).parent.parent / "dist" / "codebuddy-lite-wb.mjs"
    if bundle.is_file():
        environment.update(CODEBUDDY_FORCE_LITE_WB_BUNDLE="1",
                           CODEBUDDY_CONFIG_DIR=str(Path.home() / ".workbuddy"))
    if os.environ.get("WORKBUDDY_CONFIG_DIR"):
        environment["CODEBUDDY_CONFIG_DIR"] = os.environ["WORKBUDDY_CONFIG_DIR"]
    return environment


def authentication_code(code, executable):
    """Do not mistake a bundled CLI's missing authorization for a desktop logout."""
    if (code == "authentication_required" and executable
            and launch_environment(executable).get("CODEBUDDY_FORCE_LITE_WB_BUNDLE")):
        return "desktop_auth_unavailable"
    return code


def failure_code(event):
    """Normalize terminal failures without retaining account details or raw provider output."""
    raw = json.dumps(event, ensure_ascii=False).lower()
    if "authentication required" in raw or "please use /login" in raw:
        return "authentication_required"
    return classify_failure(raw) or "agent_exit"


def _authorization_url(value):
    """Accept only HTTPS WorkBuddy/Tencent authorization links returned by the local gateway."""
    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower()
    except ValueError:
        return None
    if parsed.scheme != "https" or not any(
            host == domain or host.endswith("." + domain)
            for domain in ("tencent.com", "codebuddy.cn", "codebuddy.ai")):
        return None
    return value


def _login_api(port, secret, path, payload=None, timeout=3):
    """Call the loopback-only account API of a temporary WorkBuddy web server."""
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json", "Authorization": "Bearer " + secret,
               "x-codebuddy-request": "1"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = Request(
        f"http://127.0.0.1:{port}{path}", data=data, headers=headers,
        method="POST" if data is not None else "GET",
    )
    with urlopen(request, timeout=timeout) as response:
        result = json.loads(response.read(256 * 1024).decode("utf-8"))
    if isinstance(result, dict) and isinstance(result.get("data"), dict):
        return result["data"]
    return result if isinstance(result, dict) else {}


def _free_loopback_port():
    """Reserve an ephemeral loopback port for the short-lived login server."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


class _WorkBuddyLoginSession:
    """Own one temporary WorkBuddy web-login server and its authorization state."""

    def __init__(self, executable, timeout):
        self.executable = executable
        self.timeout = timeout
        self._condition = threading.Condition()
        self._prepare_lock = threading.Lock()
        self._state = "starting"
        self._url = None
        self._process = None
        self._port = None
        self._secret = secrets.token_urlsafe(24)

    def _set(self, state, url=None):
        with self._condition:
            self._state = state
            if url is not None:
                self._url = url
            self._condition.notify_all()

    def _finish(self, state):
        self._set(state)
        self._stop()

    def _stop(self):
        process = self._process
        if process is None or process.poll() is not None:
            return
        _terminate_command(process)
        try:
            process.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            pass

    def _api(self, path, payload=None, timeout=3):
        return _login_api(self._port, self._secret, path, payload, timeout)

    def prepare(self):
        """Start the temporary server, request its browser auth URL, and monitor completion."""
        with self._prepare_lock:
            with self._condition:
                if self._state != "starting":
                    return self.snapshot()
            try:
                self._port = _free_loopback_port()
                environment = os.environ.copy()
                environment.update(launch_environment(self.executable))
                environment["CODEBUDDY_GATEWAY_PASSWORD"] = self._secret
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
                self._process = subprocess.Popen(
                    workbuddy_command(self.executable) + [
                        "--serve", "--host", "127.0.0.1", "--port", str(self._port), "--auth", "password",
                    ],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    env=environment, creationflags=creationflags, start_new_session=True,
                )
            except OSError:
                self._set("failed")
                return self.snapshot()
            deadline = time.monotonic() + min(20, self.timeout)
            status = None
            while time.monotonic() < deadline:
                if self._process.poll() is not None:
                    break
                try:
                    status = self._api("/api/v1/auth/account/status", timeout=2)
                except (HTTPError, URLError, OSError, ValueError):
                    time.sleep(.15)
                    continue
                break
            if not status:
                self._finish("failed")
                return self.snapshot()
            if status.get("authenticated") is True:
                self._finish("completed")
                return self.snapshot()
            try:
                started = self._api("/api/v1/auth/account/login", {"method": "internal"})
            except (HTTPError, URLError, OSError, ValueError):
                self._finish("failed")
                return self.snapshot()
            url = _authorization_url(started.get("authUrl"))
            if started.get("success") is not True or url is None:
                self._finish("failed")
                return self.snapshot()
            self._set("waiting", url)
            threading.Thread(target=self._watch, daemon=True).start()
            return self.snapshot()

    def _watch(self):
        """Poll the account status and stop the temporary server after login or expiry."""
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            time.sleep(1)
            with self._condition:
                if self._state != "waiting":
                    return
            if self._process.poll() is not None:
                self._finish("failed")
                return
            try:
                status = self._api("/api/v1/auth/account/status", timeout=2)
            except (HTTPError, URLError, OSError, ValueError):
                continue
            if status.get("authenticated") is True:
                self._finish("completed")
                return
            if isinstance(status.get("loginError"), str) and status["loginError"]:
                self._finish("failed")
                return
        self._finish("failed")

    def close(self):
        """Release a live login server and report its session as failed."""
        with self._condition:
            if self._state in ("starting", "waiting"):
                self._state = "failed"
                self._condition.notify_all()
        self._stop()

    def snapshot(self):
        """Return only the lifecycle state and the URL while browser login is pending."""
        with self._condition:
            result = {"state": self._state}
            if self._state == "waiting" and self._url:
                result["url"] = self._url
            return result


class WorkBuddyLoginManager:
    """Retain browser-login sessions keyed by configured WorkBuddy Agent ID."""

    def __init__(self, settings, timeout=300):
        self.settings = settings
        self.timeout = timeout
        self._guard = threading.Lock()
        self._sessions = {}

    def start(self, key):
        """Start a browser login or reuse the active WorkBuddy authorization session."""
        shared, local, _, _ = self.settings.read()
        entry = shared.get("agents", {}).get(key)
        if entry is None:
            raise AIError("entry_missing", "The configured Agent does not exist.", 404)
        if entry.get("adapter") != "workbuddy":
            raise AIError("login_unsupported",
                          "This Agent does not support browser authorization.", 400)
        if not entry.get("enabled", True):
            raise AIError("entry_disabled", "Enable the Agent before authorizing.", 409)
        executable = workbuddy_path(local.get("agents", {}).get(key, {}).get("executable"))
        if not executable or not Path(executable).is_file():
            raise AIError("executable_missing", "The WorkBuddy CLI executable was not found.", 409)
        if launch_environment(executable).get("CODEBUDDY_FORCE_LITE_WB_BUNDLE"):
            raise AIError(
                "login_unavailable",
                "The bundled WorkBuddy CLI cannot complete browser authorization. Install the standalone CodeBuddy CLI.",
                409,
            )
        with self._guard:
            current = self._sessions.get(key)
            if not (current is not None and current.executable == executable
                    and current.snapshot()["state"] in ("starting", "waiting")):
                if current is not None:
                    current.close()
                current = _WorkBuddyLoginSession(executable, self.timeout)
                self._sessions[key] = current
        return current.prepare()

    def status(self, key):
        """Report the active or most recently finished login for one Agent."""
        with self._guard:
            current = self._sessions.get(key)
        return current.snapshot() if current is not None else {"state": "idle"}


class WorkBuddyEvents(CodexEvents):
    """Consume CodeBuddy JSONL events, keeping one bounded successful terminal reply."""

    def __init__(self, emit, limit=16384):
        super().__init__(emit)
        self.result = None
        self.finished = False
        self.limit = limit

    def line(self, line):
        """Treat error result events as failures even when the process exits with zero."""
        if not line.strip():
            return
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError, RecursionError):
            self.record("unparsed_agent_event")
            return
        if not isinstance(event, dict):
            self.record("unknown_agent_event")
            return
        kind = event.get("type")
        if not isinstance(kind, str):
            self.record("unknown_agent_event")
            return
        if kind == "result":
            if self.finished:
                self.failure = "invalid_result"
            self.finished = True
            if event.get("is_error") or event.get("subtype") != "success":
                self.failure = failure_code(event)
                self.record("turn_failed")
                return
            result = event.get("result")
            if not isinstance(result, str) or len(result.encode("utf-8")) > self.limit:
                self.failure = "invalid_result"
            else:
                self.result = result
            usage = event.get("usage")
            if isinstance(usage, dict):
                self.usage = {key: value for key, value in usage.items()
                              if key in ("input_tokens", "output_tokens", "cache_read_input_tokens")
                              and type(value) is int and value >= 0}
                if "cache_read_input_tokens" in self.usage:
                    self.usage["cached_input_tokens"] = self.usage.pop("cache_read_input_tokens")
            self.record("turn_completed")
        elif kind == "error":
            self.failure = failure_code(event)
            self.record("agent_event_error")
        else:
            self.record({"system": "session_started", "assistant": "message_completed",
                         "user": "tool_completed"}.get(kind, "unknown_agent_event"))


class WorkBuddyAdapter:
    """Delegate context and decisions to WorkBuddy, exposing only Casebook task tools."""

    capabilities = CapabilitySet(structured_output=True, event_stream=True, cancellation=True)

    def probe(self, root, entry, local):
        """Verify the executable and the CLI options required for task isolation."""
        if not entry.get("enabled", True):
            return ProbeResult("disabled", "disabled")
        executable = workbuddy_path(local.get("executable"))
        if not executable or not Path(executable).is_file():
            return ProbeResult("unavailable", "executable_missing")
        try:
            env = dict(os.environ)
            env.update(launch_environment(executable))
            probe_timeout = 15 if os.name == "nt" else 8
            code, output = run_command(
                [*workbuddy_command(executable), "--version"], root, probe_timeout, env=env)
            version = output.strip()
            if code or not version or len(version) > 128:
                return ProbeResult("unavailable", "unexpected_executable")
            code, help_text = run_command(
                [*workbuddy_command(executable), "--help"], root, probe_timeout, env=env)
            if code or any(flag not in help_text for flag in REQUIRED_FLAGS):
                return ProbeResult("unavailable", "unsupported_cli", version)
            return ProbeResult("available", "installation_checked", version)
        except AIError as error:
            return ProbeResult("unavailable", error.code)
        except OSError:
            return ProbeResult("unavailable", "executable_error")

    def connect(self, root, entry, local):
        """Require an exact tool-free reply independently of installation checks."""
        installed = self.probe(root, entry, local)
        if installed.state != "available":
            return installed
        try:
            with TemporaryDirectory(prefix="casebook-workbuddy-connection-") as folder:
                reply = self.execute(workbuddy_path(local.get("executable")), Path(folder),
                                     'Return only {"ready":"CASEBOOK_READY"}. Do not use tools.',
                                     {"type": "object", "properties": {"ready": {"const": "CASEBOOK_READY"}},
                                      "required": ["ready"], "additionalProperties": False},
                                     {}, lambda: False, lambda _event: None, tool_free=True, timeout=45)
            code = "connected" if reply == {"ready": "CASEBOOK_READY"} else "invalid_reply"
            return ProbeResult("available" if code == "connected" else "unavailable", code, installed.version)
        except AIError as error:
            return ProbeResult("unavailable", authentication_code(error.code, workbuddy_path(local.get("executable"))), installed.version)
        except (OSError, UnicodeError):
            return ProbeResult("unavailable", "executable_error", installed.version)

    def execute(self, executable, directory, prompt, schema, environment, cancel, emit, *,
                run=run_command, lease_fd=None, browser=False, batch=False, tool_free=False, timeout=None):
        """Launch one Agent process with a task-local MCP config and validate terminal JSON."""
        module, tool = ("browser_bridge", "browser_step") if browser else ("stdio_bridge", "run_registered_operation")
        if batch:
            module, tool = "batch_bridge", "batch_action"
        servers = {} if tool_free else {"casebook_diagnostic": {
            "type": "stdio", "command": sys.executable,
            "args": ["-m", "casebook.ai." + module, str(directory)], "env": environment,
        }}
        config = directory / "workbuddy-mcp.json"
        config.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
        task = directory / "task.txt"
        task.write_text(prompt + "\nReturn only a JSON object matching this schema, without Markdown:\n"
                        + json.dumps(schema), encoding="utf-8")
        settings = {"disableAllHooks": True}
        qualified = "mcp__casebook_diagnostic__" + tool
        argv = workbuddy_command(executable) + [
            "--print", "--output-format", "stream-json",
            "--tools", "" if tool_free else f"{qualified},NoDefer({qualified})",
            "--disallowedTools", DENIED_TOOLS,
            "--setting-sources", "", "--settings", json.dumps(settings),
            "--strict-mcp-config", "--mcp-config", str(config), "--permission-mode", "dontAsk",
            "--no-session-persistence", "--max-turns", "200" if batch else "30",
        ]
        if not tool_free:
            argv.extend(["--allowedTools", qualified, "--append-system-prompt",
                         f"The only available tool is {qualified}. Call it by this exact qualified name."])
        keys = ("HOME", "USER", "USERNAME", "USERPROFILE", "PATH", "PATHEXT", "TMPDIR", "TEMP", "TMP",
                "SYSTEMROOT", "WINDIR", "COMSPEC", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
                "LANG", "LC_ALL", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY",
                "NODE_OPTIONS", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "SSL_CERT_DIR")
        env = {key: os.environ[key] for key in keys if key in os.environ}
        env.update(launch_environment(executable))
        env.update(environment)
        events = WorkBuddyEvents(emit, 128 * 1024 if batch else 16384)
        with task.open("rb") as stdin:
            code, output = run(argv, directory, timeout or (900 if batch else 120), limit=2 * 1024 * 1024,
                               stdin=stdin, env=env, cancelled=cancel, on_stdout=events.feed,
                               pass_fds=(lease_fd,) if lease_fd is not None else ())
        events.line(events.buffer)
        if code or events.failure:
            failure = authentication_code(events.failure or failure_code(output), executable)
            message = ("The independent WorkBuddy CLI did not receive desktop authorization. "
                       "Signing in to the desktop app again may not resolve this integration issue."
                       if failure == "desktop_auth_unavailable" else "WorkBuddy did not finish successfully.")
            raise AIError(failure, message)
        if not events.finished or events.result is None:
            raise AIError("invalid_result", "WorkBuddy did not return a terminal result.")
        try:
            result = json.loads(events.result)
        except (ValueError, RecursionError):
            raise AIError("invalid_result", "WorkBuddy returned invalid JSON.") from None
        if not isinstance(result, dict):
            raise AIError("invalid_result", "WorkBuddy must return a JSON object.")
        if batch and events.usage:
            (directory / "usage.json").write_text(json.dumps(events.usage), encoding="utf-8")
        return result
