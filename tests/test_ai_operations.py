"""Exercise HTTP operation contracts before any request can reach an executor."""

from pathlib import Path
from threading import Event
import unittest
from unittest.mock import Mock

from casebook.ai.contracts import AIError, endpoint, project_relative, validate_shared
from casebook.ai.operations import parse_operation, registered_http, render_http, validate_inputs


class OperationTests(unittest.TestCase):
    environment = {"base_url": "http://127.0.0.1:8091"}

    def test_origin_and_path_validation_rejects_redirectable_or_credentialed_targets(self):
        for origin in ("http://user:secret@localhost", "http://localhost/base", "http://localhost:0",
                       "http://localhost?token=x", "http://localhost/#fragment", "http://localhost:bad"):
            with self.subTest(origin=origin), self.assertRaises(AIError):
                endpoint({"base_url": origin}, "/health")
        for path in ("//example.com", "/a/../secret", "/./health", "/health?token=x", "/%2e%2e"):
            with self.subTest(path=path), self.assertRaises(AIError):
                endpoint(self.environment, path)
        self.assertEqual(endpoint(self.environment, "/health"), "http://127.0.0.1:8091/health")

    def test_context_paths_cannot_escape_project(self):
        for value in ("/tmp/secret", "../secret", "docs/../../secret", "docs\\secret", "", "."):
            with self.subTest(value=value), self.assertRaises(AIError):
                project_relative(value, "Context")
        self.assertEqual(project_relative("docs/requirements", "Context"), Path("docs/requirements"))

    def test_shared_settings_reject_disabled_default_and_boolean_version(self):
        for settings in ({"version": True}, {"unexpected": 1}, {
            "agents": {"codex": {"adapter": "codex", "enabled": False}}, "default_agent": "codex",
        }):
            with self.subTest(settings=settings), self.assertRaises(AIError):
                validate_shared(settings)

    def test_operation_requires_explicit_write_effect_and_complete_placeholders(self):
        for spec in ({"method": "POST", "path": "/todos"},
                     {"path": "/todos/{id}"},
                     {"path": "/todos", "parameters": {"id": "string"}},
                     {"path": "/todos", "expected_status": 302},
                     {"path": "/todos", "response_fields": ["nested.secret"]}):
            with self.subTest(spec=spec), self.assertRaises(AIError):
                parse_operation("lookup", spec, self.environment)

    def test_inputs_have_exact_keys_types_and_bounded_values(self):
        parameters = {"count": "integer", "enabled": "boolean", "title": "string"}
        valid = {"count": 1, "enabled": True, "title": "todo"}
        validate_inputs(parameters, valid)
        invalid = [{**valid, "count": True}, {**valid, "enabled": 1},
                   {**valid, "count": 2**53}, {**valid, "title": "x" * 1025},
                   {**valid, "extra": 1}, {"count": 1}]
        for inputs in invalid:
            with self.subTest(inputs=inputs), self.assertRaises(AIError):
                validate_inputs(parameters, inputs)

    def test_render_separates_path_identifiers_from_write_body(self):
        operation = parse_operation("edit", {
            "method": "PATCH", "effect": "write", "path": "/todos/{id}",
            "parameters": {"id": "string", "title": "string"}, "response_fields": ["title"],
        }, self.environment)
        self.assertEqual(render_http(operation, self.environment, {"id": "todo-1", "title": "new title"}),
                         ("http://127.0.0.1:8091/todos/todo-1", {"title": "new title"}))
        for value in ("../secret", "a/b", "a?token=x", "%2f"):
            with self.subTest(value=value), self.assertRaises(AIError):
                render_http(operation, self.environment, {"id": value, "title": "safe"})

    def test_registered_executor_checks_cancellation_and_keeps_credential_as_reference(self):
        observe = Mock(return_value=True)
        tool = {"environment_ref": "local", "operations": {"lookup": {
            "path": "/todos/{id}", "parameters": {"id": "string"},
            "credential_ref": "token", "response_fields": ["title"],
        }}}
        executor = registered_http("lookup", tool, {"environments": {"local": self.environment}},
                                   {"credentials": {"token": "TEST_TOKEN"}}, {"id": "one"}, observe)
        observe.reset_mock()
        stop = Event()
        stop.set()
        with self.assertRaises(AIError) as error:
            executor.execute({"id": "one"}, Path("."), stop)
        self.assertEqual(error.exception.code, "cancelled")
        observe.assert_not_called()
        stop.clear()
        executor.execute({"id": "one"}, Path("."), stop)
        self.assertEqual(observe.call_args.kwargs["credential_var"], "TEST_TOKEN")
        self.assertEqual(observe.call_args.kwargs["response_fields"], ("title",))


if __name__ == "__main__":
    unittest.main()
