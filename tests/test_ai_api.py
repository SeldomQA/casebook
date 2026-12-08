"""Check local AI API authorization and configuration revisions without external processes."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from casebook.app import EventBroker, create_app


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
