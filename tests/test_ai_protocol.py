"""Verify task-local MCP framing and receipt responses without an external MCP client."""

import json
import io
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from casebook.ai.batch_bridge import batch_dispatch
from casebook.ai.bridge import call_registered_operation
from casebook.ai.stdio_bridge import dispatch


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def test_tool_requires_the_registered_name_and_empty_arguments(self):
        for params in ({"name": "arbitrary"}, {"name": "run_registered_operation", "arguments": {"command": "x"}}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                dispatch("tools/call", params, self.root)
        self.assertFalse((self.root / "mcp-request").exists())

    def test_only_receipt_id_is_returned_to_agent(self):
        (self.root / "mcp-reply.json").write_text(json.dumps({"receipt_id": "receipt-one", "secret": "private"}))
        result = dispatch("tools/call", {"name": "run_registered_operation"}, self.root)
        self.assertEqual(json.loads(result["content"][0]["text"]), {"receipt_id": "receipt-one"})
        self.assertTrue((self.root / "mcp-request").exists())

    def test_invalid_oversized_or_symlinked_reply_becomes_tool_error(self):
        reply = self.root / "mcp-reply.json"
        for raw in ("invalid JSON", "{}", " " * 1025):
            with self.subTest(raw=raw[:20]):
                reply.write_text(raw)
                self.assertTrue(dispatch("tools/call", {"name": "run_registered_operation"}, self.root)["isError"])
        reply.unlink()
        target = self.root / "other.json"
        target.write_text('{"receipt_id":"untrusted"}')
        reply.symlink_to(target)
        self.assertTrue(dispatch("tools/call", {"name": "run_registered_operation"}, self.root)["isError"])

    def test_missing_receipt_times_out_as_tool_error(self):
        with patch("casebook.ai.stdio_bridge.time.monotonic", side_effect=[0, 66]):
            result = dispatch("tools/call", {"name": "run_registered_operation"}, self.root)
        self.assertTrue(result["isError"])

    def test_stdio_ignores_noise_and_notifications_but_replies_to_requests(self):
        messages = ["not JSON", "[]", json.dumps({"method": "notifications/initialized"}),
                    json.dumps({"id": 1, "method": "ping"}),
                    json.dumps({"id": 2, "method": "unknown"}),
                    json.dumps({"id": 3, "method": "tools/call", "params": {"name": "wrong"}}),
                    json.dumps({"id": 4, "method": "initialize", "params": {"protocolVersion": "test"}})]
        process = subprocess.run([sys.executable, "-m", "casebook.ai.stdio_bridge", str(self.root)],
                                 input="\n".join(messages) + "\n", text=True, capture_output=True, timeout=5)
        self.assertEqual(process.returncode, 0, process.stderr)
        replies = [json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual([reply["id"] for reply in replies], [1, 2, 3, 4])
        self.assertEqual(replies[0]["result"], {})
        self.assertEqual(replies[1]["error"]["code"], -32601)
        self.assertEqual(replies[2]["error"]["code"], -32602)
        self.assertEqual(replies[3]["result"]["protocolVersion"], "test")

    def test_batch_bridge_ignores_a_stale_reply_until_matching_request_arrives(self):
        reply = self.root / "batch-reply.json"
        reply.write_text(json.dumps({"id": "old-request", "result": {"stale": True}}))

        def respond(_seconds):
            request = json.loads((self.root / "batch-request.json").read_text())
            reply.write_text(json.dumps({"id": request["id"], "result": {"saved": True}}))

        with patch("casebook.ai.batch_bridge.time.sleep", side_effect=respond):
            result = batch_dispatch("tools/call", {"name": "batch_action", "arguments": {
                "action": "progress", "note": "fixture",
            }}, self.root)
        self.assertFalse(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"]), {"saved": True})

    def test_cli_bridge_rejects_missing_token_or_remote_gateway_without_network(self):
        for environment in ({}, {"CASEBOOK_DIAGNOSTIC_TOKEN": "token", "CASEBOOK_DIAGNOSTIC_URL": "https://example.com"}):
            with self.subTest(environment=environment), patch.dict(os.environ, environment, clear=True), \
                 patch("casebook.ai.bridge.build_opener") as opener, self.assertRaises(ValueError):
                call_registered_operation()
            opener.assert_not_called()

    def test_cli_bridge_binds_inputs_and_token_to_the_local_gateway(self):
        source = self.root / "inputs.json"
        source.write_text('{"id":"one"}')
        environment = {"CASEBOOK_DIAGNOSTIC_URL": "http://127.0.0.1:8090/diagnostic",
                       "CASEBOOK_DIAGNOSTIC_TOKEN": "local-token", "CASEBOOK_DIAGNOSTIC_DIR": str(self.root)}
        with patch.dict(os.environ, environment), patch("casebook.ai.bridge.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(b'{"receipt_id":"one"}')
            self.assertEqual(call_registered_operation("todos", "lookup", source, "call-one"), {"receipt_id": "one"})
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.get_header("Authorization"), "Bearer local-token")
            self.assertEqual(json.loads(request.data), {"tool_id": "todos", "operation_id": "lookup",
                                                       "inputs": {"id": "one"}, "call_id": "call-one"})

    def test_cli_bridge_rejects_symlinked_or_oversized_inputs_before_dispatch(self):
        source = self.root / "inputs.json"
        source.write_text(" " * 16385)
        link = self.root / "linked.json"
        link.symlink_to(source)
        environment = {"CASEBOOK_DIAGNOSTIC_URL": "http://127.0.0.1:8090/diagnostic",
                       "CASEBOOK_DIAGNOSTIC_TOKEN": "local-token", "CASEBOOK_DIAGNOSTIC_DIR": str(self.root)}
        for path in (source, link):
            with self.subTest(path=path), patch.dict(os.environ, environment), \
                 patch("casebook.ai.bridge.build_opener") as opener, self.assertRaises(ValueError):
                call_registered_operation("todos", "lookup", path, "call-one")
            opener.assert_not_called()


if __name__ == "__main__":
    unittest.main()
