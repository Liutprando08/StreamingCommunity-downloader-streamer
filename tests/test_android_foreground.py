"""Tests for the Android foreground-service notification helper.

The module lives in ``android/`` (not importable as a package on desktop), so
it is loaded from its path.  Importing it must not touch pyjnius or Android.
"""

from __future__ import annotations

import importlib.util
import os
import unittest
from pathlib import Path
from unittest import mock

_MODULE_PATH = Path(__file__).resolve().parents[1] / "android" / "foreground.py"
_SPEC = importlib.util.spec_from_file_location("android_foreground", _MODULE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
foreground = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(foreground)


class NotificationTextTest(unittest.TestCase):
    def test_percentage_speed_and_size(self):
        text, progress = foreground._notification_text(
            {"progress": 42.6, "speed": "1.2 MB/s", "size": "10/50 MB"}
        )
        self.assertEqual(progress, 42)
        self.assertEqual(text, "43% · 1.2 MB/s · 10/50 MB")

    def test_progress_is_clamped(self):
        self.assertEqual(
            foreground._notification_text({"progress": 150}), ("100%", 100)
        )
        self.assertEqual(
            foreground._notification_text({"progress": -5}), ("0%", 0)
        )
        self.assertEqual(foreground._notification_text({}), ("0%", 0))

    def test_invalid_progress_is_zero(self):
        self.assertEqual(
            foreground._notification_text({"progress": "not-a-number"}),
            ("0%", 0),
        )


class NoOpOffAndroidTest(unittest.TestCase):
    def test_start_is_a_noop_without_android(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ANDROID_ARGUMENT", None)
            notifier = foreground.DownloadNotification()
            self.assertFalse(notifier.start("Download"))
            self.assertFalse(notifier._active)
            notifier.stop()

    def test_stop_without_start_is_a_noop(self):
        foreground.DownloadNotification().stop()


if __name__ == "__main__":
    unittest.main()
