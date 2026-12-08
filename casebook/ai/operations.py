"""Contracts and dispatch for registered diagnostic tools."""

from dataclasses import dataclass
from pathlib import Path
import re
from threading import Event
from typing import Any, Callable, Protocol
from urllib.parse import quote

from .contracts import AIError, endpoint, identifier, mapping


@dataclass(frozen=True)
class CapabilitySet:
    """Declare adapter features independently of runtime connectivity checks."""
    structured_output: bool
    event_stream: bool
    cancellation: bool


@dataclass(frozen=True)
class ToolOperation:
    """Represent a validated HTTP operation with explicit inputs, effects, and evidence fields."""
    name: str
    method: str
    path: str
    parameters: dict
    response_fields: tuple
    expected_status: int
    effect: str
    credential_ref: str | None


class ToolAdapter(Protocol):
    """Define the interface implemented by registered local tool executors."""

    def execute(self, inputs: dict, directory: Path, stop: Event) -> dict:
        """Validate exact input types before dispatching the registered operation."""
        ...


@dataclass(frozen=True)
class RegisteredTool:
    """Bind an approved operation to its environment and input contract."""
    name: str
    environment: str | None
    effect: str
    parameters: dict
    invoke: Callable[[dict, Path, Event], dict]

    def execute(self, inputs: dict, directory: Path, stop: Event) -> dict:
        """Validate exact input types before dispatching the registered operation."""
        validate_inputs(self.parameters, inputs)
        return self.invoke(inputs, directory, stop)


PLACEHOLDER = re.compile(r"{([a-z][a-z0-9_-]{0,63})}")
SAFE_NAME = re.compile(r"[a-zA-Z0-9_-]{1,64}")
METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"}


def parse_operation(name, spec, environment):
    """Validate HTTP method/effect consistency, path placeholders, and response allowlists."""
    identifier(name, "Operation ID")
    mapping(spec, "HTTP operation", ("method", "path", "parameters", "response_fields",
                                     "expected_status", "effect", "credential_ref"))
    method = spec.get("method", "GET")
    path = spec.get("path")
    if not isinstance(method, str) or method not in METHODS:
        raise AIError("invalid_operation", "Unsupported HTTP method.")
    if not isinstance(path, str):
        raise AIError("invalid_operation",
                      "An operation requires a relative path.")
    endpoint(environment, PLACEHOLDER.sub("parameter", path))
    effect = spec.get("effect", "read")
    if effect != ("read" if method in ("GET", "HEAD") else "write"):
        raise AIError("invalid_operation",
                      "Operation effect must match the HTTP method.")
    parameters = mapping(spec.get("parameters", {}), "Operation parameters")
    if len(parameters) > 20:
        raise AIError("invalid_operation",
                      "At most 20 parameters are allowed.")
    for key, rule in parameters.items():
        identifier(key, "Parameter")
        if rule not in ("string", "integer", "boolean"):
            raise AIError("invalid_operation",
                          "Parameters must be string, integer or boolean.")
    placeholders = set(PLACEHOLDER.findall(path))
    if not placeholders <= set(parameters) or (effect == "read" and placeholders != set(parameters)):
        raise AIError("invalid_operation",
                      "Each path placeholder needs a declared parameter.")
    response = spec.get("response_fields", [])
    if not isinstance(response, list) or len(response) > 20 or any(
        not isinstance(key, str) or not SAFE_NAME.fullmatch(key) for key in response
    ):
        raise AIError("invalid_operation",
                      "Response fields must be explicitly named.")
    expected_status = spec.get("expected_status", 200)
    if type(expected_status) is not int or not 200 <= expected_status <= 599 or 300 <= expected_status < 400:
        raise AIError("invalid_operation",
                      "The expected HTTP status must be a non-redirect response.")
    credential = spec.get("credential_ref")
    if credential is not None:
        identifier(credential, "Credential reference")
    return ToolOperation(name, method, path, parameters, tuple(response), expected_status, effect, credential)


def validate_inputs(parameters, inputs):
    """Require exact declared keys and scalar types, excluding booleans from integer inputs."""
    mapping(inputs, "Tool inputs", parameters)
    if set(inputs) != set(parameters):
        raise AIError("invalid_inputs",
                      "Tool inputs must match the registered parameters.")
    types = {"string": str, "integer": int, "boolean": bool}
    for key, value in inputs.items():
        kind = parameters[key]
        if type(value) is not types[kind] or (kind == "string" and len(value) > 1024):
            raise AIError("invalid_inputs",
                          f"Invalid value for parameter {key}.")
        if kind == "integer" and abs(value) > 2**53 - 1:
            raise AIError("invalid_inputs",
                          f"Parameter {key} is out of range.")


def render_http(operation, environment, inputs):
    """Render validated inputs into safe path segments and a separate JSON request body."""
    placeholders = set(PLACEHOLDER.findall(operation.path))
    if any(not SAFE_NAME.fullmatch(str(inputs[key])) for key in placeholders):
        raise AIError("invalid_inputs",
                      "Path parameters must be single, safe path segments.")
    path = PLACEHOLDER.sub(lambda match: quote(
        str(inputs[match[1]]), safe=""), operation.path)
    body = {key: value for key, value in inputs.items()
            if key not in placeholders}
    return endpoint(environment, path), body


def registered_http(name, tool, shared, local, inputs, observe):
    """Resolve the environment and credential before exposing the bound operation."""
    environment_ref = tool["environment_ref"]
    environment = shared["environments"][environment_ref]
    definitions = tool.get("operations", {})
    if not isinstance(name, str) or name not in definitions:
        raise AIError("invalid_operation",
                      "Choose a registered HTTP operation.")
    spec = parse_operation(name, definitions[name], environment)
    validate_inputs(spec.parameters, inputs)
    address, _ = render_http(spec, environment, inputs)
    if not observe(address, inspect_only=True):
        raise AIError("loopback_required",
                      "The operation origin must use loopback.")
    variable = local.get("credentials", {}).get(spec.credential_ref)
    if spec.credential_ref and not variable:
        raise AIError("credential_unavailable",
                      "Add this credential reference to ai-local.yaml.")

    def invoke(params, _directory, stop):
        """Check cancellation before dispatch and request only the registered evidence fields."""
        if stop.is_set():
            raise AIError(
                "cancelled", "The operation was cancelled before dispatch.")
        url, body = render_http(spec, environment, params)
        return observe(url, include_body=True, method=spec.method,
                       body=body if spec.effect == "write" else None,
                       expected_status=spec.expected_status, path_template=spec.path,
                       response_fields=spec.response_fields, credential_var=variable)

    return RegisteredTool(spec.name, environment_ref, spec.effect, spec.parameters, invoke)
