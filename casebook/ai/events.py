"""Normalized CLI events without retaining model or tool text in logs."""

import json


class CodexEvents:
    """Retain event kinds instead of copying model text or command arguments into logs."""

    kinds = {
        "thread.started": "session_started",
        "turn.started": "turn_started",
        "turn.completed": "turn_completed",
        "turn.failed": "turn_failed",
        "error": "agent_event_error",
    }
    items = {"command_execution": "command", "mcp_tool_call": "tool", "agent_message": "message"}

    def __init__(self, emit):
        """Initialize streaming event state without retaining raw Agent messages."""
        self.emit = emit
        self.buffer = bytearray()
        self.failure = None
        self.count = 0
        self.usage = {}

    def feed(self, chunk):
        """Buffer partial stdout chunks until complete JSON event lines are available."""
        self.buffer.extend(chunk)
        while (newline := self.buffer.find(b"\n")) >= 0:
            line = bytes(self.buffer[:newline])
            del self.buffer[:newline + 1]
            self.line(line)

    def line(self, line):
        """Normalize one event and retain only supported nonnegative token counters."""
        if not line.strip():
            return
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError, RecursionError):
            self.record("unparsed_agent_event")
            return
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            self.record("unknown_agent_event")
            return
        kind = event["type"]
        if kind == "turn.completed" and isinstance(event.get("usage"), dict):
            self.usage = {key: value for key, value in event["usage"].items()
                          if key in ("input_tokens", "cached_input_tokens", "output_tokens")
                          and type(value) is int and value >= 0}
        if kind in ("error", "turn.failed"):
            self.failure = classify_failure(json.dumps(event, ensure_ascii=False)) or self.failure
        if kind in ("item.started", "item.completed"):
            item = event.get("item")
            name = item.get("type") if isinstance(item, dict) else None
            if isinstance(name, str) and name in self.items:
                self.record(self.items[name] + ("_started" if kind == "item.started" else "_completed"))
        else:
            self.record(self.kinds.get(kind, "unknown_agent_event"))

    def record(self, code):
        """Cap emitted event counts so noisy Agent output cannot flood diagnostic logs."""
        if self.count < 100:
            self.emit(code)
        self.count += 1


def classify_failure(output):
    """Map known CLI failure text to stable authentication or permission codes."""
    normalized = output.lower()
    if any(message in normalized for message in (
        "quota exceeded", "quota_exceeded", "insufficient_quota", "insufficient credits",
        "usage limit reached", "usage_limit_reached", "hit your usage limit", "exceeded your current quota",
        "额度不足", "积分不足", "额度已用尽",
    )):
        return "quota_exceeded"
    if any(message in normalized for message in ("未登录", "请先登录", "not logged in", "unauthorized", "401", "codex login", "qoder login", "qoderautherror", "sign in", "please run /login")):
        return "authentication_required"
    if any(message in normalized for message in (
        "permission denied", "operation not permitted", "approval required", "requires approval", "network is unreachable",
    )):
        return "permission_denied"
    return None
