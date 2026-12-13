# Android: yt-dlp delegates AES-128 HLS to the bundled ffmpeg, whose stderr is
# not connected to logcat (a child inherits the raw fd, not Python's stream).
# The downloader therefore mirrors that stderr into a file and prints its tail
# when a download fails.  These tests cover the capture and the reporting.

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock

from StreamingCommunity.core.downloader import ytdlp as ytdlp_module
from StreamingCommunity.core.downloader.ytdlp import YTDLP_Downloader


class FFmpegStderrDumpTest(unittest.TestCase):
    def test_missing_file_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "missing.log")
            with mock.patch.object(
                ytdlp_module, "ANDROID_FFMPEG_STDERR", missing
            ), mock.patch("builtins.print") as printed:
                ytdlp_module._dump_ffmpeg_stderr()
            printed.assert_not_called()

    def test_prints_only_the_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ffmpeg.log")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("\n".join(f"line{index}" for index in range(60)))
            with mock.patch.object(
                ytdlp_module, "ANDROID_FFMPEG_STDERR", path
            ), mock.patch("builtins.print") as printed:
                ytdlp_module._dump_ffmpeg_stderr(limit=5)

        self.assertEqual(
            [call.args[0] for call in printed.call_args_list],
            [f"[ffmpeg] line{index}" for index in range(55, 60)],
        )


class FailedDownloadCleanupTest(unittest.TestCase):
    def _downloader(self, directory):
        return YTDLP_Downloader(
            "https://example.com/master.m3u8",
            output_path=os.path.join(directory, "Movie.mkv"),
        )

    def test_android_failure_removes_partial_and_intermediate_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            downloader = self._downloader(tmp)
            leftovers = [
                "Movie.mkv",
                "Movie.mkv.part",
                "Movie.mkv.ytdl",
                "Movie.f137.mp4",
                "Movie.f140.m4a",
                "Movie.it.srt",
            ]
            for name in leftovers:
                with open(os.path.join(tmp, name), "wb"):
                    pass
            with open(os.path.join(tmp, "Movie - Trailer.mkv"), "wb"):
                pass
            with open(os.path.join(tmp, "Other.mkv"), "wb"):
                pass

            with mock.patch.dict(
                os.environ, {"ANDROID_ARGUMENT": "1"}, clear=False
            ):
                downloader._clean_failed_download()

            self.assertEqual(
                set(os.listdir(tmp)),
                {"Movie - Trailer.mkv", "Other.mkv"},
            )

    def test_desktop_failure_keeps_files_for_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            downloader = self._downloader(tmp)
            part = os.path.join(tmp, "Movie.mkv.part")
            with open(part, "wb"):
                pass

            environment = dict(os.environ)
            environment.pop("ANDROID_ARGUMENT", None)
            with mock.patch.dict(os.environ, environment, clear=True):
                downloader._clean_failed_download()

            self.assertTrue(os.path.exists(part))


class CompletedMarkerTest(unittest.TestCase):
    """Android writes files in place; a marker tells complete from partial."""

    def _downloader(self, directory: str, android: bool = True):
        environment = dict(os.environ)
        environment.pop("ANDROID_ARGUMENT", None)
        if android:
            environment["ANDROID_ARGUMENT"] = "1"
        with mock.patch.dict(os.environ, environment, clear=True):
            return YTDLP_Downloader(
                "https://example.com/master.m3u8",
                output_path=os.path.join(directory, "Movie.mkv"),
            )

    def test_android_does_not_trust_a_file_without_the_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "Movie.mkv"), "wb"):
                pass
            self.assertFalse(self._downloader(tmp).file_already_exists)

            downloader = self._downloader(tmp)
            downloader._mark_complete(downloader.output_path)
            self.assertTrue(self._downloader(tmp).file_already_exists)

    def test_desktop_still_skips_existing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "Movie.mkv"), "wb"):
                pass
            self.assertTrue(
                self._downloader(tmp, android=False).file_already_exists
            )

    def test_stale_partial_is_removed_before_a_new_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            downloader = self._downloader(tmp)
            for name in ("Movie.mkv", "Movie.mkv.part", "Movie.mkv.ytdl"):
                with open(os.path.join(tmp, name), "wb"):
                    pass
            other = os.path.join(tmp, "Other.mkv")
            with open(other, "wb"):
                pass

            downloader._remove_stale_output()

            self.assertEqual(set(os.listdir(tmp)), {"Other.mkv"})
            self.assertTrue(os.path.exists(other))

    def test_marker_alone_is_not_reported_as_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            downloader = self._downloader(tmp)
            downloader._mark_complete(downloader.output_path)

            self.assertIsNone(downloader._find_output())

    def test_failed_cleanup_removes_the_marker_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            downloader = self._downloader(tmp)
            with open(downloader.output_path, "wb"):
                pass
            downloader._mark_complete(downloader.output_path)

            with mock.patch.dict(
                os.environ, {"ANDROID_ARGUMENT": "1"}, clear=False
            ):
                downloader._clean_failed_download()

            self.assertEqual(os.listdir(tmp), [])


class FFmpegLogLevelTest(unittest.TestCase):
    def _options(
        self,
        android: bool,
        is_hls: bool = True,
        thread_count: int = 1,
        prefer_native: bool = True,
    ) -> dict:
        downloader = YTDLP_Downloader(
            "https://example.com/master.m3u8",
            output_path="/tmp/example.mkv",
            is_hls=is_hls,
        )
        downloader._prefer_native_hls = prefer_native
        environment = {"ANDROID_ARGUMENT": "1"} if android else {}
        with mock.patch.dict(os.environ, environment, clear=False), mock.patch.object(
            ytdlp_module, "_cfg", return_value=""
        ), mock.patch.object(
            ytdlp_module, "_cfg_int", return_value=thread_count
        ), mock.patch.object(
            ytdlp_module, "_cfg_bool", return_value=False
        ), mock.patch.object(
            ytdlp_module, "_ffmpeg_path", return_value=None
        ):
            if not android:
                os.environ.pop("ANDROID_ARGUMENT", None)
            return downloader._build_options(mock.Mock())

    def test_android_prefers_native_hls(self):
        options = self._options(android=True)
        self.assertTrue(options["hls_prefer_native"])

    def test_native_hls_is_dropped_after_fallback(self):
        options = self._options(android=True, prefer_native=False)
        self.assertNotIn("hls_prefer_native", options)

    def test_progressive_input_does_not_force_native_hls(self):
        options = self._options(android=True, is_hls=False)
        self.assertNotIn("hls_prefer_native", options)

    def test_android_fragment_workers_follow_thread_count(self):
        options = self._options(android=True, thread_count=8)
        self.assertEqual(options["concurrent_fragment_downloads"], 8)

    def test_android_fragment_workers_have_a_floor_and_cap(self):
        self.assertEqual(
            self._options(android=True, thread_count=1)[
                "concurrent_fragment_downloads"
            ],
            1,
        )
        self.assertEqual(
            self._options(android=True, thread_count=64)[
                "concurrent_fragment_downloads"
            ],
            16,
        )

    def test_android_leaves_ffmpeg_logging_enabled(self):
        # ``quiet`` becomes ``-loglevel quiet`` for ffmpeg, which would hide the
        # reason behind "ffmpeg exited with code 183".
        options = self._options(android=True)
        self.assertFalse(options["quiet"])
        self.assertTrue(options["verbose"])

    def test_desktop_keeps_ffmpeg_quiet(self):
        self.assertTrue(self._options(android=False)["quiet"])

    def test_android_hls_disables_extension_picky(self):
        # ffmpeg 7.1 rejects ".html" HLS segments with AVERROR_INVALIDDATA.
        options = self._options(android=True)
        args = options["external_downloader_args"]
        self.assertEqual(args["ffmpeg_i"], ["-extension_picky", "0"])
        self.assertEqual(args["ffmpeg_i1"], ["-extension_picky", "0"])

    def test_android_progressive_input_stays_untouched(self):
        options = self._options(android=True, is_hls=False)
        self.assertNotIn("external_downloader_args", options)

    def test_desktop_hls_does_not_override_ffmpeg_options(self):
        self.assertNotIn("external_downloader_args", self._options(android=False))


class FFmpegStderrCaptureTest(unittest.TestCase):
    def test_child_stderr_lands_in_the_log(self):
        from yt_dlp.downloader import external

        original = external.Popen
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ffmpeg.log")
            with mock.patch.object(ytdlp_module, "ANDROID_FFMPEG_STDERR", path):
                ytdlp_module._install_ffmpeg_stderr_capture()
                try:
                    proc = external.Popen(
                        [
                            sys.executable,
                            "-c",
                            "import sys; sys.stderr.write('invalid data\\n')",
                        ]
                    )
                    proc.wait()
                finally:
                    external.Popen = original

            with open(path, encoding="utf-8") as handle:
                self.assertIn("invalid data", handle.read())

    def test_install_is_idempotent(self):
        from yt_dlp.downloader import external

        original = external.Popen
        try:
            ytdlp_module._install_ffmpeg_stderr_capture()
            installed = external.Popen
            ytdlp_module._install_ffmpeg_stderr_capture()
            self.assertIs(external.Popen, installed)
        finally:
            external.Popen = original


if __name__ == "__main__":
    unittest.main()
