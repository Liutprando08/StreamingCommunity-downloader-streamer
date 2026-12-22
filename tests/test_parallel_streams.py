"""Video and audio tracks must be fetched at the same time."""

from __future__ import annotations

import os
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from StreamingCommunity.core.downloader import ytdlp as ytdlp_module
from StreamingCommunity.core.downloader.ytdlp import (
    YTDLP_Downloader,
    _ParallelFormatsFD,
    _parallel_formats_selector,
)
from StreamingCommunity.source.Manual.downloader import (
    downloader as manual_downloader_module,
)
from StreamingCommunity.source.Manual.downloader.downloader import Downloader
from StreamingCommunity.source.Manual.utils.object import Stream


class _FakeBarManager:
    def __init__(self, *args, **kwargs):
        self.progress = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def add_prebuilt_tasks(self, tasks):
        pass

    def handle_progress_line(self, data):
        pass

    def finish_all_tasks(self):
        pass


class TestManualDownloaderParallelism(unittest.TestCase):
    def _stream(self, stream_type):
        stream = Stream(stream_type)
        stream.resolution = "1080p"
        stream.language = "ita" if stream_type == "audio" else "und"
        return stream

    def test_video_and_audio_start_together(self):
        downloader = object.__new__(Downloader)
        video = self._stream("video")
        audio = self._stream("audio")
        subtitle = self._stream("subtitle")
        downloader.selected_streams = [video, subtitle, audio]
        downloader.downloaded_results = []
        downloader.encrypted_files = []
        downloader.download_id = None
        downloader.logger = mock.Mock()

        barrier = threading.Barrier(2)
        calls = []
        calls_lock = threading.Lock()

        class _Orchestrator:
            def download_stream(self, stream, bar_mgr=None):
                with calls_lock:
                    calls.append(stream.type)
                if stream.type in ("video", "audio"):
                    # If the tracks were sequential, the first one would time
                    # out waiting for the second to start.
                    barrier.wait(timeout=3)
                return f"/tmp/{stream.type}.mp4"

        downloader.stream_orchestrator = _Orchestrator()

        with mock.patch.object(
            manual_downloader_module, "DownloadBarManager", _FakeBarManager
        ):
            self.assertTrue(downloader.download())

        self.assertEqual(calls[0], "subtitle")
        self.assertEqual(
            [stream.type for _, stream in downloader.downloaded_results],
            ["subtitle", "video", "audio"],
        )


class TestYtdlpParallelFormats(unittest.TestCase):
    def test_formats_are_downloaded_concurrently(self):
        parsed = threading.Barrier(2)
        downloaded = {}

        class _FakeDownloader:
            instances = []

            def __init__(self, ydl, params):
                self.hooks = []
                type(self).instances.append(self)

            def add_progress_hook(self, hook):
                self.hooks.append(hook)

            def download(self, target, info):
                parsed.wait(timeout=3)
                downloaded[info["format_id"]] = info
                return True, True

        fd = object.__new__(_ParallelFormatsFD)
        fd.ydl = object()
        fd.params = {}
        fd._progress_hooks = []
        fd.report_progress = lambda *args, **kwargs: None

        formats = [
            {
                "format_id": "video",
                "url": "https://example/video.m3u8",
                "protocol": "m3u8_native",
                "filepath": "/tmp/video.mp4",
            },
            {
                "format_id": "audio",
                "url": "https://example/audio.m3u8",
                "protocol": "m3u8_native",
                "filepath": "/tmp/audio.m4a",
            },
        ]
        info = {
            "requested_formats": formats,
            "protocol": "m3u8_native+m3u8_native",
            "url": "https://example/video.m3u8\nhttps://example/audio.m3u8",
            "ext": "mkv",
        }

        with tempfile.TemporaryDirectory() as tmp:
            info["requested_formats"] = [
                {**fmt, "filepath": os.path.join(tmp, name)}
                for fmt, name in zip(formats, ("video.mp4", "audio.m4a"))
            ]
            with mock.patch.object(
                ytdlp_module,
                "_ytdlp_get_suitable_downloader",
                return_value=_FakeDownloader,
            ):
                self.assertTrue(fd.real_download("out.mkv", info))

        self.assertEqual(set(downloaded), {"video", "audio"})
        for info_dict in downloaded.values():
            self.assertNotIn("requested_formats", info_dict)

    def test_selector_prefers_parallel_downloader_for_multiple_formats(self):
        class _Sequential:
            pass

        selector = _parallel_formats_selector(lambda *a, **k: None)
        result = selector(
            {
                "protocol": "https+https",
                "requested_formats": [{}, {}],
            }
        )
        self.assertIs(result, _ParallelFormatsFD)

        original = _Sequential()
        selector = _parallel_formats_selector(lambda *a, **k: original)
        self.assertIs(
            selector(
                {"protocol": "m3u8_native", "requested_formats": [{}]}
            ),
            original,
        )

    def test_progress_hook_uses_audio_task_for_audio_format(self):
        downloader = YTDLP_Downloader(
            "https://example/master.m3u8", output_path="/tmp/example.mkv"
        )
        bar = mock.Mock()

        downloader._progress_hook(
            bar,
            {
                "status": "downloading",
                "downloaded_bytes": 50,
                "total_bytes": 100,
                "info_dict": {"vcodec": "none", "acodec": "mp4a.40.2"},
            },
        )

        payload = bar.handle_progress_line.call_args.args[0]
        self.assertEqual(payload["task_key"], "audio")
        self.assertEqual(payload["label"], "Audio")


if __name__ == "__main__":
    unittest.main()
