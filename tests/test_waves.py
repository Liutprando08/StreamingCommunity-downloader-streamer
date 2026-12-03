"""Unit tests for the 1Waves service (no network required)."""

from __future__ import annotations

import base64
import unittest
from unittest import mock

from Crypto.Cipher import AES

from StreamingCommunity.services.waves import downloader, scrapper


def _encrypt(value: str) -> str:
    cipher = AES.new(downloader.VIDROCK_KEY, AES.MODE_GCM, nonce=b"0123456789ab")
    ciphertext, tag = cipher.encrypt_and_digest(value.encode("utf-8"))
    return base64.urlsafe_b64encode(b"0123456789ab" + ciphertext + tag).decode().rstrip("=")


class _FakeResponse:
    def __init__(self, payload, status_code=200, text=""):
        self._payload = payload
        self.status_code = status_code
        self.text = text

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, response):
        self._response = response

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, *args, **kwargs):
        return self._response


class TestEntryMapping(unittest.TestCase):
    def test_movie_entry(self):
        entry = scrapper._build_entry(
            {
                "id": 603,
                "title": "The Matrix",
                "media_type": "movie",
                "release_date": "1999-03-30",
                "overview": "A hacker learns the truth.",
                "poster_path": "/poster.jpg",
                "original_language": "en",
            }
        )
        self.assertEqual(entry["id"], 603)
        self.assertEqual(entry["type"], "film")
        self.assertEqual(entry["year"], "1999")
        self.assertEqual(entry["tmdb_id"], "603")
        self.assertTrue(entry["image"].endswith("/poster.jpg"))

    def test_tv_entry_infers_type(self):
        entry = scrapper._build_entry(
            {
                "id": 1399,
                "name": "Game of Thrones",
                "first_air_date": "2011-04-17",
            }
        )
        self.assertEqual(entry["type"], "tv")
        self.assertEqual(entry["name"], "Game of Thrones")
        self.assertEqual(entry["year"], "2011")

    def test_missing_id_is_skipped(self):
        self.assertIsNone(scrapper._build_entry({"title": "No id"}))

    def test_people_are_skipped(self):
        self.assertIsNone(
            scrapper._build_entry(
                {"id": 31, "name": "Tom Hanks", "media_type": "person"}
            )
        )


class TestSearch(unittest.TestCase):
    def test_search_maps_results(self):
        payload = {
            "results": [
                {"id": 1, "title": "One", "media_type": "movie"},
                {"id": 2, "name": "Two", "media_type": "tv"},
                {"title": "ignored"},
            ]
        }
        with mock.patch.object(scrapper, "_get_json", return_value=payload):
            entries = scrapper.search_titles("q")
        self.assertEqual([entry["id"] for entry in entries], [1, 2])

    def test_empty_query_does_not_call_api(self):
        with mock.patch.object(scrapper, "_get_json") as get_json:
            self.assertEqual(scrapper.search_titles("   "), [])
        get_json.assert_not_called()


class TestSeries(unittest.TestCase):
    def test_seasons_and_episodes(self):
        details = {
            "seasons": [
                {"season_number": 0, "name": "Specials", "episode_count": 2},
                {"season_number": 1, "name": "Season 1", "episode_count": 1},
            ]
        }
        season = {
            "episodes": [
                {
                    "episode_number": 1,
                    "name": "Pilot",
                    "overview": "First",
                    "still_path": "/still.jpg",
                    "runtime": 60,
                }
            ]
        }

        def fake_get_json(path, params=None):
            return season if path.endswith("/season/1") else details

        with mock.patch.object(scrapper, "_get_json", side_effect=fake_get_json):
            info = scrapper.GetSerieInfo(1399, "Show")
            self.assertEqual(info.getNumberSeason(), 1)
            self.assertEqual([s.number for s in info.seasons_manager.seasons], [1])
            episodes = info.getEpisodeSeasons(1)

        self.assertEqual(len(episodes), 1)
        self.assertEqual(episodes[0].name, "Pilot")
        self.assertEqual(episodes[0].number, 1)
        self.assertEqual(episodes[0].duration, 60)


class TestVidrock(unittest.TestCase):
    def test_decrypt_roundtrip(self):
        url = "https://cdn.example/master.m3u8"
        self.assertEqual(downloader._decrypt_url(_encrypt(url)), url)

    def test_invalid_payload_is_ignored(self):
        self.assertIsNone(downloader._decrypt_url("not-base64!"))
        self.assertIsNone(downloader._decrypt_url(""))

    def test_sources_skip_empty_and_prefer_english(self):
        payload = {
            "Atlas": {"url": _encrypt("https://cdn/atlas.m3u8"), "language": "English", "type": "hls"},
            "Lyra": {"url": _encrypt("https://cdn/lyra.m3u8"), "language": "Hindi", "type": "hls"},
            "Astra": {"url": "", "language": "English", "type": "hls"},
        }
        response = _FakeResponse(payload)
        with mock.patch.object(
            downloader, "create_client", return_value=_FakeClient(response)
        ):
            sources = downloader._get_sources(603, False)

        self.assertEqual([source["name"] for source in sources], ["Atlas", "Lyra"])
        self.assertEqual(sources[0]["url"], "https://cdn/atlas.m3u8")


class TestServiceModule(unittest.TestCase):
    def test_metadata(self):
        from StreamingCommunity.services import waves

        self.assertEqual(waves.indice, 27)
        self.assertEqual(waves._useFor, "Film_Serie")

    def test_title_search_fills_manager(self):
        from StreamingCommunity.services import waves

        payload = {
            "id": 603,
            "name": "The Matrix",
            "type": "film",
            "tmdb_id": "603",
        }
        with mock.patch.object(waves, "search_titles", return_value=[payload]):
            count = waves.title_search("matrix")

        self.assertEqual(count, 1)
        self.assertEqual(waves.entries_manager.media_list[0].tmdb_id, "603")


if __name__ == "__main__":
    unittest.main()
