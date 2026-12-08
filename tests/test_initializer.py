"""Verify that the bundled TodoMVC scaffold is usable without machine-local demo data."""

from importlib import resources
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from casebook.ai.browser_bridge import browser_target
from casebook.ai.case_execution import read_context
from casebook.ai.config import SettingsStore
from casebook.initializer import init_project
from casebook.scanner import CasebookStore


class TodoTemplateTests(unittest.TestCase):
    def setUp(self):
        """Create a fresh scaffold so links and settings resolve in a real project tree."""
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "new-project"
        init_project(self.root)

    def test_template_scans_ten_todo_cases_and_contains_no_login_example(self):
        """The default review scope must contain the complete TodoMVC example."""
        store = CasebookStore(self.root, ["releases/example"])
        store.refresh()
        self.assertEqual([item["path"] for item in store.list_files()], ["releases/example/todos.yaml"])
        cases = store.get_file("releases/example/todos.yaml")["cases"]
        self.assertEqual([case["id"] for case in cases], [f"TC_TODOMVC_{number:03}" for number in range(1, 11)])
        self.assertTrue(all(case["steps"] and case["expected_results"] for case in cases))
        self.assertFalse((self.root / "docs/requirements/login.md").exists())
        self.assertFalse((self.root / ".casebook/ai-local.yaml").exists())
        self.assertFalse((self.root / "test-runs").exists())
        self.assertFalse((self.root / "docs/templates").exists())
        self.assertFalse((self.root / ".agents/skills/casebook-test-process-record").exists())

    def test_generated_agent_guidance_matches_bundled_template(self):
        """Initialize guidance from package resources without requiring repository-root copies."""
        relative = Path(".agents/skills/casebook-test-cases/SKILL.md")
        template = resources.files("casebook").joinpath("project_template")
        self.assertEqual((self.root / relative).read_bytes(), template.joinpath(relative.as_posix()).read_bytes())
        instructions = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertEqual(instructions, template.joinpath("AGENTS.md").read_text(encoding="utf-8"))
        self.assertNotIn("casebook-test-process-record", instructions)

    def test_default_ai_context_resolves_all_docs_for_the_todo_case_path(self):
        """Fresh projects must resolve their browser target and every required document."""
        settings = SettingsStore(self.root)
        shared, local, _, configured = settings.read()
        self.assertTrue(configured)
        self.assertEqual(local, {})
        self.assertEqual(shared["agents"][shared["default_agent"]]["adapter"], "codex")
        directory = settings.requirements_directory(shared["requirements_dir"])
        documents, rule = read_context(self.root, shared, "releases/example/todos.yaml", directory)
        self.assertEqual({doc["path"] for doc in documents}, {
            "docs/requirements/todos/README.md",
            "docs/requirements/todos/functional-requirements.md",
            "docs/requirements/todos/execution-guide.md",
        })
        self.assertTrue(all(doc["role"] == "required" for doc in documents))
        self.assertEqual(browser_target(rule["browser_url"]), "https://demo.playwright.dev/todomvc/#/")
        self.assertNotIn("browser_empty_selector", rule)
        readme = (self.root / "docs/requirements/todos/README.md").read_text(encoding="utf-8")
        self.assertIn("../../../releases/example/todos.yaml", readme)

    def test_reinitializing_preserves_edits_and_force_restores_the_bundled_example(self):
        """Replacing the default example must retain the initializer's overwrite contract."""
        relative = Path("releases/example/todos.yaml")
        path = self.root / relative
        original = path.read_bytes()
        path.write_text("# User's draft\n", encoding="utf-8")
        result = init_project(self.root)
        self.assertIn(relative, result.skipped)
        self.assertEqual(path.read_text(encoding="utf-8"), "# User's draft\n")
        result = init_project(self.root, force=True)
        self.assertIn(relative, result.created)
        self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
