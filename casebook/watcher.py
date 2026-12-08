"""Debounce YAML filesystem events before refreshing the workbench cache."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer


class _YamlChangeHandler(FileSystemEventHandler):
    """Debounced watchdog handler that only reacts to YAML file changes."""

    def __init__(self, on_change: Callable[[], None], debounce_seconds: float = 0.35) -> None:
        """Initialize filesystem observation and callback state without starting threads."""
        self.on_change = on_change
        self.debounce_seconds = debounce_seconds
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()
        self._closed = False

    def on_any_event(self, event: FileSystemEvent) -> None:
        """Schedule a refresh for YAML changes and ignore unrelated filesystem noise."""
        # Scanning YAML emits read events on some platforms; reacting to those would rescan forever.
        if event.is_directory or event.event_type not in {"created", "modified", "deleted", "moved", "closed"}:
            return
        paths = [event.src_path]
        dest_path = getattr(event, "dest_path", None)
        if dest_path:
            paths.append(dest_path)
        if not any(path.lower().endswith((".yaml", ".yml")) for path in paths):
            return
        self._schedule()

    def _schedule(self) -> None:
        """Coalesce bursts of editor writes into one refresh callback."""
        with self._lock:
            if self._closed:
                return
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(
                self.debounce_seconds, self._notify)
            self._timer.daemon = True
            self._timer.start()

    def _notify(self) -> None:
        """Skip a timer callback that was already queued when shutdown began."""
        with self._lock:
            if self._closed:
                return
        self.on_change()

    def close(self) -> None:
        """Cancel pending refreshes and ignore later events from the observer."""
        with self._lock:
            self._closed = True
            if self._timer:
                self._timer.cancel()


class CasebookWatcher:
    """Watch the active Casebook scan directories for YAML changes."""

    def __init__(
        self,
        project_root: Path,
        scan_dirs: list[str],
        on_change: Callable[[], None],
    ) -> None:
        """Initialize filesystem observation and callback state without starting threads."""
        self.project_root = project_root.resolve()
        self.scan_dirs = scan_dirs
        self.on_change = on_change
        self.observer = Observer()
        self.handler = _YamlChangeHandler(on_change)

    def start(self) -> None:
        """Start watching existing, de-duplicated scan directories."""
        watched = set()
        for scan_dir in self.scan_dirs:
            path = (self.project_root / scan_dir).resolve()
            if not path.exists() or path in watched:
                continue
            watched.add(path)
            self.observer.schedule(self.handler, str(path), recursive=True)
        if watched:
            self.observer.start()

    def stop(self) -> None:
        """Cancel pending refreshes and stop the observer if it was started."""
        self.handler.close()
        if self.observer.is_alive():
            self.observer.stop()
            self.observer.join(timeout=2)
