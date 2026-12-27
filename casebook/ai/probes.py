"""Bounded checks of actual local adapters."""

import os
from pathlib import Path
import queue
import selectors
import shutil
import signal
import subprocess
import threading
import time

from .contracts import AIError, ProbeResult


def _terminate_command(process):
    """Stop a command and its child processes after cancellation or a bound failure."""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            process.kill()
        except OSError:
            pass
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _run_command_windows(argv, cwd, timeout, limit, *, stdin, env, cancelled, on_stdout, pass_fds):
    """Run a bounded command on Windows, where selectors cannot watch pipe handles."""
    if pass_fds:
        raise ValueError("pass_fds is not supported on Windows.")
    deadline = time.monotonic() + timeout
    with subprocess.Popen(
        argv,
        cwd=cwd,
        stdin=stdin or subprocess.DEVNULL,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE if on_stdout is not None else subprocess.STDOUT,
        start_new_session=True,
    ) as process:
        chunks = queue.Queue()
        readers = []

        def read_stream(stream, name):
            """Feed chunks to the main loop; pipe reads are blocking on Windows."""
            try:
                while True:
                    chunk = os.read(stream.fileno(), 8192)
                    if not chunk:
                        break
                    chunks.put((name, chunk))
            except (OSError, ValueError):
                pass
            finally:
                chunks.put((name, None))

        streams = [("stdout", process.stdout)]
        if on_stdout is not None:
            streams.append(("stderr", process.stderr))
        for name, stream in streams:
            reader = threading.Thread(
                target=read_stream, args=(stream, name), daemon=True)
            reader.start()
            readers.append(reader)

        output = bytearray()
        received = 0
        pending = len(streams)
        try:
            while pending:
                if cancelled():
                    raise AIError("cancelled", "The command was cancelled.")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AIError("timeout", "The local command timed out.")
                try:
                    name, chunk = chunks.get(timeout=min(remaining, .2))
                except queue.Empty:
                    continue
                if chunk is None:
                    pending -= 1
                    continue
                received += len(chunk)
                if received > limit:
                    raise AIError(
                        "output_limit", "The local command exceeded the output limit.")
                if name == "stdout" and on_stdout is not None:
                    on_stdout(chunk)
                else:
                    output.extend(chunk)
            while process.poll() is None:
                if cancelled():
                    raise AIError("cancelled", "The command was cancelled.")
                if time.monotonic() >= deadline:
                    raise AIError("timeout", "The local command timed out.")
                time.sleep(.05)
            return process.returncode, output.decode("utf-8", errors="replace")
        except BaseException:
            _terminate_command(process)
            raise
        finally:
            for reader in readers:
                reader.join(timeout=2)


def run_command(argv, cwd, timeout, limit=128 * 1024, *, stdin=None, env=None, cancelled=lambda: False, on_stdout=None, pass_fds=()):
    """Run an argument vector with bounded output, a deadline, and process-group cancellation."""
    if os.name == "nt":
        return _run_command_windows(
            argv, cwd, timeout, limit, stdin=stdin, env=env, cancelled=cancelled,
            on_stdout=on_stdout, pass_fds=pass_fds,
        )
    deadline = time.monotonic() + timeout
    with subprocess.Popen(argv, cwd=cwd, stdin=stdin or subprocess.DEVNULL, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE if on_stdout else subprocess.STDOUT, start_new_session=True,
                          pass_fds=pass_fds) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ, True)
                if process.stderr:
                    selector.register(
                        process.stderr, selectors.EVENT_READ, False)
                output = bytearray()
                received = 0
                while selector.get_map():
                    remaining = deadline - time.monotonic()
                    if cancelled():
                        raise AIError(
                            "cancelled", "The command was cancelled.")
                    if remaining <= 0:
                        raise AIError(
                            "timeout", "The local command timed out.")
                    for stream, _ in selector.select(min(remaining, .2)):
                        chunk = os.read(stream.fd, 8192)
                        if not chunk:
                            selector.unregister(stream.fileobj)
                            continue
                        received += len(chunk)
                        if received > limit:
                            raise AIError(
                                "output_limit", "The local command exceeded the output limit.")
                        # With an observer, keep stderr for classification and stream stdout separately.
                        if stream.data and on_stdout:
                            on_stdout(chunk)
                        else:
                            output.extend(chunk)
            while process.poll() is None:
                if cancelled():
                    raise AIError("cancelled", "The command was cancelled.")
                if time.monotonic() >= deadline:
                    raise AIError("timeout", "The local command timed out.")
                time.sleep(.05)
            code = process.returncode
            return code, output.decode("utf-8", errors="replace")
        except BaseException:
            _terminate_command(process)
            raise


def codex_path(override=None):
    """Prefer an explicit executable, then the environment, bundled apps, and PATH."""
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


def qoder_path(override=None, *, cn=False):
    """Resolve an explicit Qoder executable, environment override, or supported CLI name."""
    configured = override or os.environ.get("QODER_CN_BIN" if cn else "QODER_BIN")
    if configured:
        return configured
    names = ("qoderclicn", "qodercn") if cn else ("qoder", "qodercli", "qoderclicn", "qodercn")
    for name in names:
        executable = shutil.which(name)
        if executable:
            return executable
    # Desktop launches may not inherit the shell PATH updated by the installer.
    for name in names:
        executable = Path.home() / ".local" / "bin" / name
        if executable.is_file() and os.access(executable, os.X_OK):
            return str(executable)
    if os.name == "nt":
        home = Path.home()
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        roaming = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
        data = home / (".qoder-cn" if cn else ".qoder")
        folders = (local / "qodercli", local / "qodercn", local / "qoderclicn",
                   data / "bin", roaming / "npm", local / "pnpm", local / "Yarn" / "bin")
        for name in names:
            folders += (data / "bin" / name, local / "qodercli" / name)
        for folder in folders:
            for name in names:
                for suffix in (".exe", ".cmd", ".bat"):
                    executable = folder / (name + suffix)
                    if executable.is_file() and os.access(executable, os.X_OK):
                        return str(executable)
    return None


def workbuddy_path(override=None):
    """Resolve WorkBuddy's bundled CLI or an explicitly installed CodeBuddy CLI."""
    if override or os.environ.get("WORKBUDDY_BIN"):
        return override or os.environ["WORKBUDDY_BIN"]
    for name in ("codebuddy", "cbc"):
        executable = shutil.which(name)
        if executable:
            return executable
        executable = Path.home() / ".local" / "bin" / name
        if executable.is_file() and os.access(executable, os.X_OK):
            return str(executable)
    standalone = Path.home() / ".local/share/casebook/workbuddy-cli/node_modules/.bin/codebuddy"
    if standalone.is_file() and os.access(standalone, os.X_OK):
        return str(standalone)
    bundle = "WorkBuddy.app/Contents/Resources/app.asar.unpacked/cli/bin/codebuddy"
    for folder in (Path("/Applications"), Path.home() / "Applications"):
        executable = folder / bundle
        if executable.is_file() and os.access(executable, os.X_OK):
            return str(executable)
    if os.name == "nt":
        roots = []
        for key in ("PROGRAMFILES", "PROGRAMW6432", "PROGRAMFILES(X86)"):
            if os.environ.get(key):
                roots.append(Path(os.environ[key]) / "WorkBuddy")
        if os.environ.get("LOCALAPPDATA"):
            roots.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "WorkBuddy")
        for root in dict.fromkeys(roots):
            bases = [root, *sorted(root.glob("versions/*"), reverse=True)]
            for base in bases:
                executable = base / "resources/app.asar.unpacked/cli/bin/codebuddy"
                if executable.is_file():
                    return str(executable)
    return None


def workbuddy_command(executable):
    """Return the command prefix for a WorkBuddy CLI, adding Node for bundled scripts on Windows."""
    path = Path(executable)
    if os.name == "nt" and path.is_file():
        try:
            with path.open("rb") as handle:
                head = handle.read(160)
        except OSError:
            head = b""
        script = path.suffix.lower() in (".js", ".mjs", ".cjs") or (
            not path.suffix and head.startswith(b"#!") and b"node" in head.lower())
        if script:
            versions = Path.home() / ".workbuddy" / "binaries" / "node" / "versions"
            node = os.environ.get("WORKBUDDY_NODE") or next(
                (str(path) for path in sorted(versions.glob("*/node.exe"), reverse=True)), None
            ) or shutil.which("node")
            if node:
                return [node, str(path)]
    return [executable]


def agent_path(adapter, override=None):
    """Resolve only executables belonging to a supported adapter."""
    if adapter == "qoder-cn":
        return qoder_path(override, cn=True)
    return {"codex": codex_path, "qoder": qoder_path, "workbuddy": workbuddy_path}[adapter](override)


def probe_agent(root, entry, local):
    """Check CLI installation and required flags without starting a QA execution."""
    if not entry.get("enabled", True):
        return ProbeResult("disabled", "disabled")
    if os.name != "posix":
        return ProbeResult("unknown", "unsupported_platform")
    executable = codex_path(local.get("executable"))
    if not executable or not Path(executable).is_file():
        return ProbeResult("unavailable", "executable_missing")
    try:
        code, output = run_command([executable, "--version"], root, 3)
        version = next((line for line in output.splitlines()
                       if line.startswith("codex-cli ")), None)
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
    """Resolve an executable Python interpreter and an existing project-local test target."""
    entry = local.get("entrypoints", {}).get(tool["entrypoint_ref"])
    if not entry:
        raise AIError("entrypoint_missing",
                      "Configure the runner entrypoint in ai-local.yaml.")
    python = Path(entry["python"])
    target = (root / entry["target"]).resolve()
    if not python.is_file() or not os.access(python, os.X_OK):
        raise AIError("executable_missing",
                      "The configured Python executable is unavailable.")
    if Path(entry["target"]).is_absolute() or not target.is_relative_to(root) or not target.exists():
        raise AIError("invalid_target",
                      "The runner target must exist inside the project.")
    return python, target
