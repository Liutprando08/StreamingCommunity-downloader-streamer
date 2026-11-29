# Regression tests for the yt-dlp mapping of select_video / select_audio /
# select_subtitle. Adding a language or a subtitle in Conf/config.json must
# actually add it to the download.

from __future__ import annotations

import unittest
from unittest import mock

from StreamingCommunity.core.downloader import filters
from StreamingCommunity.core.downloader import ytdlp as ytdlp_module
from StreamingCommunity.core.downloader.ytdlp import YTDLP_Downloader

FORMATS = [
    {
        "format_id": "audio-Italian",
        "vcodec": "none",
        "acodec": None,
        "language": "ita",
    },
    {
        "format_id": "audio-English",
        "vcodec": "none",
        "acodec": None,
        "language": "eng",
    },
    {
        "format_id": "audio-French",
        "vcodec": "none",
        "acodec": None,
        "language": "fra",
    },
    {
        "format_id": "480",
        "vcodec": "avc1.640028",
        "acodec": "none",
        "height": 480,
        "tbr": 1200,
    },
    {
        "format_id": "720",
        "vcodec": "avc1.640028",
        "acodec": "none",
        "height": 720,
        "tbr": 2150,
    },
]


class TestFilterParsing(unittest.TestCase):
    def test_parse_n_m3u8_syntax(self):
        parsed = filters.parse_filter("lang='ita|eng':for=all")
        self.assertEqual(parsed["lang"], "ita|eng")
        self.assertEqual(parsed["for"], "all")

    def test_raw_selector_detection(self):
        self.assertTrue(filters.is_raw_selector("bv*[height<=1080]"))
        self.assertTrue(filters.is_raw_selector("bv+ba"))
        self.assertFalse(filters.is_raw_selector("res=1080:for=best"))
        self.assertFalse(filters.is_raw_selector("best"))


class TestAudioSelection(unittest.TestCase):
    def test_best_keeps_one_track(self):
        selected = filters.select_audio(
            FORMATS, "lang='ita|Ita|it':for=best"
        )
        self.assertEqual([fmt["format_id"] for fmt in selected], ["audio-Italian"])

    def test_all_adds_every_requested_language(self):
        selected = filters.select_audio(
            FORMATS, "lang='ita|eng|Ita|Eng|it|en':for=all"
        )
        self.assertEqual(
            [fmt["format_id"] for fmt in selected],
            ["audio-Italian", "audio-English"],
        )

    def test_best_n_limits_tracks(self):
        selected = filters.select_audio(FORMATS, "lang='ita|eng':for=best2")
        self.assertEqual(len(selected), 2)

    def test_best_adds_each_requested_language(self):
        # The default config uses ``for=best``; adding a language to the list
        # must add that language instead of silently dropping it.
        selected = filters.select_audio(
            FORMATS, "lang='ita|eng|Ita|Eng|it|en':for=best"
        )
        self.assertEqual(
            [fmt["format_id"] for fmt in selected],
            ["audio-Italian", "audio-English"],
        )

    def test_missing_language_falls_back_to_available_audio(self):
        selected = filters.select_audio(FORMATS, "lang='deu':for=best")
        self.assertEqual([fmt["format_id"] for fmt in selected], ["audio-Italian"])


class TestVideoSelection(unittest.TestCase):
    def test_best_is_highest_resolution(self):
        self.assertEqual(filters.select_video(FORMATS, "best")["format_id"], "720")

    def test_res_filter(self):
        self.assertEqual(
            filters.select_video(FORMATS, "res=480:for=best")["format_id"], "480"
        )

    def test_numeric_height_is_a_maximum(self):
        self.assertEqual(filters.select_video(FORMATS, "480")["format_id"], "480")


class TestSubtitleSelection(unittest.TestCase):
    def setUp(self):
        self.available = {
            "forced-ita": [{"url": "https://example/forced"}],
            "ita": [{"url": "https://example/ita"}],
            "eng": [{"url": "https://example/eng"}],
        }

    def test_language_filter(self):
        selected = filters.subtitle_languages(
            self.available, "lang='ita|eng':for=all"
        )
        self.assertEqual(selected, ["forced-ita", "ita", "eng"])

    def test_best_returns_one(self):
        selected = filters.subtitle_languages(self.available, "lang=ita:for=best")
        self.assertEqual(selected, ["forced-ita"])

    def test_false_disables_subtitles(self):
        self.assertEqual(filters.subtitle_languages(self.available, "false"), [])


class TestYtdlpSelector(unittest.TestCase):
    def _config(self, section, key, default=None):
        values = {
            ("DOWNLOAD", "select_audio"): "lang='ita|eng':for=all",
            ("DOWNLOAD", "select_video"): "best",
            ("DOWNLOAD", "ytdlp_format"): "",
        }
        return values.get((section, key), default)

    def test_selector_adds_all_requested_audio(self):
        downloader = YTDLP_Downloader(
            "https://example.com/master.m3u8", output_path="/tmp/example.mkv"
        )
        with mock.patch.object(ytdlp_module, "_cfg", side_effect=self._config):
            selected = downloader._select_streams({"formats": FORMATS})
        self.assertEqual(
            [fmt["format_id"] for fmt in selected],
            ["720", "audio-Italian", "audio-English"],
        )

    def test_custom_ytdlp_format_is_passed_through(self):
        downloader = YTDLP_Downloader(
            "https://example.com/master.m3u8", output_path="/tmp/example.mkv"
        )

        def config(section, key, default=None):
            return "bv*+ba" if key == "ytdlp_format" else default

        with mock.patch.object(ytdlp_module, "_cfg", side_effect=config):
            self.assertEqual(downloader._format_selector(), "bv*+ba")

    def test_merge_vtt_segments_drops_duplicate_headers(self):
        merged = YTDLP_Downloader._merge_subtitle_parts(
            [
                "WEBVTT\n\n00:00.000 --> 00:01.000\nFirst\n",
                "WEBVTT\n\n00:01.000 --> 00:02.000\nSecond\n",
            ]
        )
        self.assertEqual(merged.count("WEBVTT"), 1)
        self.assertIn("First", merged)
        self.assertIn("Second", merged)


if __name__ == "__main__":
    unittest.main()
