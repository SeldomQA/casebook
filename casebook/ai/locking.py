"""Cross-platform nonblocking file locks for project execution leases."""

from __future__ import annotations

import errno
import os
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl


class FileLock:
    """Hold an exclusive lock on one byte of a lock file until it is closed."""

    def __init__(self, handle):
        self._handle = handle

    @classmethod
    def acquire(cls, path):
        """Acquire the lock without waiting, raising BlockingIOError when it is held."""
        handle = Path(path).open("a+b")
        try:
            if os.name == "nt":
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EDEADLOCK):
                        raise
                    raise BlockingIOError(
                        errno.EACCES, "The project lock is already held.") from None
            else:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            handle.close()
            raise
        return cls(handle)

    def fileno(self):
        """Return the underlying descriptor for portable numeric-file access."""
        return self._handle.fileno()

    def child_fileno(self):
        """Return a descriptor that lets an Agent child keep the lease alive on POSIX."""
        return self.fileno() if os.name != "nt" else None

    def close(self):
        """Release the lock and close the descriptor; calling twice is harmless."""
        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            if os.name == "nt":
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        finally:
            handle.close()

    def __enter__(self):
        return self

    def __exit__(self, _kind, _value, _traceback):
        self.close()
