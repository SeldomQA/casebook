"""Verify independent diagnostic receipts and test-runner evidence, without launching Codex."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from casebook.ai.config import SettingsStore
from casebook.ai.contracts import AIError
from casebook.ai.diagnostics import Diagnostics
from casebook.ai.operations import RegisteredTool
from casebook.ai.pytest_plugin import CollectionRecorder


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.diagnostics = Diagnostics(SettingsStore(self.root), Mock())
        self.job = "test-job"
        with self.diagnostics.database() as db:
            db.execute("INSERT INTO diagnostics VALUES (?,?,?,?,?,?)",
                       (self.job, "request", "hash", "running", time.time(), json.dumps({"revision": "revision"})))

    def session(self, invoke):
        done = Event()
        done.set()
        session = {"token": "test-token", "expires": time.monotonic() + 60, "tool_id": "todos",
                   "operation": RegisteredTool("read", "local", "read", {}, invoke),
                   "directory": self.root, "inputs": {}, "stop": Event(), "accepting": True,
                   "receipt": None, "call_digest": None, "claimed": False, "operation_done": done}
        self.diagnostics.active[self.job] = session
        return session

    def test_repeated_tool_call_reuses_receipt_and_does_not_replay_side_effects(self):
        invoke = Mock(return_value={"ok": True, "code": "http_200"})
        self.session(invoke)
        first = self.diagnostics.call(self.job, "test-token")
        second = self.diagnostics.call(self.job, "test-token")
        self.assertEqual(first, second)
        invoke.assert_called_once()
        self.assertEqual(json.loads((self.root / "receipt.json").read_text()), first)
        events = self.diagnostics.get(self.job)["events"]
        self.assertEqual([event["code"] for event in events], ["tool_completed"])

    def test_failed_tool_call_also_has_a_stable_receipt_without_automatic_retry(self):
        invoke = Mock(side_effect=OSError("connection lost"))
        self.session(invoke)
        first = self.diagnostics.call(self.job, "test-token")
        self.assertFalse(first["ok"])
        self.assertEqual(first["code"], "tool_error")
        self.assertEqual(self.diagnostics.call(self.job, "test-token"), first)
        invoke.assert_called_once()

    def test_unauthorized_expired_cancelled_and_out_of_scope_calls_do_not_execute(self):
        invoke = Mock()
        session = self.session(invoke)
        with self.assertRaises(AIError) as error:
            self.diagnostics.call(self.job, "wrong-token")
        self.assertEqual(error.exception.code, "unauthorized")
        with self.assertRaises(AIError):
            self.diagnostics.call(self.job, "test-token", {"tool_id": "other", "operation_id": "read"})
        session["expires"] = 0
        with self.assertRaises(AIError) as error:
            self.diagnostics.call(self.job, "test-token")
        self.assertEqual(error.exception.code, "expired")
        session["expires"] = time.monotonic() + 60
        session["stop"].set()
        with self.assertRaises(AIError) as error:
            self.diagnostics.call(self.job, "test-token")
        self.assertEqual(error.exception.code, "cancelled")
        invoke.assert_not_called()

    def test_concurrent_duplicate_call_is_busy_until_first_receipt_is_ready(self):
        entered, release = Event(), Event()

        def invoke(*args):
            entered.set()
            if not release.wait(3):
                raise AssertionError("Test did not release the executor")
            return {"ok": True}

        self.session(invoke)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.diagnostics.call, self.job, "test-token")
            try:
                self.assertTrue(entered.wait(2))
                with self.assertRaises(AIError) as error:
                    self.diagnostics.call(self.job, "test-token")
                self.assertEqual(error.exception.code, "tool_busy")
            finally:
                release.set()
            self.assertTrue(pending.result(timeout=3)["ok"])

    def test_terminal_state_cannot_be_overwritten_and_event_cursor_does_not_replay(self):
        with self.diagnostics.database() as db:
            self.assertTrue(self.diagnostics._transition(db, self.job, "succeeded", "verified"))
            self.assertFalse(self.diagnostics._transition(db, self.job, "failed", "late_failure"))
        record = self.diagnostics.get(self.job)
        self.assertEqual(record["state"], "succeeded")
        self.assertEqual(self.diagnostics.get(self.job, after=record["events"][-1]["seq"])["events"], [])
        self.assertEqual(self.diagnostics.verified("different-revision", "agent_id"), {})


class RunnerEvidenceTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.diagnostics = Diagnostics(SettingsStore(self.root), Mock())

    def execute(self, xml, nodes=("test_fixture.py::test_one",), *, total=None, xfails=(), expected=(), code=0):
        def run(argv, cwd, timeout, **kwargs):
            # Simulate independent runner artifacts, not the diagnostic's calculated result.
            (self.root / "junit.xml").write_text(xml)
            (self.root / "pytest-collection.json").write_text(json.dumps({
                "node_ids": list(nodes), "collected_total": len(nodes) if total is None else total,
                "expected_failures": list(xfails),
            }))
            self.assertNotIn("PYTEST_ADDOPTS", kwargs["env"])
            self.assertEqual(kwargs["cancelled"](), False)
            return code, ""

        with patch("casebook.ai.diagnostics.run_command", side_effect=run):
            return self.diagnostics.run_tests(Path(sys.executable), self.root / "test_fixture.py",
                                               self.root, Event(), expected)

    def test_success_requires_real_collected_tests_and_all_expected_ids(self):
        result = self.execute('<testsuite><testcase classname="test_fixture" name="test_one"/></testsuite>',
                              expected=("test_fixture.py::test_one",))
        self.assertTrue(result["ok"])
        self.assertTrue(result["observed"])
        self.assertEqual(result["counts"]["passed"], 1)
        self.assertEqual(len(result["report_sha256"]), 64)

    def test_empty_incomplete_skipped_xfail_and_missing_tests_are_not_green(self):
        case = '<testcase classname="test_fixture" name="test_one"/>'
        for xml, options in (("<testsuite/>", {"nodes": ()}),
                             (f"<testsuite>{case}</testsuite>", {"total": 2}),
                             (f"<testsuite>{case}</testsuite>", {"xfails": ("test_fixture.py::test_one",)}),
                             (f"<testsuite>{case}</testsuite>", {"expected": ("missing.py::test_missing",)}),
                             ("<testsuite><testcase><skipped/></testcase></testsuite>", {}),
                             ("<testsuite><testcase><failure/></testcase></testsuite>", {}),
                             (f"<testsuite>{case}</testsuite>", {"code": 1})):
            with self.subTest(xml=xml, options=options):
                self.assertFalse(self.execute(xml, **options)["ok"])

    def test_invalid_or_entity_bearing_reports_are_rejected(self):
        for xml in ("<broken", "<html/>", "<!DOCTYPE testsuite><testsuite/>", "<testsuite>\x00</testsuite>"):
            with self.subTest(xml=xml), self.assertRaises(AIError) as error:
                self.execute(xml)
            self.assertEqual(error.exception.code, "invalid_report")

    def test_collection_plugin_keeps_true_total_and_tracks_dynamic_xfail(self):
        destination = self.root / "collection.json"
        recorder = CollectionRecorder(destination)
        items = [SimpleNamespace(nodeid=f"test_{index}", get_closest_marker=lambda name: None)
                 for index in range(4001)]
        recorder.pytest_collection_finish(SimpleNamespace(items=items))
        recorder.pytest_runtest_logreport(SimpleNamespace(nodeid="test_0", wasxfail="known issue"))
        recorder.pytest_sessionfinish(None, 0)
        evidence = json.loads(destination.read_text())
        self.assertEqual(evidence["collected_total"], 4001)
        self.assertEqual(len(evidence["node_ids"]), 4000)
        self.assertEqual(evidence["expected_failures"], ["test_0"])


if __name__ == "__main__":
    unittest.main()
