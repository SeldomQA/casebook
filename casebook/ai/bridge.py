"""CLI transport for the single server-authorized diagnostic operation."""

import json
import os
from pathlib import Path
import uuid
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from urllib.error import URLError


def call_registered_operation(tool_id=None, operation_id=None, input_file=None, call_id=None):
    """Call the local diagnostic gateway using its task token and bounded project-approved input."""
    url = os.environ.get("CASEBOOK_DIAGNOSTIC_URL", "")
    token = os.environ.get("CASEBOOK_DIAGNOSTIC_TOKEN", "")
    target = urlsplit(url)
    if not token or target.scheme != "http" or target.hostname not in ("127.0.0.1", "::1", "localhost"):
        raise ValueError("No local Casebook diagnostic is active.")
    payload = {}
    if tool_id or operation_id or input_file or call_id:
        if not tool_id or not operation_id:
            raise ValueError("Provide both the tool and operation IDs.")
        inputs = {}
        if input_file:
            task_dir = os.environ.get("CASEBOOK_DIAGNOSTIC_DIR")
            if not task_dir:
                raise ValueError("No diagnostic input directory is available.")
            root = Path(task_dir).resolve()
            source = Path(input_file)
            source = source if source.is_absolute() else Path.cwd() / source
            if source != source.resolve() or not source.is_relative_to(root) or not source.is_file():
                raise ValueError(
                    "Input must be a regular file inside the diagnostic directory.")
            with source.open("rb") as file:
                raw = file.read(16385)
            if len(raw) > 16384:
                raise ValueError("Diagnostic input exceeds 16 KiB.")
            inputs = json.loads(raw)
        payload = {"tool_id": tool_id, "operation_id": operation_id,
                   "inputs": inputs, "call_id": call_id or uuid.uuid4().hex}
    request = Request(url, data=json.dumps(payload).encode(), method="POST", headers={
        "Authorization": "Bearer " + token, "Content-Type": "application/json",
    })
    from .http_tools import NoRedirect

    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=60) as response:
            return json.loads(response.read(64 * 1024))
    except (OSError, URLError, ValueError):
        raise ValueError(
            "The Casebook tool bridge could not complete the call.") from None
