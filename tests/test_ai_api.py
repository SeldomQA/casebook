"""Check local AI API authorization and configuration revisions without external processes."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import time
from unittest.mock import patch

from casebook.app import EventBroker, create_app
from casebook.ai.adapters import AGENTS
from casebook.ai.contracts import ProbeResult


class AiApiTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.app = create_app(self.root, [], watch=False)
        self.client = self.app.test_client()
        self.settings = self.client.get("/api/ai/settings").json
        self.headers = {"Origin": "http://localhost", "X-Casebook-AI-Token": self.settings["token"]}

    def test_configuration_writes_require_both_same_origin_and_current_token(self):
        body = {"revision": self.settings["revision"], "changes": {}}
        for headers in ({}, {"Origin": "http://localhost"},
                        {"X-Casebook-AI-Token": self.settings["token"]},
                        {**self.headers, "Origin": "https://other.example"}):
            with self.subTest(headers=headers):
                response = self.client.put("/api/ai/settings", json=body, headers=headers)
                self.assertEqual(response.status_code, 403)
        self.assertFalse((self.root / ".casebook/ai.yaml").exists())

    def test_remote_peer_or_nonlocal_host_cannot_read_ai_settings(self):
        response = self.client.get("/api/ai/settings", environ_overrides={"REMOTE_ADDR": "192.0.2.1"})
        self.assertEqual(response.status_code, 403)
        response = self.client.get("/api/ai/settings", base_url="http://casebook.example")
        self.assertEqual(response.status_code, 403)

    def test_revision_conflict_and_invalid_patch_leave_saved_settings_unchanged(self):
        body = {"revision": self.settings["revision"], "changes": {
            "agents": {"codex": {"adapter": "codex", "enabled": False}},
        }}
        response = self.client.put("/api/ai/settings", json=body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        original = (self.root / ".casebook/ai.yaml").read_bytes()
        stale = self.client.put("/api/ai/settings", json=body, headers=self.headers)
        self.assertEqual((stale.status_code, stale.json["code"]), (409, "config_conflict"))
        body = {"revision": response.json["revision"], "changes": {"unknown_setting": True}}
        self.assertEqual(self.client.put("/api/ai/settings", json=body, headers=self.headers).status_code, 400)
        self.assertEqual((self.root / ".casebook/ai.yaml").read_bytes(), original)

    def test_agent_path_is_local_validated_and_clearable(self):
        binary = self.root / "qoderclicn"
        binary.touch()
        binary.chmod(0o755)
        def save(revision, **changes):
            return self.client.put("/api/ai/settings", headers=self.headers,
                                   json={"revision": revision, "changes": changes})
        revision = self.settings["revision"]
        for path in ("qoderclicn", str(self.root / "missing"), str(binary)):
            response = save(revision, agent_paths={"cn": path}, agents={"cn": {"adapter": "codex"}})
            self.assertEqual(response.status_code, 400)
        response = save(revision, agent_paths={"cn": str(binary)}, agents={"cn": {"adapter": "qoder-cn"}})
        self.assertEqual(response.json["agent_paths"], {"cn": str(binary)})
        self.assertNotIn(str(binary), (self.root / ".casebook/ai.yaml").read_text())
        cleared = save(response.json["revision"], agent_paths={"cn": None})
        self.assertEqual(cleared.json["agent_paths"], {})

    def test_retry_refreshes_both_failed_and_successful_checks(self):
        url = "/api/agents/wb/connection"

        def check(suffix=""):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                response = self.client.post(url + suffix, json={}, headers=self.headers)
                self.assertEqual(response.status_code, 200)
                if response.json["state"] != "checking":
                    return response.json["code"]
                suffix = ""
                time.sleep(.01)
            self.fail("Agent check did not finish")

        with patch.object(AGENTS["workbuddy"], "connect", side_effect=[
            ProbeResult("unavailable", "authentication_required"), ProbeResult("available", "connected"),
            ProbeResult("unavailable", "timeout"),
        ]) as probe:
            self.client.put("/api/ai/settings", headers=self.headers, json={
                "revision": self.settings["revision"], "changes": {"agents": {"wb": {"adapter": "workbuddy"}}}})
            self.assertEqual(check(), "authentication_required")
            self.assertEqual(check(), "authentication_required")
            self.assertEqual(check("?retry=1"), "connected")
            self.assertEqual(check(), "connected")
            self.assertEqual(check("?retry=1"), "timeout")
            self.assertEqual(probe.call_count, 3)

    def test_browser_origin_cannot_call_the_diagnostic_token_bridge(self):
        response = self.client.post("/api/ai/diagnostics/fixture/tool-calls", json={}, headers=self.headers)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json["code"], "unauthorized")

    def test_filesystem_failures_return_a_stable_error_without_local_path_disclosure(self):
        with patch("casebook.ai.api.SettingsStore.public", side_effect=OSError("private/path/secret")):
            response = self.client.get("/api/ai/settings")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json["code"], "io_error")
        self.assertNotIn("secret", response.get_data(as_text=True))


class EventBrokerTests(unittest.TestCase):
    def test_each_subscriber_receives_events_and_disconnect_cleanup_is_repeatable(self):
        broker = EventBroker()
        first, second = broker.subscribe(), broker.subscribe()
        broker.publish({"type": "reload"})
        self.assertEqual(first.get_nowait(), {"type": "reload"})
        self.assertEqual(second.get_nowait(), {"type": "reload"})
        broker.unsubscribe(first)
        broker.unsubscribe(first)
        broker.publish({"type": "later"})
        self.assertTrue(first.empty())
        self.assertEqual(second.get_nowait(), {"type": "later"})


if __name__ == "__main__":
    unittest.main()
