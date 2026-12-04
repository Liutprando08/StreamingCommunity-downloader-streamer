# Android: yt-dlp does not fire progress hooks while ffmpeg (the external
# downloader) is running, so the GUI bar stayed at 0% for the whole download.
# ffmpeg already writes ``frame=... time=... speed=...`` to stderr; the
# downloader mirrors it into a file and this monitor tails that file.

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from StreamingCommunity.core.downloader import ytdlp as ytdlp_module
from StreamingCommunity.core.downloader.ytdlp import (
    YTDLP_Downloader,
    _FFmpegProgressMonitor,
    _parse_ffmpeg_stats,
)


class FakeBarManager:
    def __init__(self) -> None:
        self.payloads: list[dict] = []
        self.updated = threading.Event()

    def handle_progress_line(self, payload: dict) -> None:
        self.payloads.append(payload)
        self.updated.set()


class ParseFFmpegStatsTest(unittest.TestCase):
    def test_parses_a_real_stats_line(self):
        line = (
            "frame=   16 fps= 16 q=-1.0 size=       1KiB time=00:00:01.60 "
            "bitrate=   3.9kbits/s speed= 1.6x elapsed=0:00:01.00"
        )
        stats = _parse_ffmpeg_stats(line)
        self.assertIsNotNone(stats)
        self.assertAlmostEqual(stats["time"], 1.6)
        self.assertEqual(stats["size"], 1024)
        self.assertAlmostEqual(stats["speed"], 1.6)
        self.assertAlmostEqual(stats["bitrate"], 3900)

    def test_ignores_lines_without_time(self):
        self.assertIsNone(_parse_ffmpeg_stats("Duration: 00:00:10.00"))
        self.assertIsNone(_parse_ffmpeg_stats("[hls @ 0x1] Opening 'x.ts'"))


class FFmpegProgressMonitorTest(unittest.TestCase):
    def _write(self, path: str, text: str) -> None:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)

    def test_emits_progress_from_ffmpeg_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ffmpeg.log")
            self._write(
                path,
                "  Duration: 00:00:10.00, start: 0.000000, bitrate: 168 kb/s\n"
                "frame=   16 fps= 16 q=-1.0 size=    1024KiB time=00:00:05.00 "
                "bitrate= 168.0kbits/s speed= 2.0x\r",
            )
            bar = FakeBarManager()
            monitor = _FFmpegProgressMonitor(
                bar, log_path=path, poll_interval=0.05
            )
            monitor.start()
            try:
                self.assertTrue(bar.updated.wait(2.0))
            finally:
                monitor.stop(wait=True)

        payload = bar.payloads[-1]
        self.assertAlmostEqual(payload["pct"], 50.0, places=1)
        self.assertIn("MB", payload["size"])
        self.assertNotEqual(payload["speed"], "")

    def test_uses_expected_duration_when_playlist_has_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ffmpeg.log")
            self._write(
                path,
                "frame=   16 fps= 16 q=-1.0 size=    1024KiB time=00:00:05.00 "
                "bitrate= 168.0kbits/s speed= 2.0x\r",
            )
            bar = FakeBarManager()
            monitor = _FFmpegProgressMonitor(
                bar, log_path=path, poll_interval=0.05, expected_duration=10.0
            )
            monitor.start()
            try:
                self.assertTrue(bar.updated.wait(2.0))
            finally:
                monitor.stop(wait=True)

        self.assertAlmostEqual(bar.payloads[-1]["pct"], 50.0, places=1)

    def test_progress_never_moves_backwards(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ffmpeg.log")
            self._write(
                path,
                "  Duration: 00:00:10.00, start: 0.000000, bitrate: 168 kb/s\n"
                "frame=   16 fps= 16 q=-1.0 size=    1024KiB time=00:00:08.00 "
                "bitrate= 168.0kbits/s speed= 2.0x\r"
                "frame=   16 fps= 16 q=-1.0 size=    1024KiB time=00:00:02.00 "
                "bitrate= 168.0kbits/s speed= 2.0x\r",
            )
            bar = FakeBarManager()
            monitor = _FFmpegProgressMonitor(
                bar, log_path=path, poll_interval=0.05
            )
            monitor.start()
            try:
                self.assertTrue(bar.updated.wait(2.0))
            finally:
                monitor.stop(wait=True)

        self.assertAlmostEqual(bar.payloads[-1]["pct"], 80.0, places=1)

    def test_finished_does_not_report_late_merge_stats(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ffmpeg.log")
            bar = FakeBarManager()
            monitor = _FFmpegProgressMonitor(
                bar, log_path=path, poll_interval=0.05
            )
            monitor.start()
            monitor.finish()

            # A native HLS download finishes before yt-dlp merges with ffmpeg.
            # Those late stats must not pull the bar back below 100%.
            self._write(
                path,
                "  Duration: 00:00:10.00, start: 0.000000, bitrate: 168 kb/s\n"
                "frame=   16 fps= 16 q=-1.0 size=    1024KiB time=00:00:05.00 "
                "bitrate= 168.0kbits/s speed= 2.0x\r",
            )
            monitor.stop(wait=True)
            time.sleep(0.2)
            self.assertEqual(bar.payloads, [])


class ExpectedDurationTest(unittest.TestCase):
    def _downloader(self) -> YTDLP_Downloader:
        return YTDLP_Downloader(
            "https://example.com/master.m3u8",
            output_path="/tmp/example.mkv",
        )

    def test_reads_top_level_duration(self):
        downloader = self._downloader()
        downloader._ffmpeg_monitor = mock.Mock()
        downloader._remember_expected_duration({"duration": 123.5})
        self.assertEqual(downloader._expected_duration, 123.5)
        downloader._ffmpeg_monitor.set_expected_duration.assert_called_once_with(
            123.5
        )

    def test_falls_back_to_requested_formats(self):
        downloader = self._downloader()
        downloader._remember_expected_duration(
            {"requested_formats": [{"duration": 42}, {"duration": 99}]}
        )
        self.assertEqual(downloader._expected_duration, 42.0)

    def test_ignores_missing_or_invalid_duration(self):
        downloader = self._downloader()
        downloader._remember_expected_duration({"duration": None})
        downloader._remember_expected_duration({"duration": "n/a"})
        self.assertIsNone(downloader._expected_duration)


class DownloadOnceWiringTest(unittest.TestCase):
    def test_process_info_duration_reaches_the_monitor(self):
        class FakeBarManager:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc_info):
                return False

            def add_prebuilt_tasks(self, tasks) -> None:
                pass

            def handle_progress_line(self, payload) -> None:
                pass

        class FakeYoutubeDL:
            def __init__(self, options) -> None:
                self.options = options
                self.process_info = lambda info: None

            def __enter__(self):
                return self

            def __exit__(self, *exc_info):
                return False

            def extract_info(self, url, download=True):
                self.process_info({"duration": 321.0})
                return {"duration": 321.0}

        downloader = YTDLP_Downloader(
            "https://example.com/master.m3u8",
            output_path="/tmp/example.mkv",
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ffmpeg.log")
            with (
                mock.patch.dict(os.environ, {"ANDROID_ARGUMENT": "1"}),
                mock.patch.object(ytdlp_module, "ANDROID_FFMPEG_STDERR", path),
                mock.patch.object(ytdlp_module, "_reset_ffmpeg_stderr_log"),
                mock.patch.object(ytdlp_module, "_install_ffmpeg_stderr_capture"),
                mock.patch.object(
                    ytdlp_module, "DownloadBarManager", FakeBarManager
                ),
                mock.patch.object(ytdlp_module.yt_dlp, "YoutubeDL", FakeYoutubeDL),
                mock.patch.object(downloader, "_build_options", return_value={}),
            ):
                downloader._download_once()

        self.assertEqual(downloader._expected_duration, 321.0)


class ProgressHookTest(unittest.TestCase):
    def test_finished_stops_the_monitor(self):
        downloader = YTDLP_Downloader(
            "https://example.com/master.m3u8",
            output_path="/tmp/example.mkv",
        )
        downloader._ffmpeg_monitor = mock.Mock()
        bar = mock.Mock()

        downloader._progress_hook(bar, {"status": "finished"})

        downloader._ffmpeg_monitor.finish.assert_called_once_with()
        bar.handle_progress_line.assert_called_once()
        self.assertEqual(bar.handle_progress_line.call_args.args[0]["pct"], 100)


if __name__ == "__main__":
    unittest.main()
