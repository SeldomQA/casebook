"""Expose one approved Casebook operation over a per-diagnostic MCP stdio channel."""

import json
import sys
import time
from pathlib import Path


def dispatch(method, params, directory):
    """Expose the single approved operation and return only its independently recorded receipt ID."""
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", "2024-11-05"),
            "serverInfo": {"name": "casebook-diagnostic", "version": "1"},
            "capabilities": {"tools": {}},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [{
            "name": "run_registered_operation",
            "description": "Run the single operation approved for this Casebook diagnostic.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        }]}
    if method == "tools/call":
        if params.get("name") != "run_registered_operation" or params.get("arguments", {}) != {}:
            raise ValueError(
                "Only the registered operation can be called without arguments.")
        try:
            (directory / "mcp-request").touch(exist_ok=True)
            reply = directory / "mcp-reply.json"
            deadline = time.monotonic() + 65
            while not reply.is_file():
                if time.monotonic() >= deadline:
                    raise ValueError("Tool response timed out.")
                time.sleep(.1)
            if reply.is_symlink() or reply.stat().st_size > 1024:
                raise ValueError("Invalid tool response.")
            receipt = json.loads(reply.read_text(encoding="utf-8"))
            content = json.dumps({"receipt_id": receipt["receipt_id"]})
            return {"content": [{"type": "text", "text": content}]}
        except (KeyError, OSError, ValueError):
            return {"isError": True, "content": [{"type": "text", "text": "The tool gateway did not return a receipt."}]}
    raise LookupError("Unsupported MCP method.")


def main(handler=dispatch):
    """Serve newline-delimited JSON-RPC, ignoring notifications and malformed input lines."""
    directory = Path(sys.argv[1]).resolve(strict=True)
    for line in sys.stdin.buffer:
        if len(line) > 65536:
            continue
        try:
            message = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(message, dict) or "id" not in message:
            continue
        try:
            result = handler(message.get("method"),
                             message.get("params") or {}, directory)
            reply = {"result": result}
        except LookupError:
            reply = {"error": {"code": -32601, "message": "Method not found."}}
        except (TypeError, ValueError, AttributeError):
            reply = {"error": {"code": -32602, "message": "Invalid parameters."}}
        sys.stdout.write(json.dumps(
            {"jsonrpc": "2.0", "id": message["id"], **reply}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
