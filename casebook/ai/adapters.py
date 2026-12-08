"""Agent adapter entrypoints and normalized Codex process events."""

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from typing import Callable, Protocol

from .contracts import AIError, ProbeResult
from .operations import CapabilitySet
from .probes import codex_path, probe_agent, run_command


class AgentAdapter(Protocol):
    """Define installation, connectivity, and structured execution capabilities for an Agent."""
    capabilities: CapabilitySet

    def probe(self, root, entry, local):
        """Check whether the configured local adapter can be used."""
        ...

    def connect(self, root, entry, local):
        """Check an actual Agent response independently of installation detection."""
        ...

    def execute(self, executable, directory, prompt, schema, environment, cancel,
                emit: Callable[[str], None], *, run=run_command, lease_fd=None, browser=False, batch=False):
        """Run a scoped Agent session and return its bounded structured JSON result."""
        ...


class CodexEvents:
    """Retain event kinds instead of copying model text or command arguments into logs."""

    kinds = {
        "thread.started": "session_started",
        "turn.started": "turn_started",
        "turn.completed": "turn_completed",
        "turn.failed": "turn_failed",
        "error": "agent_event_error",
    }
    items = {"command_execution": "command", "mcp_tool_call": "tool", "agent_message": "message"}

    def __init__(self, emit):
        """Initialize streaming event state without retaining raw Agent messages."""
        self.emit = emit
        self.buffer = bytearray()
        self.failure = None
        self.count = 0
        self.usage = {}

    def feed(self, chunk):
        """Buffer partial stdout chunks until complete JSON event lines are available."""
        self.buffer.extend(chunk)
        while (newline := self.buffer.find(b"\n")) >= 0:
            line = bytes(self.buffer[:newline])
            del self.buffer[:newline + 1]
            self.line(line)

    def line(self, line):
        """Normalize one event and retain only supported nonnegative token counters."""
        if not line.strip():
            return
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError, RecursionError):
            self.record("unparsed_agent_event")
            return
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            self.record("unknown_agent_event")
            return
        kind = event["type"]
        if kind == "turn.completed" and isinstance(event.get("usage"), dict):
            self.usage = {key: value for key, value in event["usage"].items()
                          if key in ("input_tokens", "cached_input_tokens", "output_tokens")
                          and type(value) is int and value >= 0}
        if kind in ("error", "turn.failed"):
            self.failure = classify_failure(json.dumps(event)) or self.failure
        if kind in ("item.started", "item.completed"):
            item = event.get("item")
            name = item.get("type") if isinstance(item, dict) else None
            if isinstance(name, str) and name in self.items:
                self.record(self.items[name] + ("_started" if kind == "item.started" else "_completed"))
        else:
            self.record(self.kinds.get(kind, "unknown_agent_event"))

    def record(self, code):
        """Cap emitted event counts so noisy Agent output cannot flood diagnostic logs."""
        if self.count < 100:
            self.emit(code)
        self.count += 1


def classify_failure(output):
    """Map known CLI failure text to stable authentication or permission codes."""
    normalized = output.lower()
    if any(message in normalized for message in ("not logged in", "unauthorized", "401", "codex login")):
        return "authentication_required"
    if any(message in normalized for message in (
        "permission denied", "operation not permitted", "approval required", "requires approval", "network is unreachable",
    )):
        return "permission_denied"
    return None


class CodexAdapter:
    """Launch Codex with the Casebook task gateway and independently validated output."""
    capabilities = CapabilitySet(structured_output=True, event_stream=True, cancellation=True)
    probe = staticmethod(probe_agent)

    def connect(self, root, entry, local):
        """Check an actual Agent response independently of installation detection."""
        installed = self.probe(root, entry, local)
        if installed.state != "available":
            return installed
        executable = codex_path(local.get("executable"))
        try:
            with TemporaryDirectory(prefix="casebook-codex-connection-") as temp:
                directory = Path(temp)
                result = directory / "reply.txt"
                argv = [executable, "exec", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
                        "--sandbox", "read-only", "--disable", "shell_tool", "--disable", "plugins",
                        "-c", 'web_search="disabled"', "--output-last-message", str(result),
                        "Reply with exactly CASEBOOK_READY. Do not use any tools."]
                code, output = run_command(argv, directory, 35)
                if code:
                    return ProbeResult("unavailable", classify_failure(output) or "agent_unreachable", installed.version)
                if result.is_file() and not result.is_symlink() and result.stat().st_size <= 256:
                    if result.read_text(encoding="utf-8").strip() == "CASEBOOK_READY":
                        return ProbeResult("available", "connected", installed.version)
                return ProbeResult("unavailable", "invalid_reply", installed.version)
        except AIError as error:
            return ProbeResult("unavailable", error.code, installed.version)
        except (OSError, UnicodeError):
            return ProbeResult("unavailable", "executable_error", installed.version)

    def execute(self, executable, directory, prompt, schema, environment, cancel, emit, *,
                run=run_command, lease_fd=None, browser=False, batch=False):
        """Run a scoped Agent session and return its bounded structured JSON result."""
        result = directory / "result.json"
        schema_file = directory / "result-schema.json"
        task_file = directory / "task.txt"
        schema_file.write_text(json.dumps(schema), encoding="utf-8")
        task_file.write_text(prompt, encoding="utf-8")
        keys = ("HOME", "USER", "PATH", "TMPDIR", "LANG", "LC_ALL", "CODEX_HOME",
                "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY", "PYTHONPATH")
        env = {key: os.environ[key] for key in keys if key in os.environ}
        env.update(environment)
        module, tool = ("browser_bridge", "browser_step") if browser else ("stdio_bridge", "run_registered_operation")
        if batch:
            module, tool = "batch_bridge", "batch_action"
        # This server exposes only the operation approved in Casebook for the current task.
        argv = [executable, "exec", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
                "--sandbox", "read-only", "--disable", "plugins", "-c", 'web_search="disabled"',
                "--disable", "shell_tool",
                "-c", "mcp_servers.casebook_diagnostic.command=" + json.dumps(sys.executable),
                "-c", "mcp_servers.casebook_diagnostic.args=" + json.dumps([
                    "-m", "casebook.ai." + module, str(directory),
                ]),
                "-c", "mcp_servers.casebook_diagnostic.env_vars=" + json.dumps(
                    [key for key in ("PYTHONPATH", "EGO_BROWSER_BIN") if key in environment]
                ),
                "-c", "mcp_servers.casebook_diagnostic.enabled_tools=" + json.dumps([tool]),
                "-c", f'mcp_servers.casebook_diagnostic.tools.{tool}.approval_mode="approve"',
                "--json", "--output-schema", str(schema_file), "--output-last-message", str(result), "-"]
        events = CodexEvents(emit)
        with task_file.open("rb") as stdin:
            code, output = run(argv, directory, 900 if batch else 120, limit=2 * 1024 * 1024,
                               stdin=stdin, env=env, cancelled=cancel, on_stdout=events.feed,
                               pass_fds=(lease_fd,) if lease_fd is not None else ())
        events.line(events.buffer)
        if batch and events.usage:
            (directory / "usage.json").write_text(json.dumps(events.usage), encoding="utf-8")
        if code:
            raise AIError(events.failure or classify_failure(output) or "agent_exit",
                          "Codex did not finish successfully.")
        if not result.is_file() or result.is_symlink() or result.stat().st_size > (128 * 1024 if batch else 16384):
            raise AIError("invalid_result", "The Agent did not return a valid result.")
        try:
            return json.loads(result.read_text(encoding="utf-8"))
        except (ValueError, UnicodeError, RecursionError):
            raise AIError("invalid_result", "The Agent returned invalid JSON.") from None


AGENTS: dict[str, AgentAdapter] = {"codex": CodexAdapter()}
