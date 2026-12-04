"""CLI transport for the single server-authorized diagnostic operation."""

import json
import os
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from urllib.error import URLError


def call_registered_operation():
    url = os.environ.get("CASEBOOK_DIAGNOSTIC_URL", "")
    token = os.environ.get("CASEBOOK_DIAGNOSTIC_TOKEN", "")
    target = urlsplit(url)
    if not token or target.scheme != "http" or target.hostname not in ("127.0.0.1", "::1", "localhost"):
        raise ValueError("No local Casebook diagnostic is active.")
    request = Request(url, data=b"{}", method="POST", headers={
        "Authorization": "Bearer " + token, "Content-Type": "application/json",
    })
    from .api import NoRedirect

    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=60) as response:
            return json.loads(response.read(64 * 1024))
    except (OSError, URLError, ValueError):
        raise ValueError("The Casebook tool bridge could not complete the call.") from None
