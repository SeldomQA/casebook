"""Configuration and capability contracts for local AI integrations."""

from dataclasses import dataclass
from pathlib import Path
import re
from urllib.parse import urlsplit


class AIError(ValueError):
    """Carry a stable API error code and HTTP status without exposing internal exceptions."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class ProbeResult:
    """Describe installation or connectivity checks independently of test execution results."""
    state: str
    code: str
    version: str | None = None


def mapping(value, label, allowed=None):
    """Require string-keyed mappings and optionally reject unknown configuration fields."""
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise AIError("invalid_config", f"{label} must be a mapping.")
    if allowed is not None and set(value) - set(allowed):
        raise AIError("invalid_config",
                      f"{label} contains unsupported fields.")
    return value


def identifier(value, label):
    """Validate identifiers used for registered Agents, tools, and references."""
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", value):
        raise AIError("invalid_config",
                      f"{label} must be a lowercase identifier.")
    return value


def string(value, label):
    """Require bounded, nonblank text without control characters."""
    if not isinstance(value, str) or not value.strip() or len(value) > 2048 or any(ord(c) < 32 for c in value):
        raise AIError("invalid_config", f"{label} must be nonempty text.")
    return value


def project_relative(value, label):
    """Reject absolute paths, traversal, and platform-dependent backslash paths."""
    value = string(value, label)
    path = Path(value)
    if path.is_absolute() or not path.parts or ".." in path.parts or "\\" in value:
        raise AIError("invalid_context",
                      f"{label} must be a path inside the project.")
    return path


def validate_shared(data):
    """Validate shared settings and references; machine-specific paths belong in local settings."""
    mapping(data, "Configuration", ("version", "default_agent", "agents", "tools",
                                    "contexts", "environments", "execution", "requirements_dir"))
    if data.get("requirements_dir") is not None:
        project_relative(data["requirements_dir"], "Requirements directory")
    if type(data.get("version", 1)) is not int or data.get("version", 1) != 1:
        raise AIError("invalid_config", "Unsupported configuration version.")
    agents = mapping(data.get("agents", {}), "agents")
    tools = mapping(data.get("tools", {}), "tools")
    environments = mapping(data.get("environments", {}), "environments")
    for key, entry in agents.items():
        identifier(key, "Agent ID")
        validate_entry(entry, ("label", "enabled", "adapter"), f"Agent {key}")
        if entry.get("adapter") not in ("codex", "qoder", "qoder-cn", "workbuddy"):
            raise AIError("unsupported_adapter",
                          "The configured Agent adapter is unsupported.")
    default = data.get("default_agent")
    if default is not None:
        identifier(default, "Default Agent")
        if default not in agents or not agents[default].get("enabled", True):
            raise AIError("invalid_reference",
                          "The default Agent must exist and be enabled.")
    for key, entry in tools.items():
        identifier(key, "Tool ID")
        kind = mapping(entry, f"Tool {key}").get("kind")
        common = ("label", "enabled", "kind")
        if kind == "http":
            validate_entry(entry, (*common, "environment_ref",
                           "health_path", "operations"), f"Tool {key}")
            environment = identifier(
                entry.get("environment_ref"), "Environment reference")
            if environment not in environments:
                raise AIError("invalid_reference",
                              "The tool environment does not exist.")
            endpoint(environments[environment], entry.get("health_path"))
            from .operations import parse_operation
            for name, operation in mapping(entry.get("operations", {}), "HTTP operations").items():
                parse_operation(name, operation, environments[environment])
        elif kind == "runner":
            validate_entry(entry, (*common, "entrypoint_ref"), f"Tool {key}")
            identifier(entry.get("entrypoint_ref"), "Runner entrypoint")
        else:
            raise AIError("unsupported_tool",
                          "The configured tool kind is unsupported.")


def validate_entry(entry, fields, label):
    """Check supported fields and common label/enabled types for a configured entry."""
    mapping(entry, label, fields)
    if "label" in entry:
        string(entry["label"], label)
    if "enabled" in entry and type(entry["enabled"]) is not bool:
        raise AIError("invalid_config", f"{label} enabled must be a boolean.")


def endpoint(environment, path):
    """Combine a credential-free HTTP origin with a fixed, traversal-free endpoint."""
    value = string(mapping(environment, "Environment").get(
        "base_url"), "Base URL")
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise AIError("invalid_config", "Invalid base URL.") from None
    if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
            or url.password is not None or url.path not in ("", "/") or url.query or url.fragment
            or "\\" in value or any(c.isspace() for c in value) or port == 0):
        raise AIError("invalid_config",
                      "Base URL must be an HTTP origin without credentials.")
    if path is None:
        return None
    if (not isinstance(path, str) or not re.fullmatch(r"/[a-zA-Z0-9_./~-]{0,255}", path)
            or "//" in path or any(part in (".", "..") for part in path.split("/"))):
        raise AIError("invalid_config",
                      "Health path must be a fixed relative endpoint.")
    return value.rstrip("/") + path
