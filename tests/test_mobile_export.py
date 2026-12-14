"""Tests for the Android shared-storage export (no device required)."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from StreamingCommunity.mobile import export


class ExportTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = self._tmp.name
        self.output = os.path.join(self.home, "Video")
        self.folder = os.path.join(self.output, "Movie", "Matrix")
        os.makedirs(self.folder)
        self.local = os.path.join(self.folder, "Matrix.mkv")
        with open(self.local, "wb") as handle:
            handle.write(b"0123456789")

        keys = (
            "STREAMINGCOMMUNITY_OUTPUT",
            "STREAMINGCOMMUNITY_HOME",
            "ANDROID_ARGUMENT",
            "ANDROID_PRIVATE",
        )
        self._saved = {key: os.environ.get(key) for key in keys}
        os.environ["STREAMINGCOMMUNITY_OUTPUT"] = self.output
        os.environ["STREAMINGCOMMUNITY_HOME"] = self.home
        os.environ.pop("ANDROID_ARGUMENT", None)
        os.environ.pop("ANDROID_PRIVATE", None)

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _go_android(self, sdk: int) -> None:
        os.environ["ANDROID_ARGUMENT"] = "/data"
        patcher = mock.patch.object(export, "_sdk_int", return_value=sdk)
        patcher.start()
        self.addCleanup(patcher.stop)


class PathMappingTest(ExportTestCase):
    def test_relative_path_inside_output(self):
        self.assertEqual(
            export._relative_output_path(self.local),
            os.path.join("Movie", "Matrix", "Matrix.mkv"),
        )

    def test_file_outside_output_is_ignored(self):
        outside = os.path.join(self.home, "elsewhere.mkv")
        self.assertIsNone(export._relative_output_path(outside))

    def test_public_folder_for_movies(self):
        self.assertEqual(
            export._public_dir(os.path.join("Movie", "Matrix"), "Matrix.mkv"),
            "Movies/StreamingCommunity/Movie/Matrix",
        )

    def test_public_folder_for_series(self):
        self.assertEqual(
            export._public_dir(os.path.join("Serie", "Show", "S01"), "S01E01.mkv"),
            "Movies/StreamingCommunity/Serie/Show/S01",
        )

    def test_audio_goes_to_music(self):
        self.assertEqual(
            export._public_dir("Music/Album", "track.m4a"),
            "Music/StreamingCommunity/Album",
        )

    def test_display_path_includes_filename(self):
        self.assertEqual(
            export._display_path(os.path.join("Movie", "Matrix"), "Matrix.mkv"),
            "Movies/StreamingCommunity/Movie/Matrix/Matrix.mkv",
        )

    def test_mime_types(self):
        self.assertEqual(export._mime_type("film.mkv"), "video/x-matroska")
        self.assertEqual(export._mime_type("FILM.MP4"), "video/mp4")
        self.assertEqual(export._mime_type("subs.srt"), "application/x-subrip")
        self.assertEqual(export._mime_type("notes.bin"), "application/octet-stream")

    def test_parent_segments_are_dropped(self):
        self.assertEqual(
            export._public_dir("Movie/../Matrix", "Matrix.mkv"),
            "Movies/StreamingCommunity/Movie/Matrix",
        )


class CopyTest(unittest.TestCase):
    def test_copy_uses_bounded_chunks(self):
        class Stream:
            def __init__(self):
                self.chunks = []

            def write(self, chunk):
                self.chunks.append(chunk)

        with tempfile.NamedTemporaryFile(delete=False) as handle:
            handle.write(b"abcdefghij")
            name = handle.name
        self.addCleanup(os.remove, name)

        stream = Stream()
        export._copy_to_stream(name, stream, chunk_size=4)
        self.assertEqual(stream.chunks, [b"abcd", b"efgh", b"ij"])

    def test_copy_reports_progress_and_can_be_cancelled(self):
        class Stream:
            def __init__(self):
                self.chunks = []

            def write(self, chunk):
                self.chunks.append(chunk)

        with tempfile.NamedTemporaryFile(delete=False) as handle:
            handle.write(b"abcdefghij")
            name = handle.name
        self.addCleanup(os.remove, name)

        seen = []
        stream = Stream()
        export._copy_to_stream(
            name,
            stream,
            chunk_size=4,
            progress=lambda done, total: seen.append((done, total)),
        )
        self.assertEqual(seen[0], (0, 10))
        self.assertEqual(seen[-1], (10, 10))
        self.assertTrue(all(total == 10 for _, total in seen))

        stream = Stream()
        calls = []

        def should_cancel():
            calls.append(True)
            return len(calls) > 1

        with self.assertRaises(export.ExportCancelled):
            export._copy_to_stream(
                name, stream, chunk_size=4, should_cancel=should_cancel
            )
        self.assertEqual(stream.chunks, [b"abcd"])


class PublishTest(ExportTestCase):
    def test_desktop_is_a_noop(self):
        self.assertIsNone(export.publish_download(self.local))
        self.assertTrue(os.path.exists(self.local))

    def test_legacy_publish_moves_the_file(self):
        self._go_android(sdk=24)
        public = os.path.join(self.home, "sdcard")
        with mock.patch.object(export, "_legacy_root", return_value=public):
            display = export.publish_download(self.local)

        target = os.path.join(
            public, "Movies", "StreamingCommunity", "Movie", "Matrix", "Matrix.mkv"
        )
        self.assertEqual(display, "Movies/StreamingCommunity/Movie/Matrix/Matrix.mkv")
        self.assertTrue(os.path.isfile(target))
        self.assertFalse(os.path.exists(self.local))

    def test_legacy_publish_reports_progress(self):
        self._go_android(sdk=24)
        public = os.path.join(self.home, "sdcard")
        seen = []
        with mock.patch.object(export, "_legacy_root", return_value=public):
            export.publish_download(
                self.local,
                progress=lambda done, total: seen.append((done, total)),
            )

        self.assertEqual(seen[0], (0, 10))
        self.assertEqual(seen[-1], (10, 10))

    def test_cancelled_legacy_publish_keeps_the_private_copy(self):
        self._go_android(sdk=24)
        public = os.path.join(self.home, "sdcard")

        with mock.patch.object(export, "_legacy_root", return_value=public):
            with self.assertRaises(export.ExportCancelled):
                export.publish_download(self.local, should_cancel=lambda: True)

        self.assertTrue(os.path.exists(self.local))
        target = os.path.join(
            public, "Movies", "StreamingCommunity", "Movie", "Matrix", "Matrix.mkv"
        )
        self.assertFalse(os.path.exists(target))

    def test_tree_publish_forwards_progress_and_cancel(self):
        self._go_android(sdk=29)

        def progress(done, total):
            return None

        def should_cancel():
            return False

        with mock.patch.object(
            export, "export_tree_uri", return_value="content://tree"
        ), mock.patch.object(
            export, "_publish_tree", return_value=[]
        ) as publish:
            export.publish_download(
                self.local, progress=progress, should_cancel=should_cancel
            )

        publish.assert_called_once_with(
            self.local,
            os.path.join("Movie", "Matrix"),
            "Matrix.mkv",
            "content://tree",
            progress=progress,
            should_cancel=should_cancel,
        )

    def test_finish_marker_is_removed_with_the_private_copy(self):
        marker = os.path.join(self.folder, "Matrix.complete")
        with open(marker, "w", encoding="utf-8") as handle:
            handle.write(self.local)

        self._go_android(sdk=24)
        public = os.path.join(self.home, "sdcard")
        with mock.patch.object(export, "_legacy_root", return_value=public):
            export.publish_download(self.local)

        self.assertFalse(os.path.exists(marker))
        self.assertFalse(os.path.exists(self.folder))

    def test_move_false_keeps_the_private_copy(self):
        self._go_android(sdk=24)
        public = os.path.join(self.home, "sdcard")
        with mock.patch.object(export, "_legacy_root", return_value=public):
            export.publish_download(self.local, move=False)

        self.assertTrue(os.path.exists(self.local))
        self.assertTrue(
            os.path.isfile(
                os.path.join(
                    public,
                    "Movies",
                    "StreamingCommunity",
                    "Movie",
                    "Matrix",
                    "Matrix.mkv",
                )
            )
        )

    def test_failed_export_keeps_the_private_copy(self):
        self._go_android(sdk=24)
        with mock.patch.object(export, "_publish_legacy", side_effect=OSError("boom")):
            self.assertIsNone(export.publish_download(self.local))

        self.assertTrue(os.path.exists(self.local))

    def test_sidecars_are_published_and_removed(self):
        sidecar = os.path.join(self.folder, "Matrix.srt")
        with open(sidecar, "w", encoding="utf-8") as handle:
            handle.write("1\n00:00:00,000 --> 00:00:01,000\nHi\n")

        self._go_android(sdk=24)
        public = os.path.join(self.home, "sdcard")
        with mock.patch.object(export, "_legacy_root", return_value=public):
            export.publish_download(self.local)

        self.assertTrue(
            os.path.isfile(
                os.path.join(
                    public,
                    "Movies",
                    "StreamingCommunity",
                    "Movie",
                    "Matrix",
                    "Matrix.srt",
                )
            )
        )
        self.assertFalse(os.path.exists(sidecar))

    def test_failed_sidecar_is_kept_in_private_storage(self):
        sidecar = os.path.join(self.folder, "Matrix.srt")
        with open(sidecar, "w", encoding="utf-8") as handle:
            handle.write("1\n")

        self._go_android(sdk=24)
        public = os.path.join(self.home, "sdcard")
        real_copy = __import__("shutil").copy2

        def flaky(source, destination):
            if str(source).endswith(".srt"):
                raise OSError("no space")
            return real_copy(source, destination)

        with mock.patch.object(export, "_legacy_root", return_value=public), mock.patch.object(
            export.shutil, "copy2", side_effect=flaky
        ):
            export.publish_download(self.local)

        self.assertFalse(os.path.exists(self.local))
        self.assertTrue(os.path.exists(sidecar))

    def test_mediastore_is_used_on_android_10(self):
        self._go_android(sdk=29)
        with mock.patch.object(export, "_publish_mediastore") as publish, mock.patch.object(
            export, "_publish_sidecars", return_value=[]
        ) as sidecars:
            display = export.publish_download(self.local)

        publish.assert_called_once()
        sidecars.assert_called_once()
        self.assertEqual(display, "Movies/StreamingCommunity/Movie/Matrix/Matrix.mkv")
        self.assertFalse(os.path.exists(self.local))


if __name__ == "__main__":
    unittest.main()
