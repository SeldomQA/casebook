"""Verify the WorkBuddy bundled launcher, scoped gateway, and real terminal error shape."""

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from casebook.ai.adapters import AGENTS, CodexAdapter
from casebook.ai.case_execution import CaseExecution
from casebook.ai.config import SettingsStore
from casebook.ai.contracts import AIError, ProbeResult, validate_shared
from casebook.ai.probes import agent_path, workbuddy_command, workbuddy_path
from casebook.ai.workbuddy import (
    WorkBuddyAdapter, WorkBuddyEvents, WorkBuddyLoginManager, REQUIRED_FLAGS,
    _authorization_url, launch_environment,
)


class _FakeProcess:
    def __init__(self):
        self.returncode = None
        self.pid = 12345

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9

    def terminate(self):
        self.returncode = -15


class WorkBuddyTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.adapter = WorkBuddyAdapter()

    @staticmethod
    def terminal(value, **fields):
        return json.dumps({"type": "result", "subtype": "success", "is_error": False,
                           "result": json.dumps(value), **fields}).encode()

    def execute(self, run, **kwargs):
        return self.adapter.execute("/fake/codebuddy", self.root, "Task", {"type": "object"},
                                    {"PYTHONPATH": "/casebook"}, lambda: False, lambda _event: None,
                                    run=run, **kwargs)

    def test_registration_and_configuration(self):
        self.assertIsInstance(AGENTS["workbuddy"], WorkBuddyAdapter)
        validate_shared({"agents": {"workbuddy-local": {"adapter": "workbuddy"}},
                         "default_agent": "workbuddy-local"})
        with patch.dict(os.environ, {"WORKBUDDY_BIN": "/custom/codebuddy"}):
            self.assertEqual(agent_path("workbuddy"), "/custom/codebuddy")
            self.assertEqual(workbuddy_path("/override"), "/override")

    def test_bundle_environment_is_scoped_to_shipped_bundle(self):
        executable = self.root / "cli/bin/codebuddy"
        bundle = self.root / "cli/dist/codebuddy-lite-wb.mjs"
        bundle.parent.mkdir(parents=True)
        bundle.touch()
        with patch.dict(os.environ, {}, clear=True), \
                patch("casebook.ai.workbuddy.Path.home", return_value=self.root):
            env = launch_environment(executable)
            self.assertEqual(env["CODEBUDDY_FORCE_LITE_WB_BUNDLE"], "1")
            self.assertEqual(env["CODEBUDDY_CONFIG_DIR"], str(self.root / ".workbuddy"))
            self.assertEqual(launch_environment("/standalone/codebuddy"), {})
        with patch.dict(os.environ, {"WORKBUDDY_CONFIG_DIR": "/custom/config"}):
            self.assertEqual(launch_environment(executable)["CODEBUDDY_CONFIG_DIR"], "/custom/config")

    def test_resolves_user_app_without_shell_path(self):
        binary = self.root / "Applications/WorkBuddy.app/Contents/Resources/app.asar.unpacked/cli/bin/codebuddy"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\nexit 0\n")
        binary.chmod(0o755)
        real_is_file = Path.is_file
        def is_file(path):
            # Hide the real system install, while using real files for the user install.
            return False if str(path).startswith("/Applications/") else real_is_file(path)
        with patch.dict(os.environ, {}, clear=True), \
                patch("casebook.ai.probes.Path.home", return_value=self.root), \
                patch("pathlib.Path.is_file", is_file):
            self.assertEqual(workbuddy_path(), str(binary))

    @unittest.skipUnless(os.name == "nt", "Windows WorkBuddy desktop install layout")
    def test_resolves_windows_desktop_cli_and_runs_bundled_script_with_node(self):
        program_files = self.root / "Program Files"
        binary = program_files / "WorkBuddy/versions/5.13.2/resources/app.asar.unpacked/cli/bin/codebuddy"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/usr/bin/env node\n", encoding="utf-8")
        node = self.root / ".workbuddy/binaries/node/versions/22.23.4-6/node.exe"
        node.parent.mkdir(parents=True)
        node.write_bytes(b"")
        with patch.dict(os.environ, {"PROGRAMFILES": str(program_files)}, clear=True), \
                patch("casebook.ai.probes.shutil.which", return_value=None), \
                patch("casebook.ai.probes.Path.home", return_value=self.root):
            self.assertEqual(workbuddy_path(), str(binary))
            self.assertEqual(workbuddy_command(str(binary)), [str(node), str(binary)])

    def test_probe_requires_isolation_flags(self):
        with patch("casebook.ai.workbuddy.workbuddy_path", return_value=sys.executable), \
                patch("casebook.ai.workbuddy.run_command", side_effect=[(0, "2.181.0"), (0, " ".join(REQUIRED_FLAGS))]):
            self.assertEqual(self.adapter.probe(self.root, {}, {}).state, "available")
        with patch("casebook.ai.workbuddy.workbuddy_path", return_value=sys.executable), \
                patch("casebook.ai.workbuddy.run_command", side_effect=[(0, "2.181.0"), (0, "--print --output-format")]):
            self.assertEqual(self.adapter.probe(self.root, {}, {}).code, "unsupported_cli")
        self.assertEqual(self.adapter.probe(self.root, {"enabled": False}, {}).state, "disabled")
        with patch("casebook.ai.workbuddy.workbuddy_path", return_value=None):
            self.assertEqual(self.adapter.probe(self.root, {}, {}).code, "executable_missing")

    def test_browser_login_url_is_limited_to_workbuddy_domains(self):
        url = "https://copilot.tencent.com/login?platform=CLI&state=fixture"
        self.assertEqual(_authorization_url(url), url)
        self.assertIsNone(_authorization_url("https://example.com/login"))
        self.assertIsNone(_authorization_url("http://copilot.tencent.com/login"))

    def test_browser_login_starts_local_gateway_and_reports_completion(self):
        binary = self.root / "codebuddy.cmd"
        binary.write_bytes(b"")
        store = SettingsStore(self.root)
        store.update(store.public()["revision"], {
            "agents": {"workbuddy-local": {"adapter": "workbuddy", "enabled": True}},
        })
        manager = WorkBuddyLoginManager(store)
        process = _FakeProcess()
        url = "https://copilot.tencent.com/login?platform=CLI&state=fixture"
        authenticated = False
        calls = []

        def api(port, secret, path, payload=None, timeout=3):
            calls.append((path, payload))
            if path == "/api/v1/auth/account/status":
                return {"authenticated": authenticated}
            if path == "/api/v1/auth/account/login":
                return {"success": True, "authUrl": url}
            raise AssertionError(path)

        def stop(active):
            active.returncode = -15

        with patch("casebook.ai.workbuddy.workbuddy_path", return_value=str(binary)), \
                patch("casebook.ai.workbuddy.subprocess.Popen", return_value=process) as popen, \
                patch("casebook.ai.workbuddy._login_api", side_effect=api), \
                patch("casebook.ai.workbuddy._terminate_command", side_effect=stop):
            self.assertEqual(manager.start("workbuddy-local"), {"state": "waiting", "url": url})
            self.assertEqual(calls[-1], ("/api/v1/auth/account/login", {"method": "internal"}))
            secret = popen.call_args.kwargs["env"]["CODEBUDDY_GATEWAY_PASSWORD"]
            self.assertGreaterEqual(len(secret), 16)
            self.assertIn("--serve", popen.call_args.args[0])
            self.assertIn("--auth", popen.call_args.args[0])
            authenticated = True
            deadline = time.monotonic() + 3
            while manager.status("workbuddy-local")["state"] == "waiting" and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertEqual(manager.status("workbuddy-local"), {"state": "completed"})
            self.assertIsNotNone(process.returncode)

    def test_bundled_cli_directs_users_to_standalone_login(self):
        binary = self.root / "bundle/bin/codebuddy"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/usr/bin/env node\n")
        bundle = self.root / "bundle/dist/codebuddy-lite-wb.mjs"
        bundle.parent.mkdir(parents=True)
        bundle.touch()
        store = SettingsStore(self.root)
        store.update(store.public()["revision"], {
            "agents": {"workbuddy-local": {"adapter": "workbuddy", "enabled": True}},
        })
        manager = WorkBuddyLoginManager(store)
        with patch("casebook.ai.workbuddy.workbuddy_path", return_value=str(binary)), \
                patch("casebook.ai.workbuddy.Path.home", return_value=self.root), \
                self.assertRaises(AIError) as error:
            manager.start("workbuddy-local")
        self.assertEqual(error.exception.code, "login_unavailable")

    def test_gateway_modes_and_process_isolation(self):
        for mode, module, tool in (({}, "stdio_bridge", "run_registered_operation"),
                                   ({"browser": True}, "browser_bridge", "browser_step"),
                                   ({"batch": True}, "batch_bridge", "batch_action")):
            with self.subTest(mode=mode):
                def run(argv, directory, timeout, **kwargs):
                    server = json.loads((directory / "workbuddy-mcp.json").read_text())["mcpServers"]["casebook_diagnostic"]
                    self.assertEqual(server["args"], ["-m", "casebook.ai." + module, str(directory)])
                    self.assertEqual(argv[argv.index("--allowedTools") + 1], "mcp__casebook_diagnostic__" + tool)
                    qualified = "mcp__casebook_diagnostic__" + tool
                    self.assertIn(qualified, argv[argv.index("--append-system-prompt") + 1])
                    self.assertIn(f"NoDefer({qualified})", argv[argv.index("--tools") + 1])
                    denied = argv[argv.index("--disallowedTools") + 1].split(",")
                    self.assertTrue({"Bash", "Read", "Write", "ComputerUse"}.issubset(denied))
                    self.assertEqual(argv[argv.index("--setting-sources") + 1], "")
                    self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
                    self.assertIn("--strict-mcp-config", argv)
                    self.assertNotIn("--dangerously-skip-permissions", argv)
                    self.assertNotIn("CODEBUDDY_IS_SANDBOX", kwargs["env"])
                    self.assertEqual(kwargs["pass_fds"], (42,))
                    self.assertTrue(callable(kwargs["cancelled"]))
                    kwargs["on_stdout"](self.terminal({"ok": True}))
                    return 0, ""
                with patch.dict(os.environ, {"CODEBUDDY_IS_SANDBOX": "1"}):
                    self.assertEqual(self.execute(run, lease_fd=42, **mode), {"ok": True})

    def test_execute_preserves_windows_runtime_environment(self):
        values = {
            "USERPROFILE": r"C:\Users\tester",
            "APPDATA": r"C:\Users\tester\AppData\Roaming",
            "LOCALAPPDATA": r"C:\Users\tester\AppData\Local",
            "SYSTEMROOT": r"C:\Windows",
            "TEMP": r"C:\Users\tester\AppData\Local\Temp",
            "PATHEXT": ".EXE;.CMD",
            "NODE_EXTRA_CA_CERTS": r"C:\certificates\ca.pem",
        }

        def run(argv, directory, timeout, **kwargs):
            for key, value in values.items():
                self.assertEqual(kwargs["env"][key], value)
            kwargs["on_stdout"](self.terminal({"ok": True}))
            return 0, ""

        with patch.dict(os.environ, values, clear=True):
            self.assertEqual(self.execute(run, tool_free=True), {"ok": True})

    def test_tool_free_sessions_expose_no_gateway(self):
        def run(argv, directory, timeout, **kwargs):
            self.assertEqual(json.loads((directory / "workbuddy-mcp.json").read_text()), {"mcpServers": {}})
            self.assertNotIn("--allowedTools", argv)
            self.assertEqual(argv[argv.index("--tools") + 1], "")
            kwargs["on_stdout"](self.terminal({"ready": True}))
            return 0, ""
        self.assertEqual(self.execute(run, tool_free=True), {"ready": True})

    def test_observed_authentication_failure_with_zero_exit_is_rejected(self):
        # Captured from WorkBuddy's bundled 2.181.0 CLI during live probing.
        raw = b'{"type":"result","subtype":"error_during_execution","is_error":true,"errors":["Authentication required. Please use /login command to sign in to your account"]}'
        def run(*args, **kwargs):
            kwargs["on_stdout"](raw)
            return 0, ""
        with self.assertRaises(AIError) as error:
            self.execute(run)
        self.assertEqual(error.exception.code, "authentication_required")

    def test_bundled_cli_missing_authorization_does_not_claim_desktop_logged_out(self):
        def run(*args, **kwargs):
            kwargs["on_stdout"](self.terminal({}, is_error=True, subtype="error_during_execution",
                                                 errors=["Authentication required. Please use /login"]))
            return 0, ""
        with patch("casebook.ai.workbuddy.launch_environment", return_value={"CODEBUDDY_FORCE_LITE_WB_BUNDLE": "1"}), \
                self.assertRaises(AIError) as error:
            self.execute(run)
        self.assertEqual(error.exception.code, "desktop_auth_unavailable")
        with patch.object(self.adapter, "probe", return_value=ProbeResult("available", "installation_checked", "2.181.0")), \
                patch.object(self.adapter, "execute", side_effect=AIError("authentication_required", "No authorization")), \
                patch("casebook.ai.workbuddy.launch_environment", return_value={"CODEBUDDY_FORCE_LITE_WB_BUNDLE": "1"}):
            self.assertEqual(self.adapter.connect(self.root, {}, {}).code, "desktop_auth_unavailable")

    def test_missing_invalid_and_duplicate_terminal_results_fail(self):
        for raw in (b'{"type":"assistant"}', self.terminal([], result="not json"),
                    self.terminal([]), self.terminal({}) + b"\n" + self.terminal({})):
            with self.subTest(raw=raw):
                def run(*args, **kwargs):
                    kwargs["on_stdout"](raw)
                    return 0, ""
                with self.assertRaises(AIError) as error:
                    self.execute(run)
                self.assertEqual(error.exception.code, "invalid_result")

    def test_partial_stream_metadata_and_usage(self):
        emitted = []
        events = WorkBuddyEvents(emitted.append)
        raw = b'{"type":"assistant","message":{"secret":"private"}}\n' + self.terminal(
            {"ok": True}, usage={"input_tokens": 30, "cache_read_input_tokens": 20, "output_tokens": 5,
                                 "invalid": 1}) + b"\n"
        for chunk in (raw[:5], raw[5:70], raw[70:]):
            events.feed(chunk)
        self.assertEqual(emitted, ["message_completed", "turn_completed"])
        self.assertEqual(events.usage, {"input_tokens": 30, "cached_input_tokens": 20, "output_tokens": 5})
        self.assertNotIn("private", repr(events.__dict__))
        events.line(b'{"type":[]}')
        self.assertEqual(emitted[-1], "unknown_agent_event")
        events = WorkBuddyEvents(lambda _: None, limit=10)
        events.line(self.terminal({"large": "x" * 20}))
        self.assertEqual(events.failure, "invalid_result")

    def test_connect_requires_exact_reply(self):
        with patch.object(self.adapter, "probe", return_value=ProbeResult("available", "installation_checked", "2.181.0")), \
                patch("casebook.ai.workbuddy.workbuddy_path", return_value="/fake/codebuddy"), \
                patch.object(self.adapter, "execute", return_value={"ready": "CASEBOOK_READY"}) as execute:
            self.assertEqual(self.adapter.connect(self.root, {}, {}).code, "connected")
            self.assertTrue(execute.call_args.kwargs["tool_free"])
            execute.return_value = {"ready": "wrong"}
            self.assertEqual(self.adapter.connect(self.root, {}, {}).code, "invalid_reply")
            execute.side_effect = AIError("authentication_required", "Sign in")
            self.assertEqual(self.adapter.connect(self.root, {}, {}).code, "authentication_required")

    def test_single_case_uses_workbuddy_for_evaluation_and_browser(self):
        settings = Mock()
        settings.read.return_value = ({}, {}, "revision", True)
        execution = CaseExecution(settings, None, None, None, None)
        task = {"agent_adapter": "workbuddy", "case": {"expected_results": ["Works"]},
                "context": [], "tool_id": None, "browser_url": "https://example.com"}
        result = {"status": "blocked", "actual_result": "No evidence", "checks": [
            {"index": 1, "outcome": "unverified", "observation": "No evidence"}]}
        with patch.object(WorkBuddyAdapter, "execute", return_value=result) as workbuddy, \
                patch.object(CodexAdapter, "execute") as codex, \
                patch("casebook.ai.case_execution.ego_path", return_value="/fake/ego-browser"):
            self.assertEqual(execution.evaluate_case(task, "/fake/codebuddy", self.root, None)["status"], "blocked")
            self.assertTrue(workbuddy.call_args.kwargs["tool_free"])
            candidate, evidence = execution.execute_browser(task, "/fake/codebuddy", self.root, "job", 42)
            self.assertEqual(candidate["status"], "blocked")
            self.assertIsNone(evidence)
            self.assertTrue(workbuddy.call_args.kwargs["browser"])
            codex.assert_not_called()


if __name__ == "__main__":
    unittest.main()
