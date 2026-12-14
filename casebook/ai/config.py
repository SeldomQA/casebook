"""Project AI settings and machine-local overrides."""

from contextlib import contextmanager
import hashlib
import io
import os
import re
from pathlib import Path
import tempfile

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from .contracts import AIError, endpoint, identifier, mapping, project_relative, string, validate_shared

try:
    import fcntl
except ImportError:
    fcntl = None


class SettingsStore:
    """Separate shareable project configuration from machine-local overrides."""

    editable = ("default_agent", "agents", "tools",
                "environments", "requirements_dir", "browser", "agent_paths")

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.directory = self.root / ".casebook"

    def path(self, name):
        """Resolve a settings entry while rejecting symlinked settings directories or files."""
        path = self.directory / name
        if self.directory.is_symlink() or path.is_symlink():
            raise AIError(
                "unsafe_path", "AI settings cannot use symbolic links.")
        return path

    def _read(self, name):
        """Read bounded YAML and retain original bytes for optimistic revision checks."""
        path = self.path(name)
        try:
            with path.open("rb") as file:
                raw = file.read(256 * 1024 + 1)
        except FileNotFoundError:
            return b"", {}
        if len(raw) > 256 * 1024:
            raise AIError("invalid_config", f"{name} exceeds the size limit.")
        try:
            data = YAML(typ="rt").load(raw) if raw else {}
        except (YAMLError, UnicodeError, ValueError):
            raise AIError("invalid_config",
                          f"{name} contains invalid YAML.") from None
        return raw, mapping(data, name)

    def read(self):
        """Validate both configuration files and hash their exact bytes into one revision."""
        raw, shared = self._read("ai.yaml")
        local_raw, local = self._read("ai-local.yaml")
        validate_shared(shared)
        mapping(local, "Local configuration", ("agents",
                "entrypoints", "credentials", "browser"))
        browser = mapping(local.get("browser", {}),
                          "Local browser", ("executable",))
        if browser.get("executable") is not None:
            if not Path(string(browser["executable"], "Browser executable")).is_absolute():
                raise AIError("invalid_config",
                              "Browser executable must be an absolute path.")
        for key, item in mapping(local.get("agents", {}), "Local agents").items():
            identifier(key, "Agent ID")
            mapping(item, "Local Agent", ("executable",))
            executable = string(item.get("executable"), "Executable")
            if not Path(executable).is_absolute():
                raise AIError("invalid_config",
                              "Local executable must be an absolute path.")
        for key, item in mapping(local.get("entrypoints", {}), "Local entrypoints").items():
            identifier(key, "Entrypoint ID")
            mapping(item, "Local entrypoint",
                    ("python", "target", "expected_tests"))
            if not Path(string(item.get("python"), "Python executable")).is_absolute():
                raise AIError("invalid_config",
                              "Python executable must be an absolute path.")
            string(item.get("target"), "Test target")
            targets = item.get("expected_tests", [])
            if not isinstance(targets, list) or len(targets) > 200:
                raise AIError("invalid_config",
                              "Expected tests must be a list of test names.")
            for target in targets:
                string(target, "Expected test name")
            if len(set(targets)) != len(targets):
                raise AIError("invalid_config",
                              "Expected test names must be distinct.")
        for key, reference in mapping(local.get("credentials", {}), "Local credentials").items():
            identifier(key, "Credential ID")
            if not isinstance(reference, str) or not re.fullmatch(r"[A-Z_][A-Z0-9_]*", reference):
                raise AIError(
                    "invalid_config", "A credential must reference an environment variable.")
        revision = hashlib.sha256(hashlib.sha256(raw).digest(
        ) + hashlib.sha256(local_raw).digest()).hexdigest()
        return shared, local, revision, bool(raw)

    def public(self):
        """Expose editable settings and local reference names without returning credential mappings."""
        shared, local, revision, configured = self.read()
        environments = {}
        for key, entry in shared.get("environments", {}).items():
            try:
                endpoint(entry, None)
            except AIError:
                # A base URL from an unrelated environment may contain credentials.
                continue
            environments[key] = {"base_url": entry["base_url"]}
        return {"revision": revision, "configured": configured,
                "default_agent": shared.get("default_agent"),
                "requirements_dir": shared.get("requirements_dir"),
                "browser": local.get("browser", {}),
                "agents": shared.get("agents", {}), "tools": shared.get("tools", {}),
                "environments": environments,
                "agent_paths": {key: item["executable"] for key, item in local.get("agents", {}).items()},
                "local_agents": list(local.get("agents", {})),
                "local_entrypoints": list(local.get("entrypoints", {}))}

    def requirements_directory(self, value):
        """Require a real project directory outside Git and Casebook internal storage."""
        relative = project_relative(value, "Requirements directory")
        directory = self.root / relative
        if directory.resolve() != directory or not directory.is_dir() or relative.parts[0] in (".git", ".casebook"):
            raise AIError(
                "invalid_context", "Choose an existing requirements directory inside the project.")
        return relative

    @contextmanager
    def lock(self):
        """Hold a nonblocking process lock for the complete settings read-modify-write cycle."""
        if fcntl is None:
            raise AIError("unsupported_platform",
                          "Local AI settings writes require a POSIX host.", 501)
        path = self.path("ai-settings.lock")
        self.directory.mkdir(exist_ok=True)
        with path.open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise AIError(
                    "config_conflict", "Another settings change is in progress.", 409) from None
            yield

    def update(self, revision, changes):
        """Apply a validated patch only when its revision matches the current configuration."""
        mapping(changes, "Settings update", self.editable)
        with self.lock():
            shared, local, current, _ = self.read()
            if revision != current:
                raise AIError("config_conflict",
                              "Settings changed. Reload before saving.", 409)
            for field, value in changes.items():
                if field in ("agents", "tools", "environments"):
                    entries = shared.setdefault(field, {})
                    for entry_id, entry in mapping(value, field).items():
                        identifier(entry_id, "Entry ID")
                        if entry is None:
                            entries.pop(entry_id, None)
                        elif field == "environments":
                            update = mapping(
                                entry, "Environment update", ("base_url",))
                            endpoint(update, None)
                            original = mapping(entries.get(
                                entry_id, {}), "Environment")
                            if entry_id not in entries:
                                entries[entry_id] = original
                            original.update(update)
                        else:
                            if field == "tools" and isinstance(entry, dict) and entry.get("kind") == "http":
                                previous = entries.get(entry_id, {})
                                if "operations" not in entry and "operations" in previous:
                                    entry = {
                                        **entry, "operations": previous["operations"]}
                            entries[entry_id] = entry
                elif field == "agent_paths":
                    continue  # Validate against the resulting adapter regardless of patch order.
                elif field == "browser":
                    browser = mapping(value, "Browser update", ("executable",))
                    executable = browser.get("executable")
                    if executable:
                        if not Path(string(executable, "Browser executable")).is_absolute():
                            raise AIError(
                                "invalid_config", "Browser executable must be an absolute path.")
                        local["browser"] = {"executable": executable}
                    else:
                        local.pop("browser", None)
                elif field == "requirements_dir":
                    if value is None:
                        shared.pop(field, None)
                    else:
                        shared[field] = self.requirements_directory(
                            value).as_posix()
                else:
                    shared[field] = value
            shared.setdefault("version", 1)
            validate_shared(shared)
            names = {"codex": ("codex",), "qoder": ("qoder", "qodercli", "qoderclicn", "qodercn"),
                     "qoder-cn": ("qoderclicn", "qodercn"), "workbuddy": ("codebuddy", "cbc")}
            for key, value in mapping(changes.get("agent_paths", {}), "Agent paths").items():
                identifier(key, "Agent ID")
                if value is None:
                    local.get("agents", {}).pop(key, None)
                    continue
                adapter = shared.get("agents", {}).get(key, {}).get("adapter")
                path = Path(string(value, "Agent executable"))
                if (not path.is_absolute() or path.name not in names.get(adapter, ())
                        or not path.is_file() or not os.access(path, os.X_OK)):
                    raise AIError("invalid_config", "Choose an executable CLI for this Agent using its absolute path.")
                local.setdefault("agents", {})[key] = {"executable": value}
            output = io.StringIO()
            YAML(typ="rt").dump(shared, output)
            if changes.keys() - {"browser", "agent_paths"}:
                self._write(output.getvalue())
            if "browser" in changes or "agent_paths" in changes:
                output = io.StringIO()
                YAML(typ="rt").dump(local, output)
                self._write(output.getvalue(), "ai-local.yaml")
            return self.public()

    def _write(self, content, name="ai.yaml"):
        """Flush a sibling temporary file before atomically replacing a settings file."""
        if len(content.encode("utf-8")) > 256 * 1024:
            raise AIError("invalid_config", "Settings exceed the size limit.")
        path = self.path(name)
        fd, name = tempfile.mkstemp(dir=self.directory, prefix=".ai-")
        temp = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
