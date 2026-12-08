"""Verify response bounds, redaction, and uncertain writes without external network access."""

from email.message import Message
import hashlib
import io
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler

from casebook.ai.contracts import AIError
from casebook.ai.http_tools import MAX_BODY, NoRedirect, http_operation, loopback, read_bounded


class Response(io.BytesIO):
    """Supply the response interface used by urllib's context manager and body reader."""

    def __init__(self, raw=b"{}", status=200):
        super().__init__(raw)
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = "application/json"


class HttpToolTests(unittest.TestCase):
    def test_remote_targets_are_rejected_before_network_dispatch(self):
        with patch("casebook.ai.http_tools.build_opener") as opener:
            for address in ("https://example.com/", "http://localhost.example.com/", "file:///tmp/data"):
                with self.subTest(address=address):
                    self.assertFalse(http_operation(address, inspect_only=True))
                    self.assertEqual(http_operation(address)["code"], "loopback_required")
            opener.assert_not_called()
        for host in ("localhost", "127.0.0.1", "::1"):
            self.assertTrue(loopback(host))
        self.assertFalse(loopback(None))

    def test_body_limit_accepts_exact_boundary_and_rejects_one_extra_byte(self):
        self.assertEqual(len(read_bounded(Response(b"x" * MAX_BODY))), MAX_BODY)
        with self.assertRaises(AIError) as error:
            read_bounded(Response(b"x" * (MAX_BODY + 1)))
        self.assertEqual(error.exception.code, "response_limit")

    def test_body_deadline_is_independent_of_response_size(self):
        with patch("casebook.ai.http_tools.time.monotonic", side_effect=[0, 4]), self.assertRaises(AIError) as error:
            read_bounded(Response(b"small"))
        self.assertEqual(error.exception.code, "timeout")

    def test_credentials_and_unapproved_fields_never_enter_retained_evidence(self):
        raw = json.dumps({"id": "one", "title": "safe", "secret": "private-token",
                          "echo": "Bearer private-token", "nested": {"id": "private"}}).encode()
        response = Response(raw)
        response.headers["X-Request-ID"] = "private-token"
        opener = Mock()
        opener.open.return_value = response
        with patch.dict("os.environ", {"CASEBOOK_TEST_TOKEN": "private-token"}), \
             patch("casebook.ai.http_tools.build_opener", return_value=opener) as build:
            evidence = http_operation("http://localhost:8091/todos/one?token=hidden", include_body=True,
                                      response_fields=("id", "title", "echo", "nested"),
                                      path_template="/todos/{id}", credential_var="CASEBOOK_TEST_TOKEN")
        self.assertEqual(evidence["json"], {"id": "one", "title": "safe"})
        self.assertEqual(evidence["response_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertNotIn("private-token", json.dumps(evidence))
        self.assertNotIn("hidden", evidence["url"])
        self.assertNotIn("correlation_id", evidence)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer private-token")
        self.assertEqual(request.host, "127.0.0.1:8091")
        self.assertTrue(any(isinstance(item, ProxyHandler) and not item.proxies for item in build.call_args.args))
        self.assertTrue(any(isinstance(item, HTTPRedirectHandler) for item in build.call_args.args))

    def test_expected_http_error_is_an_observation_not_a_transport_failure(self):
        response = Response(b'{"error":"missing"}', 404)
        error = HTTPError("http://127.0.0.1/todos/none", 404, "Not found", response.headers, response)
        with patch("casebook.ai.http_tools.build_opener") as build:
            build.return_value.open.side_effect = error
            result = http_operation(error.url, include_body=True, expected_status=404, response_fields=("error",))
        self.assertTrue(result["ok"])
        self.assertTrue(result["observed"])
        self.assertEqual(result["http_status"], 404)

    def test_transport_failure_does_not_claim_a_write_was_rolled_back(self):
        for method, code in (("GET", "target_unreachable"), ("POST", "result_unknown")):
            with self.subTest(method=method), patch("casebook.ai.http_tools.build_opener") as build:
                build.return_value.open.side_effect = URLError("connection lost")
                self.assertEqual(http_operation("http://127.0.0.1/todos", method=method)["code"], code)

    def test_missing_or_header_injected_credential_never_dispatches(self):
        for value in ("", "token\r\nInjected: true"):
            with self.subTest(value=value), patch.dict("os.environ", {"CASEBOOK_TEST_TOKEN": value}), \
                 patch("casebook.ai.http_tools.build_opener") as build, self.assertRaises(AIError):
                http_operation("http://127.0.0.1/todos", credential_var="CASEBOOK_TEST_TOKEN")
            build.assert_not_called()

    def test_oversized_or_malformed_body_cannot_become_successful_structured_evidence(self):
        for raw, expected in ((b"x" * (MAX_BODY + 1), "response_limit"), (b"not JSON", "http_200")):
            with self.subTest(expected=expected), patch("casebook.ai.http_tools.build_opener") as build:
                build.return_value.open.return_value = Response(raw)
                evidence = http_operation("http://127.0.0.1/health", include_body=True)
            self.assertEqual(evidence["code"], expected)
            self.assertNotIn("json", evidence)
            if expected == "response_limit":
                self.assertFalse(evidence["observed"])
                self.assertFalse(evidence["ok"])

    def test_redirect_policy_never_creates_a_followup_request(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "Found", {}, "http://example.com"))


if __name__ == "__main__":
    unittest.main()
