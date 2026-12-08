"""HTTP operations with bounded, redacted evidence for local testing."""

import hashlib
import ipaddress
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .contracts import AIError

MAX_BODY = 64 * 1024


class NoRedirect(HTTPRedirectHandler):
    """Keep registered requests on their original endpoint by refusing redirects."""

    def redirect_request(self, *args, **kwargs):
        """Return no replacement request so urllib reports the redirect as an HTTP response."""
        return None


def loopback(host):
    """Recognize localhost and loopback IP literals without resolving arbitrary hostnames."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def read_bounded(response):
    """Read at most 64 KiB of response data under an overall body-read deadline."""
    deadline = time.monotonic() + 3
    raw = bytearray()
    while len(raw) <= MAX_BODY and time.monotonic() < deadline:
        chunk = response.read1(min(8192, MAX_BODY + 1 - len(raw)))
        if not chunk:
            return bytes(raw)
        raw.extend(chunk)
    if len(raw) > MAX_BODY:
        raise AIError("response_limit", "Tool response exceeds 64 KiB.")
    raise AIError("timeout", "Tool response timed out.")


def http_operation(address, inspect_only=False, include_body=False, *, method="GET", body=None,
                   expected_status=None, path_template=None, response_fields=None, credential_var=None):
    """Call a loopback endpoint and return bounded observations with credential redaction."""
    target = urlsplit(address)
    allowed = loopback(target.hostname) and target.scheme in ("http", "https")
    if inspect_only:
        return allowed
    if not allowed:
        return {"ok": False, "state": "unknown", "code": "loopback_required"}
    if target.hostname == "localhost":
        netloc = "127.0.0.1" + (f":{target.port}" if target.port else "")
        target = target._replace(netloc=netloc)
        address = target.geturl()
    headers = {"Accept-Encoding": "identity"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    secret = None
    if credential_var:
        secret = os.environ.get(credential_var, "")
        if not secret or "\r" in secret or "\n" in secret:
            raise AIError("credential_unavailable",
                          "The configured credential is unavailable.")
        headers["Authorization"] = "Bearer " + secret
    request = Request(address, data=None if body is None else json.dumps(body).encode(),
                      method=method, headers=headers)

    def observe(response, status):
        """Separate HTTP assertion failures from transport failures and filter retained evidence."""
        ok = status == expected_status if expected_status is not None else 200 <= status < 300
        result = {"ok": ok, "state": "available" if ok else "unavailable",
                  "code": f"http_{status}", "http_status": status, "method": method,
                  "url": target._replace(path=path_template or target.path, query="", fragment="").geturl(),
                  "observed_at": time.time()}
        if include_body:
            result["observed"] = True
            try:
                raw = read_bounded(response)
            except AIError as error:
                return {**result, "ok": False, "code": error.code, "observed": False}
            result["response_sha256"] = hashlib.sha256(raw).hexdigest()
            if response.headers.get_content_type() == "application/json":
                try:
                    value = json.loads(raw)
                    if response_fields is None:
                        result["json"] = value
                    elif isinstance(value, dict):
                        result["json"] = {
                            key: value[key] for key in response_fields
                            if key in value and type(value[key]) in (str, int, float, bool, type(None))
                            and (not secret or secret not in str(value[key]))
                        }
                except (ValueError, UnicodeError, RecursionError):
                    pass
            correlation = response.headers.get("X-Request-ID")
            if correlation and len(correlation) <= 128 and not credential_var:
                result["correlation_id"] = correlation
        return result

    try:
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=3) as response:
                return observe(response, response.status)
        except HTTPError as exc:
            with exc:
                return observe(exc, exc.code)
    except (OSError, URLError, ValueError):
        return {"ok": False, "state": "unavailable",
                "code": "result_unknown" if method not in ("GET", "HEAD") else "target_unreachable"}
