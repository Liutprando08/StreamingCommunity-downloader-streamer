"""Tests for the Android/mobile headless layer (no network required)."""

from __future__ import annotations

import importlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from StreamingCommunity.mobile import bootstrap

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestBootstrap(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self._saved = {
            key: os.environ.get(key)
            for key in (
                bootstrap.HOME_ENV,
                bootstrap.OUTPUT_ENV,
                bootstrap.ZLIB_CONFIG_ENV,
                *bootstrap.tls.CA_ENV_VARS,
                "HOME",
            )
        }

    def tearDown(self):
        os.chdir(self._cwd)
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_prepare_creates_home_and_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = bootstrap.prepare(tmp)

            self.assertEqual(paths["home"], os.path.abspath(tmp))
            self.assertEqual(paths["output"], os.path.join(os.path.abspath(tmp), "Video"))
            self.assertTrue(os.path.isdir(paths["output"]))
            self.assertTrue(os.path.isdir(paths["conf"]))
            self.assertEqual(os.environ[bootstrap.HOME_ENV], paths["home"])
            self.assertEqual(os.environ[bootstrap.OUTPUT_ENV], paths["output"])
            self.assertEqual(os.getcwd(), paths["home"])

    def test_prepare_honours_explicit_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "custom")
            paths = bootstrap.prepare(tmp, output_root=output)
            self.assertEqual(paths["output"], os.path.abspath(output))
            self.assertTrue(os.path.isdir(output))

    def test_prepare_sets_writable_zlibrary_config_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = bootstrap.prepare(tmp)
            expected = os.path.join(os.path.abspath(tmp), ".config", "zlib")
            self.assertEqual(paths["zlib_config"], expected)
            self.assertEqual(os.environ[bootstrap.ZLIB_CONFIG_ENV], expected)
            self.assertTrue(os.path.isdir(expected))
            self.assertEqual(os.stat(expected).st_mode & 0o777, 0o700)

    def test_prepare_force_sets_readable_ca_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            for variable in bootstrap.tls.CA_ENV_VARS:
                os.environ[variable] = "/stale/missing-ca.pem"

            paths = bootstrap.prepare(tmp)

            diagnostics = paths["tls"]
            self.assertTrue(diagnostics["readable"])
            self.assertGreater(diagnostics["certificates"], 0)
            ca_bundle = diagnostics["ca_bundle"]
            self.assertTrue(os.path.isfile(ca_bundle))
            for variable in bootstrap.tls.CA_ENV_VARS:
                self.assertEqual(os.environ[variable], ca_bundle)
            self.assertEqual(
                diagnostics["env"],
                {variable: ca_bundle for variable in bootstrap.tls.CA_ENV_VARS},
            )

    def test_prepare_points_android_home_at_app_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved_android = os.environ.get("ANDROID_ARGUMENT")
            os.environ["ANDROID_ARGUMENT"] = "/data"
            try:
                paths = bootstrap.prepare(tmp)
            finally:
                if saved_android is None:
                    os.environ.pop("ANDROID_ARGUMENT", None)
                else:
                    os.environ["ANDROID_ARGUMENT"] = saved_android
            self.assertEqual(os.environ["HOME"], paths["home"])
            self.assertEqual(os.environ[bootstrap.ZLIB_CONFIG_ENV], paths["zlib_config"])

    def test_android_detection(self):
        saved = os.environ.get("ANDROID_ARGUMENT")
        os.environ["ANDROID_ARGUMENT"] = "/data"
        try:
            self.assertTrue(bootstrap.is_android())
        finally:
            if saved is None:
                os.environ.pop("ANDROID_ARGUMENT", None)
            else:
                os.environ["ANDROID_ARGUMENT"] = saved


class TestMobileApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Point the config at the repository copy so no download is attempted.
        os.environ[bootstrap.HOME_ENV] = str(REPO_ROOT)
        os.environ[bootstrap.OUTPUT_ENV] = str(REPO_ROOT / "Video")
        from StreamingCommunity.mobile import api

        cls.api = api

    @classmethod
    def tearDownClass(cls):
        os.environ.pop(bootstrap.HOME_ENV, None)
        os.environ.pop(bootstrap.OUTPUT_ENV, None)

    def test_supported_services(self):
        services = {item["id"]: item for item in self.api.list_services()}
        self.assertEqual(
            set(services),
            {
                "streamingcommunity",
                "altadefinizione",
                "animeunity",
                "animeworld",
                "mangaworld",
                "zlibrary",
            },
        )
        self.assertEqual(services["mangaworld"]["category"], "Manga")
        self.assertEqual(services["mangaworld"]["seasons"], "Volumi")
        self.assertEqual(services["mangaworld"]["episodes"], "Capitoli")
        self.assertEqual(services["zlibrary"]["category"], "Books")
        self.assertFalse(services["zlibrary"]["supports_seasons"])
        self.assertFalse(services["zlibrary"]["requires_login"])

    def test_entry_roundtrip(self):
        payload = {
            "id": 1,
            "name": "Example",
            "type": "tv",
            "year": "2024",
            "url": "https://example.test/titles/1-example",
            "imdb_id": "tt1234567",
            "slug": "example",
            "desc": "A description",
            "score": "8.0",
        }
        entry = self.api._entry_from_payload(payload)
        self.assertEqual(entry.name, "Example")
        self.assertEqual(entry.type, "tv")
        self.assertEqual(self.api._entry_payload(entry), payload)

    def test_book_roundtrip_preserves_anonymous_download_url(self):
        payload = {
            "id": "42:hash",
            "name": "A Book",
            "type": "book",
            "url": "https://example.test/book/42/hash",
            "imdb_id": "",
            "slug": "",
            "year": "1965",
            "desc": "",
            "score": "",
            "authors": "Frank Herbert",
            "extension": "EPUB",
            "_download_url": "https://article.sk/dl/token123",
            "series": False,
            "category": "Books",
        }
        entry = self.api._entry_from_payload(payload)
        self.assertEqual(entry._download_url, payload["_download_url"])
        roundtrip = self.api._entry_payload(entry)
        self.assertEqual(roundtrip["_download_url"], payload["_download_url"])
        self.assertEqual(
            self.api._entry_from_payload(roundtrip)._download_url,
            payload["_download_url"],
        )

    def test_unknown_service_raises(self):
        with self.assertRaises(self.api.MobileError):
            self.api._provider("not-a-service")

    def test_empty_search_returns_empty(self):
        self.assertEqual(self.api.search("streamingcommunity", "   "), [])

    def test_episode_download_uses_service_downloader(self):
        """Regression: the service packages must export download_episode.

        ``api.download`` resolves the downloader through the service module
        (``module.download_episode``), so a missing re-export made every
        episode download fail with AttributeError while films kept working.
        """
        context = mock.Mock()
        context.download_errors = []
        payload = {
            "id": 1,
            "name": "Example Show",
            "type": "tv",
            "url": "https://example.test/titles/1-example",
            "imdb_id": "tt1234567",
        }

        for service in (
            "streamingcommunity",
            "altadefinizione",
            "animeunity",
            "animeworld",
        ):
            with self.subTest(service=service):
                scraper = mock.Mock()
                scraper.seasons_manager.seasons = []
                scraper.getEpisodeSeasons.return_value = ["episode-1", "episode-2"]
                tracker = mock.Mock()
                downloader = importlib.import_module(
                    f"StreamingCommunity.services.{service}.downloader"
                )
                with (
                    mock.patch.object(
                        downloader,
                        "download_episode",
                        return_value=(None, False),
                    ) as download_episode,
                    mock.patch.object(self.api, "_scraper", return_value=scraper),
                    mock.patch.object(self.api, "download_tracker", tracker),
                    mock.patch.object(self.api, "context_tracker", context),
                ):
                    result = self.api.download(
                        service,
                        payload,
                        season=2,
                        episode=2,
                        download_id="test-download",
                    )

                scraper.getNumberSeason.assert_called_once()
                scraper.getEpisodeSeasons.assert_called_once_with(2)
                download_episode.assert_called_once_with(
                    "episode-2", 2, 2, scraper
                )
                self.assertFalse(result["success"])
                tracker.start_download.assert_called_once()

    def test_atomic_book_details_skip_network(self):
        payload = {
            "id": "42:hash",
            "name": "A Book",
            "type": "book",
            "url": "https://example.test/book/42",
            "series": False,
            "category": "Books",
        }
        self.assertEqual(
            self.api.get_details("zlibrary", payload),
            {"type": "atomic", "name": "A Book", "seasons": []},
        )

    def test_manga_details_return_volumes_and_chapters(self):
        from StreamingCommunity.services._base.object import Episode, Season

        scraper = mock.Mock()
        scraper.get_volumes.return_value = [Season(number=1, name="Volume 1")]
        scraper.get_chapters_in_volume.return_value = [
            Episode(number=1, name="Capitolo 1"),
            Episode(number=2, name="Capitolo 2"),
        ]
        payload = {
            "id": 7,
            "name": "A Manga",
            "type": "manga",
            "url": "https://example.test/manga/7",
            "series": True,
            "category": "Manga",
        }
        with mock.patch.object(self.api, "_scraper", return_value=scraper):
            details = self.api.get_details("mangaworld", payload)

        self.assertEqual(details["type"], "series")
        self.assertEqual(len(details["seasons"]), 1)
        self.assertEqual(
            [ep["name"] for ep in details["seasons"][0]["episodes"]],
            ["Capitolo 1", "Capitolo 2"],
        )

    def test_book_download_uses_book_downloader(self):
        context = mock.Mock()
        context.download_errors = []
        tracker = mock.Mock()
        payload = {
            "id": "42:hash",
            "name": "A Book",
            "type": "book",
            "url": "https://example.test/book/42",
            "series": False,
            "category": "Books",
            "authors": "Someone",
            "extension": "epub",
        }
        downloader = importlib.import_module(
            "StreamingCommunity.services.zlibrary.downloader"
        )
        with (
            mock.patch.object(
                downloader, "download_book", return_value="/tmp/book.epub"
            ) as download_book,
            mock.patch.object(self.api, "download_tracker", tracker),
            mock.patch.object(self.api, "context_tracker", context),
        ):
            result = self.api.download(
                "zlibrary", payload, download_id="book-download"
            )

        download_book.assert_called_once()
        self.assertTrue(result["success"])
        self.assertEqual(result["path"], "/tmp/book.epub")
        tracker.start_download.assert_called_once()


class TestExportPhase(unittest.TestCase):
    def test_progress_and_cancellation_are_wired(self):
        from StreamingCommunity.mobile import api, export

        with (
            mock.patch.object(export, "publish_download") as publish,
            mock.patch.object(
                api.download_tracker, "update_export_progress"
            ) as update,
        ):

            def fake_publish(path, progress=None, should_cancel=None):
                progress(5, 10)
                # Simulate the user pressing cancel while the copy runs.
                api.cancel("dl-export")
                self.assertTrue(should_cancel())
                raise export.ExportCancelled("cancelled")

            publish.side_effect = fake_publish
            published, cancelled = api._export_download("dl-export", "/tmp/x.mkv")

        self.assertIsNone(published)
        self.assertTrue(cancelled)
        update.assert_called_once()
        download_id, percent, size = update.call_args.args
        self.assertEqual(download_id, "dl-export")
        self.assertAlmostEqual(percent, 50.0)
        self.assertIn("/", size)
        # The cancellation event is not leaked after the export ends.
        self.assertEqual(api._export_cancels, {})

    def test_cancel_without_export_is_a_noop(self):
        from StreamingCommunity.mobile import api

        with mock.patch.object(api.download_tracker, "request_stop") as stop:
            api.cancel("nothing-running")

        stop.assert_called_once_with("nothing-running")
        self.assertEqual(api._export_cancels, {})


if __name__ == "__main__":
    unittest.main()
