"""Qoder headless sessions scoped to the Casebook MCP gateway."""

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from .events import CodexEvents, classify_failure
from .contracts import AIError, ProbeResult
from .operations import CapabilitySet
from .probes import qoder_path, run_command


# Check every isolation flag before accepting an installed CLI version.
REQUIRED_FLAGS = ("--print", "--output-format", "--tools", "--strict-mcp-config",
                  "--mcp-config", "--setting-sources", "--settings",
                  "--permission-mode", "--no-session-persistence")


class QoderEvents(CodexEvents):
    """Keep normalized event metadata and one terminal result, never raw tool arguments."""

    def __init__(self, emit, limit=16384):
        super().__init__(emit)
        self.result = None
        self.limit = limit
        self.finished = False

    def line(self, line):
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
        if kind == "result":
            if self.finished:
                self.failure = "invalid_result"
            self.finished = True
            if event.get("is_error") or event.get("subtype") != "success":
                if str(event.get("error_code")) == "112":
                    self.failure = "quota_exceeded"
                else:
                    self.failure = classify_failure(json.dumps(event, ensure_ascii=False)) or "agent_exit"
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
        elif kind == "system":
            self.record("session_started")
        elif kind == "assistant":
            self.record("message_completed")
        elif kind == "user":
            self.record("tool_completed")
        elif kind == "error":
            self.failure = classify_failure(json.dumps(event, ensure_ascii=False)) or "agent_exit"
            self.record("agent_event_error")
        else:
            self.record("unknown_agent_event")


class QoderAdapter:
    """Use Qoder's JSON event stream; Casebook independently validates the final JSON."""

    capabilities = CapabilitySet(structured_output=True, event_stream=True, cancellation=True)

    def __init__(self, *, cn=False):
        self.cn = cn

    def probe(self, root, entry, local):
        """Check installation and required flags without starting a model session."""
        if not entry.get("enabled", True):
            return ProbeResult("disabled", "disabled")
        if os.name != "posix":
            return ProbeResult("unknown", "unsupported_platform")
        executable = qoder_path(local.get("executable"), cn=self.cn)
        if not executable or not Path(executable).is_file():
            return ProbeResult("unavailable", "executable_missing")
        try:
            code, output = run_command([executable, "--version"], root, 3)
            version = output.strip()
            if code or not version or len(version) > 128:
                return ProbeResult("unavailable", "unexpected_executable")
            code, help_text = run_command([executable, "--help"], root, 3)
            if code or any(flag not in help_text for flag in REQUIRED_FLAGS):
                return ProbeResult("unavailable", "unsupported_cli", version)
            return ProbeResult("available", "installation_checked", version)
        except AIError as error:
            return ProbeResult("unavailable", error.code)
        except OSError:
            return ProbeResult("unavailable", "executable_error")

    def connect(self, root, entry, local):
        """Verify a real reply in a tool-free temporary session."""
        installed = self.probe(root, entry, local)
        if installed.state != "available":
            return installed
        try:
            with TemporaryDirectory(prefix="casebook-qoder-connection-") as folder:
                reply = self.execute(qoder_path(local.get("executable"), cn=self.cn), Path(folder),
                                     'Return only {"ready":"CASEBOOK_READY"}. Do not use tools.',
                                     {"type": "object", "properties": {"ready": {"const": "CASEBOOK_READY"}},
                                      "required": ["ready"], "additionalProperties": False},
                                     {}, lambda: False, lambda _event: None, tool_free=True, timeout=35)
            if reply == {"ready": "CASEBOOK_READY"}:
                return ProbeResult("available", "connected", installed.version)
            return ProbeResult("unavailable", "invalid_reply", installed.version)
        except AIError as error:
            return ProbeResult("unavailable", error.code, installed.version)
        except (OSError, UnicodeError):
            return ProbeResult("unavailable", "executable_error", installed.version)

    def execute(self, executable, directory, prompt, schema, environment, cancel, emit, *,
                run=run_command, lease_fd=None, browser=False, batch=False, tool_free=False, timeout=None):
        """Run with bounded output and only the approved gateway, then parse the terminal JSON."""
        module, tool = ("browser_bridge", "browser_step") if browser else ("stdio_bridge", "run_registered_operation")
        if batch:
            module, tool = "batch_bridge", "batch_action"
        servers = {} if tool_free else {"casebook_diagnostic": {
            "type": "stdio", "command": sys.executable,
            "args": ["-m", "casebook.ai." + module, str(directory)],
            "env": environment, "includeTools": [tool], "alwaysAllow": [tool],
            "protocolVersion": "2024-11-05",
        }}
        config = directory / "qoder-mcp.json"
        config.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
        task = directory / "task.txt"
        task.write_text(prompt + "\nReturn only a JSON object matching this schema, without Markdown:\n"
                        + json.dumps(schema), encoding="utf-8")
        argv = [executable, "--print", "--output-format", "stream-json", "--tools", "",
                "--setting-sources", "", "--settings", json.dumps({"disableAllHooks": True, "mcp": {"lazyLoad": False}}),
                "--strict-mcp-config", "--mcp-config", str(config),
                "--permission-mode", "dont_ask", "--no-session-persistence"]
        keys = ("HOME", "USER", "PATH", "TMPDIR", "LANG", "LC_ALL", "HTTPS_PROXY", "HTTP_PROXY",
                "ALL_PROXY", "NO_PROXY", "QODER_PERSONAL_ACCESS_TOKEN")
        env = {key: os.environ[key] for key in keys if key in os.environ}
        env.update(environment)
        events = QoderEvents(emit, 128 * 1024 if batch else 16384)
        with task.open("rb") as stdin:
            code, output = run(argv, directory, timeout or (900 if batch else 120), limit=2 * 1024 * 1024,
                               stdin=stdin, env=env, cancelled=cancel, on_stdout=events.feed,
                               pass_fds=(lease_fd,) if lease_fd is not None else ())
        events.line(events.buffer)
        if code or events.failure:
            raise AIError(events.failure or classify_failure(output) or "agent_exit", "Qoder did not finish successfully.")
        if not events.finished or events.result is None:
            raise AIError("invalid_result", "Qoder did not return a terminal result.")
        try:
            result = json.loads(events.result)
        except (ValueError, RecursionError):
            raise AIError("invalid_result", "Qoder returned invalid JSON.") from None
        if not isinstance(result, dict):
            raise AIError("invalid_result", "Qoder must return a JSON object.")
        if batch and events.usage:
            (directory / "usage.json").write_text(json.dumps(events.usage), encoding="utf-8")
        return result
