"""Check local process bounds and Codex event normalization without starting an Agent."""

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from casebook.ai.adapters import CodexAdapter, CodexEvents
from casebook.ai.contracts import AIError
from casebook.ai.probes import probe_agent, run_command, runner_entry


class ProcessTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def test_argument_vector_is_not_interpreted_by_a_shell(self):
        value = '$(touch SHOULD_NOT_EXIST); "literal"'
        code, output = run_command([sys.executable, "-c", "import sys; print(sys.argv[1])", value], self.root, 3)
        self.assertEqual(code, 0)
        self.assertEqual(output.strip(), value)
        self.assertFalse((self.root / "SHOULD_NOT_EXIST").exists())

    def test_streaming_keeps_stdout_chunks_separate_from_stderr(self):
        chunks = []
        code, output = run_command([sys.executable, "-c",
                                    "import sys; print('event'); print('diagnostic', file=sys.stderr)"],
                                   self.root, 3, on_stdout=chunks.append)
        self.assertEqual(code, 0)
        self.assertEqual(b"".join(chunks).replace(b"\r\n", b"\n"), b"event\n")
        self.assertEqual(output.replace("\r\n", "\n"), "diagnostic\n")

    def test_output_limit_counts_streamed_stdout_as_well_as_stderr(self):
        with self.assertRaises(AIError) as error:
            run_command([sys.executable, "-c", "print('x' * 1000)"], self.root, 3,
                        limit=100, on_stdout=lambda chunk: None)
        self.assertEqual(error.exception.code, "output_limit")

    def test_deadline_still_applies_after_child_closes_both_output_pipes(self):
        with self.assertRaises(AIError) as error:
            run_command([sys.executable, "-c", "import os,time; os.close(1); os.close(2); time.sleep(10)"],
                        self.root, .2)
        self.assertEqual(error.exception.code, "timeout")

    def test_cancellation_terminates_the_process(self):
        with self.assertRaises(AIError) as error:
            run_command([sys.executable, "-c", "import time; time.sleep(10)"], self.root, 3,
                        cancelled=lambda: True)
        self.assertEqual(error.exception.code, "cancelled")

    @unittest.skipUnless(os.name == "posix", "Creating symlinks requires extra Windows privileges")
    def test_runner_target_must_exist_inside_project_even_through_symlinks(self):
        tool = {"entrypoint_ref": "tests"}
        outside = self.root.parent / (self.root.name + "-outside")
        outside.write_text("fixture")
        self.addCleanup(outside.unlink)
        (self.root / "linked.py").symlink_to(outside)
        for target in (str(outside), "../" + outside.name, "linked.py", "missing.py"):
            with self.subTest(target=target), self.assertRaises(AIError):
                runner_entry(self.root, tool, {"entrypoints": {"tests": {"python": sys.executable, "target": target}}})
        (self.root / "test_safe.py").write_text("fixture")
        _, target = runner_entry(self.root, tool, {"entrypoints": {
            "tests": {"python": sys.executable, "target": "test_safe.py"},
        }})
        self.assertEqual(target, self.root / "test_safe.py")

    @unittest.skipUnless(os.name == "posix", "Agent probes are currently POSIX-only")
    def test_cli_probe_requires_required_flags_not_only_a_version_string(self):
        with patch("casebook.ai.probes.codex_path", return_value=sys.executable), \
             patch("casebook.ai.probes.run_command", side_effect=[(0, "codex-cli 1.0"), (0, "--json")]):
            self.assertEqual(probe_agent(self.root, {}, {}).code, "unsupported_cli")
        with patch("casebook.ai.probes.run_command") as run:
            self.assertEqual(probe_agent(self.root, {"enabled": False}, {}).state, "disabled")
            run.assert_not_called()

    def test_adapter_rejects_missing_invalid_and_symlinked_results(self):
        adapter = CodexAdapter()
        modes = ("missing", "invalid", "symlink") if os.name == "posix" else ("missing", "invalid")
        for mode in modes:
            with self.subTest(mode=mode), TemporaryDirectory(dir=self.root) as folder:
                directory = Path(folder)

                def run(*args, **kwargs):
                    result = directory / "result.json"
                    if mode == "invalid":
                        result.write_text("not JSON")
                    elif mode == "symlink":
                        target = directory / "other.json"
                        target.write_text("{}")
                        result.symlink_to(target)
                    return 0, ""

                with self.assertRaises(AIError) as error:
                    adapter.execute(sys.executable, directory, "Task", {}, {}, lambda: False,
                                    lambda event: None, run=run)
                self.assertEqual(error.exception.code, "invalid_result")


class EventTests(unittest.TestCase):
    def test_partial_lines_keep_only_normalized_events_and_valid_usage(self):
        codes = []
        events = CodexEvents(codes.append)
        raw = json.dumps({"type": "item.completed", "item": {
            "type": "agent_message", "text": "DO_NOT_LOG_THIS",
        }}).encode() + b"\n"
        events.feed(raw[:15])
        self.assertEqual(codes, [])
        events.feed(raw[15:])
        events.line(json.dumps({"type": "turn.completed", "usage": {
            "input_tokens": 50, "cached_input_tokens": True, "output_tokens": -1, "secret": 20,
        }}))
        self.assertEqual(codes, ["message_completed", "turn_completed"])
        self.assertEqual(events.usage, {"input_tokens": 50})
        self.assertNotIn("DO_NOT_LOG_THIS", str(codes))

    def test_malformed_events_are_bounded_and_do_not_break_the_stream(self):
        codes = []
        events = CodexEvents(codes.append)
        for raw in (b"not-json", b"[]", b'{"type":12}'):
            events.line(raw)
        for _ in range(150):
            events.line(b'{"type":"turn.started"}')
        self.assertEqual(len(codes), 100)
        self.assertEqual(codes[:3], ["unparsed_agent_event", "unknown_agent_event", "unknown_agent_event"])

    def test_authentication_failure_is_classified_without_retaining_raw_message(self):
        codes = []
        events = CodexEvents(codes.append)
        events.line(b'{"type":"turn.failed","error":"Not logged in: private details"}')
        self.assertEqual(events.failure, "authentication_required")
        self.assertEqual(codes, ["turn_failed"])


if __name__ == "__main__":
    unittest.main()
