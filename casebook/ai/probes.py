"""Bounded checks of actual local adapters."""

import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import time

from .contracts import AIError, ProbeResult


def run_command(argv, cwd, timeout, limit=128 * 1024, *, stdin=None, env=None, cancelled=lambda: False):
    deadline = time.monotonic() + timeout
    with subprocess.Popen(argv, cwd=cwd, stdin=stdin or subprocess.DEVNULL, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, start_new_session=True) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                output = bytearray()
                while True:
                    remaining = deadline - time.monotonic()
                    if cancelled():
                        raise AIError("cancelled", "The command was cancelled.")
                    if remaining <= 0:
                        raise AIError("timeout", "The local command timed out.")
                    if not selector.select(min(remaining, .2)):
                        continue
                    chunk = os.read(process.stdout.fileno(), 8192)
                    if not chunk:
                        break
                    output.extend(chunk)
                    if len(output) > limit:
                        raise AIError("output_limit", "The local command exceeded the output limit.")
            while process.poll() is None:
                if cancelled():
                    raise AIError("cancelled", "The command was cancelled.")
                if time.monotonic() >= deadline:
                    raise AIError("timeout", "The local command timed out.")
                time.sleep(.05)
            code = process.returncode
            return code, output.decode("utf-8", errors="replace")
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raise


def codex_path(override=None):
    if override:
        return override
    if os.environ.get("CODEX_BIN"):
        return os.environ["CODEX_BIN"]
    for candidate in (
        "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
        "/Applications/Codex.app/Contents/Resources/codex",
    ):
        if Path(candidate).is_file():
            return candidate
    return shutil.which("codex")


def probe_agent(root, entry, local):
    if not entry.get("enabled", True):
        return ProbeResult("disabled", "disabled")
    if os.name != "posix":
        return ProbeResult("unknown", "unsupported_platform")
    executable = codex_path(local.get("executable"))
    if not executable or not Path(executable).is_file():
        return ProbeResult("unavailable", "executable_missing")
    try:
        code, output = run_command([executable, "--version"], root, 3)
        version = next((line for line in output.splitlines() if line.startswith("codex-cli ")), None)
        if code or not version or len(version) > 128:
            return ProbeResult("unavailable", "unexpected_executable")
        code, help_text = run_command([executable, "exec", "--help"], root, 3)
        if code or any(flag not in help_text for flag in ("--json", "--output-schema", "--output-last-message")):
            return ProbeResult("unavailable", "unsupported_cli", version)
        return ProbeResult("available", "installation_checked", version)
    except AIError as exc:
        return ProbeResult("unavailable", exc.code)
    except OSError:
        return ProbeResult("unavailable", "executable_error")


def runner_entry(root, tool, local):
    entry = local.get("entrypoints", {}).get(tool["entrypoint_ref"])
    if not entry:
        raise AIError("entrypoint_missing", "Configure the runner entrypoint in ai-local.yaml.")
    python = Path(entry["python"])
    target = (root / entry["target"]).resolve()
    if not python.is_file() or not os.access(python, os.X_OK):
        raise AIError("executable_missing", "The configured Python executable is unavailable.")
    if Path(entry["target"]).is_absolute() or not target.is_relative_to(root) or not target.exists():
        raise AIError("invalid_target", "The runner target must exist inside the project.")
    return python, target
