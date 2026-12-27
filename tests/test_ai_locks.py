"""Check the cross-platform file locks used by local AI configuration and execution."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from casebook.ai.config import SettingsStore
from casebook.ai.contracts import AIError
from casebook.ai.locking import FileLock


class FileLockTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.path = self.root / "project.lock"

    def test_lock_is_exclusive_and_released_on_close(self):
        first = FileLock.acquire(self.path)
        self.addCleanup(first.close)
        with self.assertRaises(BlockingIOError):
            FileLock.acquire(self.path)
        first.close()
        with FileLock.acquire(self.path) as second:
            self.addCleanup(second.close)
        FileLock.acquire(self.path).close()

    def test_lock_is_exclusive_across_processes(self):
        probe = (
            "import sys\n"
            "from casebook.ai.locking import FileLock\n"
            "try:\n"
            "    lock = FileLock.acquire(sys.argv[1])\n"
            "except BlockingIOError:\n"
            "    raise SystemExit(3)\n"
            "lock.close()\n"
        )
        with FileLock.acquire(self.path):
            blocked = subprocess.run(
                [sys.executable, "-c", probe, str(self.path)],
                cwd=Path(__file__).resolve().parents[1], check=False)
        self.assertEqual(blocked.returncode, 3)
        available = subprocess.run(
            [sys.executable, "-c", probe, str(self.path)],
            cwd=Path(__file__).resolve().parents[1], check=False)
        self.assertEqual(available.returncode, 0)

    def test_settings_lock_reports_busy_instead_of_unsupported_platform(self):
        store = SettingsStore(self.root)
        store.directory.mkdir()
        with FileLock.acquire(store.path("ai-settings.lock")):
            with self.assertRaises(AIError) as error:
                with store.lock():
                    pass
        self.assertEqual(error.exception.code, "config_conflict")
        with store.lock():
            pass

    def test_child_fileno_is_only_available_where_locks_are_inherited(self):
        with FileLock.acquire(self.path) as lock:
            self.assertEqual(lock.child_fileno() is None, os.name == "nt")
