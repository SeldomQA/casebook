"""Small filesystem helpers for polling handshakes on Windows."""

from __future__ import annotations

import os
from pathlib import Path
import time


def _retryable(error):
    """Return whether a Windows sharing violation is expected to clear quickly."""
    return isinstance(error, PermissionError) or getattr(error, "winerror", None) in (5, 32, 33)


def replace_file(source, target, *, timeout=2.0):
    """Replace a file atomically, briefly retrying readers that block Windows replacement."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.replace(source, target)
            return
        except OSError as exc:
            if os.name != "nt" or not _retryable(exc) or time.monotonic() >= deadline:
                raise
            time.sleep(.01)


def wait_for_text(path, *, encoding="utf-8", timeout=1.0):
    """Read a file that another process may be replacing, retrying transient Windows errors."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            return Path(path).read_text(encoding=encoding)
        except (FileNotFoundError, PermissionError) as exc:
            if os.name != "nt" or not _retryable(exc) or time.monotonic() >= deadline:
                raise
            time.sleep(.01)
