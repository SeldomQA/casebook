"""Verify filesystem filtering and shutdown without real timing or OS watchers."""

from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from watchdog.events import FileClosedNoWriteEvent, FileModifiedEvent, FileMovedEvent, FileOpenedEvent

from casebook.watcher import CasebookWatcher, _YamlChangeHandler


class WatcherTests(unittest.TestCase):
    def test_read_only_events_do_not_schedule_another_scan(self):
        handler = _YamlChangeHandler(Mock())
        with patch("casebook.watcher.threading.Timer") as timer:
            handler.on_any_event(FileOpenedEvent("cases.yaml"))
            handler.on_any_event(FileClosedNoWriteEvent("cases.yaml"))
            handler.on_any_event(FileModifiedEvent("notes.md"))
        timer.assert_not_called()

    def test_renaming_into_yaml_is_detected_and_bursts_share_one_pending_timer(self):
        handler = _YamlChangeHandler(Mock())
        first, second = Mock(), Mock()
        with patch("casebook.watcher.threading.Timer", side_effect=[first, second]) as timer:
            handler.on_any_event(FileMovedEvent("draft.tmp", "cases.YAML"))
            handler.on_any_event(FileModifiedEvent("cases.YAML"))
        self.assertEqual(timer.call_count, 2)
        first.cancel.assert_called_once()
        second.start.assert_called_once()

    def test_shutdown_cancels_pending_refresh_and_ignores_late_events(self):
        with patch("casebook.watcher.Observer") as observer, \
             patch("casebook.watcher.threading.Timer") as timer, patch.object(Path, "exists", return_value=True):
            watcher = CasebookWatcher(Path.cwd(), ["releases"], Mock())
            watcher.start()
            handler = observer.return_value.schedule.call_args.args[0]
            handler.on_any_event(FileModifiedEvent("cases.yaml"))
            watcher.stop()
            timer.return_value.cancel.assert_called_once()
            # A callback already queued by the timer must also honor shutdown.
            timer.call_args.args[1]()
            watcher.on_change.assert_not_called()
            handler.on_any_event(FileModifiedEvent("cases.yaml"))
            self.assertEqual(timer.call_count, 1)
            observer.return_value.stop.assert_called_once()


if __name__ == "__main__":
    unittest.main()
