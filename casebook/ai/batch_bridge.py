"""MCP transport for a single Agent session working across selected cases."""

import json
import time
import uuid

from .case_execution import SCHEMA
from .fileio import replace_file, wait_for_text
from .stdio_bridge import dispatch, main


def batch_dispatch(method, params, directory):
    """Correlate each Agent action with one atomic file request and its matching reply."""
    if method == "tools/list":
        return {"tools": [{"name": "batch_action", "description": (
            "Work on the approved batch. Browser/tool return real observations and evidence IDs. "
            "Use case_key to choose an approved target or executor. Browser needs browser_action, "
            "optionally selector and value. Submit each case candidate with supporting evidence_ids "
            "as soon as its checks are complete, in any order. Evidence can support compatible cases. "
            "Progress records your execution grouping and progress note."),
            "inputSchema": {"type": "object", "properties": {
                "action": {"type": "string", "enum": ["browser", "tool", "submit", "progress"]},
                "case_key": {"type": "string"},
                "browser_action": {"type": "string", "enum": [
                    "open", "observe", "click", "double_click", "hover", "fill", "press", "reload"]},
                "selector": {"type": "string"}, "value": {"type": "string"},
                "candidate": SCHEMA,
                "evidence_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 24},
                "note": {"type": "string"},
            }, "required": ["action"], "additionalProperties": False}}]}
    if method == "tools/call":
        if params.get("name") != "batch_action" or not isinstance(params.get("arguments"), dict):
            raise ValueError("Invalid batch action.")
        request_id = uuid.uuid4().hex
        path = directory / "batch-request.json"
        temp = directory / "batch-request.tmp"
        raw = json.dumps({"id": request_id, "arguments": params["arguments"]})
        if len(raw.encode()) > 64 * 1024:
            raise ValueError("Batch action exceeds the input limit.")
        temp.write_text(raw, encoding="utf-8")
        replace_file(temp, path)
        deadline = time.monotonic() + 75
        reply = directory / "batch-reply.json"
        while time.monotonic() < deadline:
            if reply.is_file() and not reply.is_symlink() and reply.stat().st_size <= 256 * 1024:
                try:
                    response = json.loads(wait_for_text(reply))
                except (FileNotFoundError, PermissionError):
                    continue
                if response.get("id") == request_id:
                    return {"isError": bool(response.get("error")), "content": [{
                        "type": "text", "text": json.dumps(response.get("error") or response["result"], ensure_ascii=False),
                    }]}
            time.sleep(.05)
        return {"isError": True, "content": [{"type": "text", "text": "The batch action timed out."}]}
    return dispatch(method, params, directory)


if __name__ == "__main__":
    main(batch_dispatch)
