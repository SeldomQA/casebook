"""Exercise Qoder isolation, terminal events, connectivity, and configured dispatch."""

import json
import os
from pathlib import Path
import queue
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch

from casebook.ai.adapters import AGENTS, CodexAdapter
from casebook.ai.case_execution import CaseExecution
from casebook.ai.config import SettingsStore
from casebook.ai.contracts import AIError, validate_shared
from casebook.ai.probes import agent_path, qoder_path
from casebook.ai.qoder import QoderAdapter, QoderEvents, QoderLoginManager, REQUIRED_FLAGS, _login_url


class _FakeOutput:
    def __init__(self):
        self.lines = queue.Queue()

    def readline(self):
        return self.lines.get()

    def close(self):
        pass


class _FakeProcess:
    def __init__(self, output, code=0, running=False):
        self.stdout = output
        self._code = code
        self._done = threading.Event()
        if not running:
            self._done.set()

    def wait(self, timeout=None):
        self._done.wait(timeout)
        return self._code

    def poll(self):
        return self._code if self._done.is_set() else None

    def terminate(self):
        self._code = -15
        self._done.set()
        self.stdout.lines.put(b"")

    def kill(self):
        self.terminate()


class QoderTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.adapter = QoderAdapter()

    def stream(self, value, **fields):
        return json.dumps({"type": "result", "subtype": "success", "is_error": False,
                           "result": json.dumps(value), **fields}).encode()

    def execute(self, runner, **kwargs):
        return self.adapter.execute("/fake/qoder", self.root, "Task", {"type": "object"},
                                    {"PYTHONPATH": "/casebook"}, lambda: False, lambda _event: None,
                                    run=runner, **kwargs)

    def test_registered_and_configurable(self):
        self.assertIsInstance(AGENTS["qoder"], QoderAdapter)
        validate_shared({"agents": {"qoder-local": {"adapter": "qoder"}}, "default_agent": "qoder-local"})
        with patch.dict(os.environ, {"QODER_BIN": "/custom/qoder"}):
            self.assertEqual(agent_path("qoder"), "/custom/qoder")
            self.assertEqual(agent_path("qoder", "/override"), "/override")
        with self.assertRaises(AIError):
            validate_shared({"agents": {"unknown": {"adapter": "unknown"}}})

    def test_cn_cli_discovery_and_desktop_path_fallback(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch("casebook.ai.probes.shutil.which", side_effect=lambda name: "/cli/qoderclicn" if name == "qoderclicn" else None):
            self.assertEqual(qoder_path(), "/cli/qoderclicn")
        binary = self.root / ".local/bin/qoderclicn"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\nexit 0\n")
        binary.chmod(0o755)
        with patch.dict(os.environ, {}, clear=True), \
                patch("casebook.ai.probes.shutil.which", return_value=None), \
                patch("casebook.ai.probes.Path.home", return_value=self.root):
            self.assertEqual(qoder_path(), str(binary))

    @unittest.skipUnless(os.name == "nt", "Windows native CLI install layout")
    def test_windows_native_cli_fallback_does_not_depend_on_refreshed_path(self):
        local = self.root / "AppData/Local"
        roaming = self.root / "AppData/Roaming"
        binary = local / "qodercli/qodercli.exe"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"")
        environment = {"LOCALAPPDATA": str(local), "APPDATA": str(roaming)}
        with patch.dict(os.environ, environment, clear=True), \
                patch("casebook.ai.probes.shutil.which", return_value=None), \
                patch("casebook.ai.probes.Path.home", return_value=self.root):
            self.assertEqual(qoder_path(), str(binary))
        cn_binary = self.root / ".qoder-cn/bin/qoderclicn/qoderclicn.exe"
        cn_binary.parent.mkdir(parents=True)
        cn_binary.write_bytes(b"")
        with patch.dict(os.environ, environment, clear=True), \
                patch("casebook.ai.probes.shutil.which", return_value=None), \
                patch("casebook.ai.probes.Path.home", return_value=self.root):
            self.assertEqual(qoder_path(cn=True), str(cn_binary))

    def test_browser_login_url_is_limited_to_qoder(self):
        url = "https://qoder.com/device/selectAccounts?challenge=fixture"
        self.assertEqual(_login_url("Please open:\n  " + url + "\n"), url)
        self.assertIsNone(_login_url("https://qoder.com.example/device"))
        self.assertIsNone(_login_url("http://qoder.com/device"))

    def test_cn_preset_does_not_fall_back_to_global_cli(self):
        with patch.dict(os.environ, {"QODER_BIN": "/global/qoder"}, clear=True), \
                patch("casebook.ai.probes.shutil.which", return_value=None), \
                patch("casebook.ai.probes.Path.home", return_value=self.root):
            self.assertIsNone(agent_path("qoder-cn"))
            self.assertEqual(AGENTS["qoder-cn"].probe(self.root, {}, {}).code, "executable_missing")

    def test_probe_requires_all_isolation_flags(self):
        with patch("casebook.ai.qoder.qoder_path", return_value=sys.executable), \
                patch("casebook.ai.qoder.run_command", side_effect=[(0, "Qoder 1.0"), (0, " ".join(REQUIRED_FLAGS))]):
            self.assertEqual(self.adapter.probe(self.root, {}, {}).state, "available")
        with patch("casebook.ai.qoder.qoder_path", return_value=sys.executable), \
                patch("casebook.ai.qoder.run_command", side_effect=[(0, "Qoder 1.0"), (0, "--print --output-format")]):
            self.assertEqual(self.adapter.probe(self.root, {}, {}).code, "unsupported_cli")

    def test_disabled_and_missing_installations(self):
        self.assertEqual(self.adapter.probe(self.root, {"enabled": False}, {}).state, "disabled")
        with patch("casebook.ai.qoder.qoder_path", return_value=None):
            self.assertEqual(self.adapter.probe(self.root, {}, {}).code, "executable_missing")

    def test_gateway_modes_and_process_controls(self):
        for mode, module, tool in (({}, "stdio_bridge", "run_registered_operation"),
                                   ({"browser": True}, "browser_bridge", "browser_step"),
                                   ({"batch": True}, "batch_bridge", "batch_action")):
            with self.subTest(mode=mode):
                def run(argv, directory, timeout, **kwargs):
                    config = json.loads((directory / "qoder-mcp.json").read_text())
                    server = config["mcpServers"]["casebook_diagnostic"]
                    self.assertEqual(server["args"], ["-m", "casebook.ai." + module, str(directory)])
                    self.assertEqual(server["includeTools"], [tool])
                    self.assertEqual(server["alwaysAllow"], [tool])
                    self.assertEqual(argv[argv.index("--tools") + 1], "")
                    self.assertEqual(argv[argv.index("--setting-sources") + 1], "")
                    self.assertIn("--strict-mcp-config", argv)
                    self.assertNotIn("--yolo", argv)
                    self.assertEqual(kwargs["pass_fds"], (42,))
                    self.assertTrue(callable(kwargs["cancelled"]))
                    self.assertIn(b'"type": "object"', kwargs["stdin"].read())
                    kwargs["on_stdout"](self.stream({"ok": True}) + b"\n")
                    return 0, ""
                self.assertEqual(self.execute(run, lease_fd=42, **mode), {"ok": True})

    def test_tool_free_sessions_have_no_servers(self):
        def run(argv, directory, timeout, **kwargs):
            self.assertEqual(json.loads((directory / "qoder-mcp.json").read_text()), {"mcpServers": {}})
            kwargs["on_stdout"](self.stream({"ok": True}))
            return 0, ""
        self.assertEqual(self.execute(run, tool_free=True), {"ok": True})

    def test_execute_preserves_windows_runtime_environment(self):
        values = {
            "USERPROFILE": r"C:\Users\tester",
            "APPDATA": r"C:\Users\tester\AppData\Roaming",
            "LOCALAPPDATA": r"C:\Users\tester\AppData\Local",
            "SYSTEMROOT": r"C:\Windows",
            "PATHEXT": ".EXE;.CMD",
            "QODER_CONFIG_DIR": r"C:\Users\tester\.qoder",
            "QODER_PERSONAL_ACCESS_TOKEN": "fixture-token",
        }

        def run(argv, directory, timeout, **kwargs):
            for key, value in values.items():
                self.assertEqual(kwargs["env"][key], value)
            kwargs["on_stdout"](self.stream({"ok": True}) + b"\n")
            return 0, ""

        with patch.dict(os.environ, values, clear=True):
            self.assertEqual(self.execute(run, tool_free=True), {"ok": True})

    def test_browser_login_reuses_the_waiting_link_and_reports_completion(self):
        binary = self.root / "qodercli.exe"
        binary.write_bytes(b"")
        store = SettingsStore(self.root)
        store.update(store.public()["revision"], {
            "agents": {"qoder-local": {"adapter": "qoder", "enabled": True}},
        })
        output = _FakeOutput()
        process = _FakeProcess(output, running=True)
        manager = QoderLoginManager(store)
        url = "https://qoder.com/device/selectAccounts?challenge=fixture"
        result = {}
        with patch("casebook.ai.qoder.qoder_path", return_value=str(binary)), \
                patch("casebook.ai.qoder.subprocess.Popen", return_value=process) as popen:
            starter = threading.Thread(target=lambda: result.update(manager.start("qoder-local")))
            starter.start()
            output.lines.put(("Please open:\n  " + url + "\n").encode())
            starter.join(3)
            self.assertFalse(starter.is_alive())
            self.assertEqual(result, {"state": "waiting", "url": url})
            self.assertEqual(manager.status("qoder-local"), {"state": "waiting", "url": url})
            self.assertEqual(manager.start("qoder-local"), {"state": "waiting", "url": url})
            self.assertEqual(popen.call_count, 1)
            output.lines.put(b"Login successful!\n")
            output.lines.put(b"")
            process._done.set()
            deadline = time.monotonic() + 2
            while manager.status("qoder-local")["state"] == "waiting" and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(manager.status("qoder-local"), {"state": "completed"})
        self.assertEqual(popen.call_args.args[0], [str(binary), "login"])
        self.assertEqual(popen.call_args.kwargs["env"]["NO_BROWSER"], "1")

    def test_browser_login_failure_does_not_return_cli_output(self):
        binary = self.root / "qodercli.exe"
        binary.write_bytes(b"")
        store = SettingsStore(self.root)
        store.update(store.public()["revision"], {
            "agents": {"qoder-local": {"adapter": "qoder", "enabled": True}},
        })
        output = _FakeOutput()
        output.lines.put(b"private diagnostic text\n")
        output.lines.put(b"")
        process = _FakeProcess(output, code=1)
        manager = QoderLoginManager(store)
        with patch("casebook.ai.qoder.qoder_path", return_value=str(binary)), \
                patch("casebook.ai.qoder.subprocess.Popen", return_value=process):
            result = manager.start("qoder-local")
        self.assertEqual(result, {"state": "failed"})

    def test_partial_events_keep_only_metadata(self):
        emitted = []
        events = QoderEvents(emitted.append)
        raw = b'{"type":"assistant","message":{"secret":"private"}}\n' + self.stream({"ok": True}) + b"\n"
        for chunk in (raw[:8], raw[8:40], raw[40:]):
            events.feed(chunk)
        self.assertEqual(json.loads(events.result), {"ok": True})
        self.assertEqual(emitted, ["message_completed", "turn_completed"])
        self.assertNotIn("private", repr(events.__dict__))

    def test_terminal_errors_fail_even_with_zero_exit(self):
        for raw, expected in ((self.stream({}, is_error=True, error_code="112"), "quota_exceeded"),
                              (self.stream({}, is_error=True, error_code=112), "quota_exceeded"),
                              (self.stream({}, is_error=True, result="Not logged in"), "authentication_required"),
                              (self.stream({}, subtype="error_max_turns"), "agent_exit"),
                              (self.stream({}, result="not json"), "invalid_result"),
                              (self.stream([]), "invalid_result"),
                              (b'{"type":"assistant"}\n', "invalid_result"),
                              (self.stream({}) + b"\n" + self.stream({}), "invalid_result")):
            with self.subTest(raw=raw):
                def run(*args, **kwargs):
                    kwargs["on_stdout"](raw)
                    return 0, ""
                with self.assertRaises(AIError) as error:
                    self.execute(run)
                self.assertEqual(error.exception.code, expected)

    def test_oversized_terminal_result_rejected(self):
        events = QoderEvents(lambda _event: None, limit=20)
        events.line(self.stream({"long": "x" * 30}))
        self.assertEqual(events.failure, "invalid_result")

    def test_connect_requires_exact_reply(self):
        with patch.object(self.adapter, "probe", return_value=Mock(state="available", version="1")), \
                patch.object(self.adapter, "execute", return_value={"ready": "CASEBOOK_READY"}) as execute:
            self.assertEqual(self.adapter.connect(self.root, {}, {}).code, "connected")
            self.assertTrue(execute.call_args.kwargs["tool_free"])
            execute.return_value = {"ready": "other"}
            self.assertEqual(self.adapter.connect(self.root, {}, {}).code, "invalid_reply")

    def test_single_case_evaluation_dispatches_to_qoder(self):
        execution = CaseExecution(None, None, None, None, None)
        task = {"agent_adapter": "qoder", "case": {"expected_results": ["Works"]}, "context": [], "tool_id": None}
        result = {"status": "blocked", "actual_result": "No evidence", "checks": [
            {"index": 1, "outcome": "unverified", "observation": "No evidence"}]}
        with patch.object(QoderAdapter, "execute", return_value=result) as qoder, \
                patch.object(CodexAdapter, "execute") as codex:
            self.assertEqual(execution.evaluate_case(task, "/fake/qoder", self.root, None)["status"], "blocked")
            qoder.assert_called_once()
            self.assertTrue(qoder.call_args.kwargs["tool_free"])
            codex.assert_not_called()

    def test_browser_execution_dispatches_to_qoder(self):
        settings = Mock()
        settings.read.return_value = ({}, {}, "revision", True)
        execution = CaseExecution(settings, None, None, None, None)
        task = {"agent_adapter": "qoder", "case": {"expected_results": ["Works"]},
                "context": [], "browser_url": "https://example.com"}
        result = {"status": "blocked", "actual_result": "No evidence", "checks": [
            {"index": 1, "outcome": "unverified", "observation": "No evidence"}]}
        with patch("casebook.ai.case_execution.ego_path", return_value="/fake/ego-browser"), \
                patch.object(QoderAdapter, "execute", return_value=result) as qoder, \
                patch.object(CodexAdapter, "execute") as codex:
            candidate, evidence = execution.execute_browser(task, "/fake/qoder", self.root, "job", 42)
            self.assertEqual(candidate["status"], "blocked")
            self.assertIsNone(evidence)
            self.assertTrue(qoder.call_args.kwargs["browser"])
            codex.assert_not_called()


if __name__ == "__main__":
    unittest.main()
