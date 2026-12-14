"""The tracker keeps the final (public) path after the Android export."""

from __future__ import annotations

import threading
import unittest
from unittest import mock

from StreamingCommunity.source.utils.tracker import DownloadTracker


def _fresh_tracker() -> DownloadTracker:
    tracker = object.__new__(DownloadTracker)
    tracker._initialized = True
    tracker.downloads = {}
    tracker.history = []
    tracker.stop_events = {}
    tracker.active_processes = {}
    tracker.stale_timeout_seconds = 0
    tracker._lock = threading.Lock()
    return tracker


class TrackerPathUpdateTest(unittest.TestCase):
    def test_completed_entry_takes_the_exported_path(self):
        tracker = _fresh_tracker()
        tracker.start_download("dl1", "Matrix", "streamingcommunity")

        with mock.patch.object(tracker, "_persist_history_entry"):
            tracker.complete_download(
                "dl1", success=True, path="/private/Video/Movie/Matrix/Matrix.mkv"
            )
            tracker.complete_download(
                "dl1",
                success=True,
                path="Movies/StreamingCommunity/Movie/Matrix/Matrix.mkv",
            )

        self.assertEqual(
            tracker.history[-1]["path"],
            "Movies/StreamingCommunity/Movie/Matrix/Matrix.mkv",
        )
        self.assertEqual(tracker.history[-1]["status"], "completed")

    def test_missing_path_keeps_the_previous_value(self):
        tracker = _fresh_tracker()
        tracker.start_download("dl2", "Matrix", "streamingcommunity")

        with mock.patch.object(tracker, "_persist_history_entry"):
            tracker.complete_download(
                "dl2", success=True, path="/private/Video/Movie/Matrix/Matrix.mkv"
            )
            tracker.complete_download("dl2", success=True)

        self.assertEqual(
            tracker.history[-1]["path"], "/private/Video/Movie/Matrix/Matrix.mkv"
        )

    def test_export_progress_updates_the_finished_entry(self):
        tracker = _fresh_tracker()
        tracker.start_download("dl3", "Matrix", "streamingcommunity")

        with mock.patch.object(tracker, "_persist_history_entry"):
            tracker.complete_download(
                "dl3", success=True, path="/private/Video/Movie/Matrix/Matrix.mkv"
            )
            tracker.update_export_progress("dl3", 42.5, "1.00 GB/2.00 GB")

            entry = tracker.history[-1]
            self.assertEqual(entry["status"], "exporting")
            self.assertAlmostEqual(entry["progress"], 42.5)
            self.assertEqual(entry["size"], "1.00 GB/2.00 GB")
            self.assertEqual(entry["speed"], "")

            # The final completion closes the provisional "exporting" state
            # and records the public path.
            tracker.complete_download(
                "dl3",
                success=True,
                path="Movies/StreamingCommunity/Movie/Matrix/Matrix.mkv",
            )

        entry = tracker.history[-1]
        self.assertEqual(entry["status"], "completed")
        self.assertEqual(
            entry["path"], "Movies/StreamingCommunity/Movie/Matrix/Matrix.mkv"
        )
        self.assertEqual(
            [item for item in tracker.history if item["id"] == "dl3"], [entry]
        )

    def test_export_progress_ignores_unknown_downloads(self):
        tracker = _fresh_tracker()
        tracker.update_export_progress("missing", 50.0)
        self.assertEqual(tracker.history, [])
        self.assertEqual(tracker.downloads, {})


if __name__ == "__main__":
    unittest.main()
