"""Tests for the user-selected export directory (SAF), no device required."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from StreamingCommunity.mobile import export, saf


class SafHelpersTest(unittest.TestCase):
    def test_sanitize_replaces_path_separators(self):
        self.assertEqual(saf.sanitize_name("Movie/Name"), "Movie_Name")
        self.assertEqual(saf.sanitize_name("back\\slash"), "back_slash")
        self.assertEqual(saf.sanitize_name("  "), "Untitled")

    def test_split_parts_drops_empty_and_parent_segments(self):
        self.assertEqual(
            saf.split_parts("Movie/../Matrix//S01"),
            ["Movie", "Matrix", "S01"],
        )
        self.assertEqual(saf.split_parts(""), [])


class FakeConfig:
    def __init__(self):
        self.values = {}
        self.saved = 0

    def get(self, section, key, data_type=str, default=None):
        return self.values.get(key, default)

    def set_key(self, section, key, value):
        self.values[key] = value


class FakeManager:
    def __init__(self):
        self.config = FakeConfig()

    def save_config(self):
        self.config.saved += 1


class DestinationPersistenceTest(unittest.TestCase):
    def test_set_and_clear_round_trip(self):
        manager = FakeManager()
        with mock.patch.object(saf, "_config_manager", return_value=manager), mock.patch.object(
            saf, "is_android", return_value=False
        ):
            saf.set_destination("content://tree/x", "SD Card")
            self.assertEqual(saf.saved_uri(), "content://tree/x")
            self.assertEqual(saf.saved_label(), "SD Card")
            self.assertEqual(manager.config.saved, 1)

            saf.clear_destination()
            self.assertEqual(saf.saved_uri(), "")
            self.assertEqual(manager.config.saved, 2)

    def test_label_falls_back_to_uri(self):
        manager = FakeManager()
        manager.config.values["export_tree_uri"] = "content://tree/x"
        with mock.patch.object(saf, "_config_manager", return_value=manager):
            self.assertEqual(saf.saved_label(), "content://tree/x")


class TreeExportTest(unittest.TestCase):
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

    def _android(self):
        os.environ["ANDROID_ARGUMENT"] = "/data"

    def test_tree_display_path_uses_selected_folder(self):
        with mock.patch.object(
            export, "export_tree_label", return_value="SD Card"
        ):
            self.assertEqual(
                export._tree_display_path(os.path.join("Movie", "Matrix"), "Matrix.mkv"),
                "SD Card/Movie/Matrix/Matrix.mkv",
            )

    def test_selected_tree_is_used_and_private_copy_removed(self):
        self._android()
        published = mock.Mock(return_value=[])
        with mock.patch.object(
            export, "export_tree_uri", return_value="content://tree/x"
        ), mock.patch.object(
            export, "export_tree_label", return_value="SD Card"
        ), mock.patch.object(
            export, "_publish_tree", published
        ), mock.patch.object(
            export, "_publish_mediastore"
        ) as mediastore:
            display = export.publish_download(self.local)

        published.assert_called_once()
        mediastore.assert_not_called()
        self.assertEqual(display, "SD Card/Movie/Matrix/Matrix.mkv")
        self.assertFalse(os.path.exists(self.local))

    def test_tree_move_false_keeps_private_copy(self):
        self._android()
        with mock.patch.object(
            export, "export_tree_uri", return_value="content://tree/x"
        ), mock.patch.object(
            export, "export_tree_label", return_value="SD Card"
        ), mock.patch.object(
            export, "_publish_tree", return_value=[]
        ):
            export.publish_download(self.local, move=False)

        self.assertTrue(os.path.exists(self.local))

    def test_tree_failure_falls_back_to_mediastore(self):
        self._android()
        with mock.patch.object(
            export, "export_tree_uri", return_value="content://tree/x"
        ), mock.patch.object(
            export, "_publish_tree", side_effect=RuntimeError("revoked")
        ), mock.patch.object(
            export, "_sdk_int", return_value=29
        ), mock.patch.object(
            export, "_publish_mediastore"
        ) as mediastore, mock.patch.object(
            export, "_publish_sidecars", return_value=[]
        ):
            display = export.publish_download(self.local)

        mediastore.assert_called_once()
        self.assertEqual(display, "Movies/StreamingCommunity/Movie/Matrix/Matrix.mkv")

    def test_tree_publishes_sidecars(self):
        sidecar = os.path.join(self.folder, "Matrix.srt")
        with open(sidecar, "w", encoding="utf-8") as handle:
            handle.write("1\n")

        calls = []
        with mock.patch.object(
            saf,
            "copy_into_tree",
            side_effect=lambda *args, **kwargs: calls.append(args),
        ):
            published = export._publish_tree(
                self.local, "Movie/Matrix", "Matrix.mkv", "content://tree/x"
            )

        self.assertEqual([os.path.basename(path) for path in published], ["Matrix.srt"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], "content://tree/x")
        self.assertEqual(calls[0][1], "Movie/Matrix")

    def test_failed_sidecar_is_not_reported(self):
        sidecar = os.path.join(self.folder, "Matrix.srt")
        with open(sidecar, "w", encoding="utf-8") as handle:
            handle.write("1\n")

        def flaky(
            tree_uri, rel_dir, local_path, name=None, progress=None, should_cancel=None
        ):
            if str(local_path).endswith(".srt"):
                raise OSError("no space")

        with mock.patch.object(saf, "copy_into_tree", side_effect=flaky):
            published = export._publish_tree(
                self.local, "Movie/Matrix", "Matrix.mkv", "content://tree/x"
            )

        self.assertEqual(published, [])

    def test_no_tree_uses_mediastore(self):
        self._android()
        with mock.patch.object(
            export, "export_tree_uri", return_value=""
        ), mock.patch.object(
            export, "_sdk_int", return_value=29
        ), mock.patch.object(
            export, "_publish_mediastore"
        ) as mediastore, mock.patch.object(
            export, "_publish_sidecars", return_value=[]
        ), mock.patch.object(
            export, "_publish_tree"
        ) as tree:
            export.publish_download(self.local)

        tree.assert_not_called()
        mediastore.assert_called_once()


if __name__ == "__main__":
    unittest.main()
