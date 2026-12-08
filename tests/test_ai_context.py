"""Exercise requirement resolution and assertion evidence independently of Agent execution."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from casebook.ai.case_execution import MAX_CONTEXT, read_context, validate_candidate
from casebook.ai.contracts import AIError


class ContextTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.requirements = Path("docs/requirements/todos")
        (self.root / self.requirements).mkdir(parents=True)

    def test_requirement_paths_are_resolved_once_and_duplicates_are_read_once(self):
        (self.root / self.requirements / "README.md").write_text("Requirement background", encoding="utf-8")
        (self.root / self.requirements / "behavior.md").write_text("Expected behavior", encoding="utf-8")
        shared = {"contexts": [{"case_paths": ["releases/*.yaml"],
                                "requirements": ["README.md", "behavior.md", "README.md"]}]}
        references, _ = read_context(self.root, shared, "releases/todos.yaml", self.requirements)
        self.assertEqual([item["path"] for item in references], [
            "docs/requirements/todos/README.md", "docs/requirements/todos/behavior.md",
        ])
        self.assertTrue(all(item["role"] == "required" for item in references))
        self.assertTrue(all(len(item["sha256"]) == 64 for item in references))

    def test_missing_optional_reference_is_skipped_but_required_file_is_an_error(self):
        references, _ = read_context(self.root, {}, "releases/todos.yaml", self.requirements)
        self.assertEqual(references, [])
        shared = {"contexts": [{"case_paths": ["releases/*"], "requirements": ["missing.md"]}]}
        with self.assertRaises(AIError) as error:
            read_context(self.root, shared, "releases/todos.yaml", self.requirements)
        self.assertEqual(error.exception.code, "context_missing")

    def test_ambiguous_rules_and_symlinked_documents_are_rejected(self):
        rule = {"case_paths": ["releases/*"], "required": ["docs/guide.md"]}
        with self.assertRaises(AIError) as error:
            read_context(self.root, {"contexts": [rule, rule]}, "releases/todos.yaml")
        self.assertEqual(error.exception.code, "ambiguous_context")
        (self.root / "real.md").write_text("private")
        (self.root / "docs/guide.md").symlink_to(self.root / "real.md")
        with self.assertRaises(AIError) as error:
            read_context(self.root, {"contexts": [rule]}, "releases/todos.yaml")
        self.assertEqual(error.exception.code, "invalid_context")

    def test_context_has_a_shared_byte_budget_and_requires_utf8(self):
        rule = {"case_paths": ["releases/*"], "required": ["docs/one.md", "docs/two.md"]}
        (self.root / "docs/one.md").write_bytes(b"a" * MAX_CONTEXT)
        (self.root / "docs/two.md").write_bytes(b"b")
        with self.assertRaises(AIError) as error:
            read_context(self.root, {"contexts": [rule]}, "releases/todos.yaml")
        self.assertEqual(error.exception.code, "context_size")
        (self.root / "docs/one.md").write_bytes(b"\xff")
        with self.assertRaises(AIError) as error:
            read_context(self.root, {"contexts": [rule]}, "releases/todos.yaml")
        self.assertEqual(error.exception.code, "invalid_context")

    def test_candidate_success_requires_evidence_and_every_expected_assertion(self):
        candidate = {"status": "passed", "actual_result": "Observed both requirements", "checks": [
            {"index": 1, "outcome": "matched", "observation": "First requirement observed"},
            {"index": 2, "outcome": "matched", "observation": "Second requirement observed"},
        ]}
        self.assertEqual(validate_candidate(candidate, 2, {"observed": True}), candidate)
        for mutation in (lambda value: value["checks"].pop(),
                         lambda value: value["checks"][0].update(index=True),
                         lambda value: value["checks"][1].update(outcome="unverified")):
            changed = json.loads(json.dumps(candidate))
            mutation(changed)
            with self.subTest(candidate=changed), self.assertRaises(AIError):
                validate_candidate(changed, 2, {"observed": True})
        with self.assertRaises(AIError):
            validate_candidate(candidate, 2, None)

    def test_failure_needs_a_real_mismatch_and_unobserved_results_must_be_blocked(self):
        candidate = {"status": "failed", "actual_result": "No assertion was observed", "checks": [
            {"index": 1, "outcome": "unverified", "observation": "Missing observation"},
        ]}
        with self.assertRaises(AIError):
            validate_candidate(candidate, 1, {"observed": True})
        candidate["status"] = "blocked"
        self.assertEqual(validate_candidate(candidate, 1, None), candidate)
        candidate.update(status="failed")
        candidate["checks"][0]["outcome"] = "mismatched"
        self.assertEqual(validate_candidate(candidate, 1, {"observed": True}), candidate)


if __name__ == "__main__":
    unittest.main()
