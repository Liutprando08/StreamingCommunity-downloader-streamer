"""Cancellation tests for the yt-dlp engine (Android external ffmpeg)."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from yt_dlp.utils import DownloadError

from StreamingCommunity.core.downloader import ytdlp as ytdlp_module
from StreamingCommunity.core.downloader.ytdlp import (
    YTDLP_Downloader,
    _register_ffmpeg_process,
)


class RegisterProcessTest(unittest.TestCase):
    def test_registers_child_process_for_the_current_download(self):
        process = mock.Mock()
        with mock.patch.object(
            ytdlp_module, "context_tracker", mock.Mock(download_id="dl-1")
        ), mock.patch.object(ytdlp_module, "download_tracker") as tracker:
            tracker.is_stopped.return_value = False
            _register_ffmpeg_process(process)

        tracker.register_process.assert_called_once_with("dl-1", process)
        process.terminate.assert_not_called()

    def test_terminates_immediately_when_stop_was_already_requested(self):
        process = mock.Mock()
        with mock.patch.object(
            ytdlp_module, "context_tracker", mock.Mock(download_id="dl-2")
        ), mock.patch.object(ytdlp_module, "download_tracker") as tracker:
            tracker.is_stopped.return_value = True
            _register_ffmpeg_process(process)

        process.terminate.assert_called_once_with()

    def test_ignores_processes_without_a_download_id(self):
        process = mock.Mock()
        with mock.patch.object(
            ytdlp_module, "context_tracker", mock.Mock(download_id="")
        ), mock.patch.object(ytdlp_module, "download_tracker") as tracker:
            _register_ffmpeg_process(process)

        tracker.register_process.assert_not_called()


class StartCancellationTest(unittest.TestCase):
    def _downloader(self, tmp: str, **kwargs) -> YTDLP_Downloader:
        return YTDLP_Downloader(
            "https://example.com/master.m3u8",
            output_path=os.path.join(tmp, "out.mkv"),
            download_id="dl-test",
            **kwargs,
        )

    def test_cancelled_download_error_is_not_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            resolver = mock.Mock(return_value="https://example.com/fresh.m3u8")
            downloader = self._downloader(tmp, playlist_resolver=resolver)
            state = {"stopped": False}

            def fail():
                # The stop request arrives while ffmpeg is running, after the
                # loop's initial check.
                state["stopped"] = True
                raise DownloadError("ffmpeg exited with code 143")

            with (
                mock.patch.object(downloader, "_download_once", side_effect=fail) as download_once,
                mock.patch.object(
                    ytdlp_module.download_tracker,
                    "is_stopped",
                    side_effect=lambda *_: state["stopped"],
                ),
                mock.patch.object(downloader, "_complete") as complete,
            ):
                result = downloader.start()

        self.assertEqual(result, (None, True))
        self.assertEqual(download_once.call_count, 1)
        complete.assert_called_once_with(False, "cancelled")
        resolver.assert_not_called()

    def test_cancelled_postprocessing_error_is_reported_as_cancelled(self):
        with tempfile.TemporaryDirectory() as tmp:
            downloader = self._downloader(tmp)

            with (
                mock.patch.object(
                    downloader, "_download_once", side_effect=RuntimeError("merge")
                ),
                mock.patch.object(
                    ytdlp_module.download_tracker, "is_stopped", return_value=True
                ),
                mock.patch.object(downloader, "_complete") as complete,
            ):
                result = downloader.start()

        self.assertEqual(result, (None, True))
        complete.assert_called_once_with(False, "cancelled")

    def test_stop_before_start_skips_the_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            downloader = self._downloader(tmp)

            with (
                mock.patch.object(downloader, "_download_once") as download_once,
                mock.patch.object(
                    ytdlp_module.download_tracker, "is_stopped", return_value=True
                ),
                mock.patch.object(downloader, "_complete") as complete,
            ):
                result = downloader.start()

        self.assertEqual(result, (None, True))
        download_once.assert_not_called()
        complete.assert_called_once_with(False, "cancelled")

    def test_non_cancelled_error_still_refreshes_the_playlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            resolver = mock.Mock(return_value="https://example.com/fresh.m3u8")
            downloader = self._downloader(tmp, playlist_resolver=resolver)
            final = os.path.join(tmp, "out.mkv")

            with (
                mock.patch.object(
                    downloader,
                    "_download_once",
                    side_effect=[DownloadError("expired"), None],
                ) as download_once,
                mock.patch.object(
                    ytdlp_module.download_tracker, "is_stopped", return_value=False
                ),
                mock.patch.object(downloader, "_find_output", return_value=final),
                mock.patch.object(downloader, "_apply_subtitles"),
                mock.patch.object(downloader, "_print_summary"),
                mock.patch.object(downloader, "_complete") as complete,
            ):
                result = downloader.start()

        self.assertEqual(result, (final, False))
        self.assertEqual(download_once.call_count, 2)
        resolver.assert_called_once_with()
        complete.assert_called_once_with(True, None, final)


if __name__ == "__main__":
    unittest.main()
