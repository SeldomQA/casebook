"""Browser configuration, actual connectivity checks and execution path consistency."""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from casebook.ai.browser_bridge import BrowserSession, ego_path, probe_browser
from casebook.ai.config import SettingsStore
from casebook.ai.contracts import AIError, ProbeResult
from casebook.app import create_app


class BrowserTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.store = SettingsStore(self.root)

    def test_browser_override_is_local_and_clear_restores_auto_detection(self):
        shared = self.store.update(self.store.public()['revision'], {'agents': {'codex': {'adapter': 'codex'}}})
        original = self.store.path('ai.yaml').read_bytes()
        executable = str(self.root / 'ego-browser')
        configured = self.store.update(shared['revision'], {'browser': {'executable': executable}})
        self.assertEqual(configured['browser']['executable'], executable)
        self.assertEqual(self.store.path('ai.yaml').read_bytes(), original)
        self.assertIn(executable, self.store.path('ai-local.yaml').read_text())
        with patch('casebook.ai.browser_bridge.which', return_value=executable) as which:
            self.assertEqual(ego_path(self.store.read()[1]), executable)
            which.assert_called_once_with(executable)
        cleared = self.store.update(configured['revision'], {'browser': {'executable': None}})
        self.assertEqual(cleared['browser'], {})
        self.assertEqual(self.store.path('ai.yaml').read_bytes(), original)

    def test_invalid_path_and_stale_revision_do_not_write_local_settings(self):
        revision = self.store.public()['revision']
        executable = str(self.root / 'ego-browser')
        with self.assertRaises(AIError):
            self.store.update(revision, {'browser': {'executable': 'relative/ego-browser'}})
        self.assertFalse(self.store.path('ai-local.yaml').exists())
        self.store.update(revision, {'browser': {'executable': executable}})
        with self.assertRaises(AIError) as error:
            self.store.update(revision, {'browser': {'executable': None}})
        self.assertEqual(error.exception.code, 'config_conflict')

    def test_green_status_requires_browser_response_not_just_installed_cli(self):
        with patch('casebook.ai.browser_bridge.ego_path', return_value='/custom/ego-browser'), \
             patch('casebook.ai.browser_bridge.run_command', side_effect=[(0, 'ego-browser 1.0'), (0, 'no browser response')]):
            self.assertEqual(probe_browser(self.root, {}).state, 'unavailable')
        with patch('casebook.ai.browser_bridge.ego_path', return_value='/custom/ego-browser'), \
             patch('casebook.ai.browser_bridge.run_command', side_effect=[(0, 'ego-browser 1.0'), (0, 'CASEBOOK_BROWSER_CONNECTED\n')]) as run:
            result = probe_browser(self.root, {})
            self.assertEqual((result.state, result.code), ('available', 'connected'))
            script = run.call_args_list[1].args[0][-1]
            self.assertIn('taskSpace(', script)
            self.assertIn('page.goto("about:blank")', script)
            self.assertIn('task.finish(', script)
            self.assertNotIn('listTaskSpaces', script)
        with patch('casebook.ai.browser_bridge.ego_path', return_value=None):
            self.assertEqual(probe_browser(self.root, {}).code, 'executable_missing')

    def test_browser_session_uses_same_override_for_open_and_actions(self):
        browser = BrowserSession(executable='/custom/ego-browser')
        with patch('casebook.ai.browser_bridge.run_ego', return_value={'snapshot': 'fixture'}) as run:
            browser.step(self.root, {'action': 'open'})
            browser.step(self.root, {'action': 'fill', 'selector': '.new-todo', 'value': 'fixture'})
        for call in run.call_args_list:
            self.assertEqual(call.kwargs['executable'], '/custom/ego-browser')

    def test_settings_and_connection_api_use_configured_path(self):
        app = create_app(self.root, [], watch=False)
        client = app.test_client()
        config = client.get('/api/ai/settings').json
        headers = {'Origin': 'http://localhost', 'X-Casebook-AI-Token': config['token']}
        executable = str(self.root / 'ego-browser')
        with patch('casebook.ai.api.probe_browser', return_value=ProbeResult('available', 'connected', 'fixture ego')), \
             patch('casebook.ai.api.ego_path', return_value=executable):
            response = client.put('/api/ai/settings', json={
                'revision': config['revision'], 'changes': {'browser': {'executable': executable}},
            }, headers=headers)
            self.assertEqual(response.status_code, 200, response.json)
            for _ in range(50):
                connection = client.post('/api/ai/browser/connection', json={}, headers=headers)
                if connection.json['state'] != 'checking':
                    break
                time.sleep(.01)
            self.assertEqual(connection.json['state'], 'available')
            self.assertEqual(connection.json['executable'], executable)
            self.assertEqual(connection.json['version'], 'fixture ego')
        self.assertEqual(client.post('/api/ai/browser/connection', json={}).status_code, 403)
