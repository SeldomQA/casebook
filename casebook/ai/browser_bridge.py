"""Serve bounded browser actions to an Agent over a task-local MCP channel."""

import json
import os
from pathlib import Path
from shutil import which
from urllib.parse import urlsplit

from .contracts import AIError, ProbeResult, string
from .http_tools import loopback
from .probes import run_command
from .stdio_bridge import dispatch, main


def browser_target(value):
    """Accept HTTPS targets or loopback HTTP without embedded credentials."""
    value = string(value, "Browser target")
    try:
        url = urlsplit(value)
        address = url.hostname, url.port
    except ValueError:
        raise AIError("invalid_browser_target",
                      "The browser target is invalid.") from None
    if (not address[0] or url.username is not None or url.password is not None or "\\" in value
            or any(char.isspace() for char in value)
            or not (url.scheme == "https" or url.scheme == "http" and loopback(address[0]))):
        raise AIError("invalid_browser_target",
                      "Use an HTTPS browser target or a local loopback HTTP target.")
    return value


ACTIONS = ("open", "observe", "click", "double_click",
           "hover", "fill", "press", "reload")
ELEMENT_ACTIONS = ("click", "double_click", "hover", "fill", "press")
KEYS = {"Enter", "Escape", "Tab", "Space",
        "Backspace", "Delete", "ArrowUp", "ArrowDown"}


def ego_path(local=None):
    """Resolve the local browser override before falling back to the environment and PATH."""
    override = (local or {}).get("browser", {}).get("executable")
    return which(override or os.environ.get("EGO_BROWSER_BIN", "ego-browser"))


def probe_browser(root, local):
    """Verify browser RPC in a dedicated blank task without visiting authenticated sites."""
    executable = ego_path(local)
    if not executable:
        return ProbeResult("unavailable", "executable_missing")
    try:
        code, version = run_command(
            [executable, "--version"], root, 8, limit=8192)
        if code:
            return ProbeResult("unavailable", "browser_failed")
        # A dedicated blank task confirms the browser RPC works; never inspect user tabs or sites.
        script = ('let task; try { task = await taskSpace("Casebook connection check"); '
                  'const page = task.page("p1"); await page.goto("about:blank"); const url = await page.url(); '
                  'if (url !== "about:blank") throw new Error("Unexpected probe page"); '
                  'console.log("CASEBOOK_BROWSER_CONNECTED"); '
                  '} finally { if (task) await task.finish({keep: []}); }')
        code, output = run_command(
            [executable, "nodejs", "-e", script], root, 20, limit=16384)
        if code or "CASEBOOK_BROWSER_CONNECTED" not in output.splitlines():
            return ProbeResult("unavailable", "browser_unavailable", version.strip()[:250])
        return ProbeResult("available", "connected", version.strip()[:250])
    except AIError as exc:
        return ProbeResult("unavailable", "timeout" if exc.code == "timeout" else "browser_failed")
    except OSError:
        return ProbeResult("unavailable", "browser_failed")


def run_ego(directory, action, *, executable=None, **arguments):
    """Execute the packaged ego action script and decode its marked JSON response."""
    executable = which(executable) if executable else ego_path()
    if executable is None:
        raise AIError(
            "browser_missing", "ego-browser is unavailable. Start Casebook with ego-browser on PATH.")
    script = Path(__file__).with_name(
        "ego_step.js").read_text(encoding="utf-8")
    args = {"directory": str(directory), "action": action, **arguments}
    code, output = run_command(
        [executable, "nodejs", "-e", "const request = " +
            json.dumps(args) + ";\n" + script],
        directory, 30, limit=128 * 1024,
    )
    marker = "CASEBOOK_EGO_RESULT "
    reply = next((line[len(marker):] for line in reversed(
        output.splitlines()) if line.startswith(marker)), None)
    if not reply:
        detail = next((line.strip()
                      for line in output.splitlines() if "Error:" in line), "")
        raise AIError(
            "browser_failed", detail[:240] or "ego lite did not return a browser result.")
    result = json.loads(reply)
    if code or "error" in result:
        raise AIError("browser_failed", result.get("error")
                      or "ego lite could not complete the action.")
    return result


class BrowserSession:
    """Track action budgets and real observations for one approved browser target."""

    def __init__(self, *, max_actions=60, max_observations=24, capture_initial=False, executable=None):
        """Set action and observation budgets for this browser session."""
        self.executable = executable
        self.actions = 0
        self.observations = []
        self.max_actions = max_actions
        self.max_observations = max_observations
        self.capture_initial = capture_initial

    def step(self, directory, args):
        """Perform a supported action and capture fresh evidence after page observations."""
        action = args.get("action")
        if set(args) - {"action", "selector", "value"} or action not in ACTIONS:
            raise ValueError("Choose a supported browser action.")
        if action in ELEMENT_ACTIONS:
            if self.actions >= self.max_actions:
                raise ValueError("The browser action limit was reached.")
            selector = args.get("selector")
            if not isinstance(selector, str) or not selector or len(selector) > 500:
                raise ValueError(
                    "Provide a short selector for a visible page element.")
            if action in ("fill", "press"):
                value = args.get("value")
                if not isinstance(value, str) or len(value) > 1000 or action == "press" and value not in KEYS:
                    raise ValueError("Provide text or an allowed key.")
            (directory / "browser-evidence.json").unlink(missing_ok=True)
            result = run_ego(directory, action, executable=self.executable,
                             selector=selector, value=args.get("value"))
            self.actions += 1
            return result

        capture = self.actions > 0 or self.capture_initial
        if capture and len(self.observations) >= self.max_observations:
            raise ValueError("The browser observation limit was reached.")
        (directory / "browser-evidence.json").unlink(missing_ok=True)
        state = run_ego(directory, action, executable=self.executable,
                        capture=capture, continuing=self.actions > 0)
        if not self.observations or capture:
            self.observations.append(state)
        if capture:
            screenshot = directory / "browser-screenshot.png"
            if not screenshot.is_file() or not 0 < screenshot.stat().st_size <= 4 * 1024 * 1024:
                raise ValueError(
                    "The browser screenshot is missing or exceeds the evidence size limit.")
            (directory / "browser-evidence.json").write_text(json.dumps({
                "observed": True, "source": "ego-lite", "interaction_count": self.actions,
                "observations": self.observations,
            }), encoding="utf-8")
        return state

    def dispatch(self, method, params, directory):
        """Expose browser actions over MCP while returning bounded tool-error messages."""
        if method == "tools/list":
            return {"tools": [{"name": "browser_step", "description": (
                "Operate the approved page in ego lite with its current browser session. Open and observe return real UI state. "
                "Use a selector for element actions; value is text for fill or a key for press. "
                "Observe after mutations to collect screenshot and state evidence."),
                "inputSchema": {"type": "object", "properties": {
                    "action": {"type": "string", "enum": list(ACTIONS)},
                    "selector": {"type": "string"}, "value": {"type": "string"},
                }, "required": ["action"], "additionalProperties": False}}]}
        if method == "tools/call":
            if params.get("name") != "browser_step" or not isinstance(params.get("arguments"), dict):
                raise ValueError("Invalid browser tool call.")
            try:
                result = self.step(directory, params["arguments"])
                return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]}
            except Exception as exc:
                message = str(exc).partition("\n")[
                    0][:250] or "The browser action failed."
                return {"isError": True, "content": [{"type": "text", "text": message}]}
        return dispatch(method, params, directory)


if __name__ == "__main__":
    main(BrowserSession().dispatch)
