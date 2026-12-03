import unittest
from unittest import mock

from bs4 import BeautifulSoup

from StreamingCommunity.services.mangaworld.scrapper import GetMangaInfo


STANDARD_PAGE = """
<html>
  <head><title>Test Manga - MangaWorld</title></head>
  <body>
    <div class="volume">
      <div class="volume-name">Volume 2</div>
      <div class="ch-row"><a class="ch" href="/manga/1/test/read/bbb">
        <span class="ch-name">Capitolo 11</span><span class="date">2026</span>
      </a></div>
      <div class="ch-row"><a class="ch" href="/manga/1/test/read/aaa">
        <span class="ch-name">Capitolo 10</span><span class="date">2026</span>
      </a></div>
    </div>
    <div class="volume">
      <div class="volume-name">Volume 1</div>
      <div class="ch-row"><a class="ch" href="/manga/1/test/read/ccc">
        <span class="ch-name">Capitolo 1</span>
      </a></div>
    </div>
  </body>
</html>
"""

READ_LINK_PAGE = """
<html>
  <body>
    <div class="volume">
      <div class="volume-name">Volume 7</div>
      <a href="/manga/1/test/read/aaa">Capitolo 10</a>
      <a href="/manga/1/test/read/bbb">Capitolo 11</a>
    </div>
  </body>
</html>
"""

EMPTY_VOLUMES_PAGE = """
<html>
  <body>
    <div class="volume"><div class="volume-name">Volume 1</div></div>
    <a href="/manga/1/test/read/xyz">Capitolo 3</a>
  </body>
</html>
"""


class _FakeResponse:
    def __init__(self, text: str, status_code: int = 200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _scraper() -> GetMangaInfo:
    return GetMangaInfo(url="https://example.invalid/manga/1/test")


class ParsePageTests(unittest.TestCase):
    def test_standard_layout(self) -> None:
        scraper = _scraper()
        scraper._parse_page(BeautifulSoup(STANDARD_PAGE, "html.parser"))

        volumes = scraper.seasons_manager.seasons
        self.assertEqual([v.name for v in volumes], ["Volume 1", "Volume 2"])
        self.assertEqual([e.number for e in volumes[1].episodes.episodes], [11.0, 10.0])
        # The release date must not leak into the chapter name.
        self.assertEqual(volumes[1].episodes.episodes[1].name, "Capitolo 10")

    def test_read_links_layout_without_ch_rows(self) -> None:
        scraper = _scraper()
        scraper._parse_page(BeautifulSoup(READ_LINK_PAGE, "html.parser"))

        volumes = scraper.seasons_manager.seasons
        self.assertEqual([v.name for v in volumes], ["Volume 7"])
        self.assertEqual([e.number for e in volumes[0].episodes.episodes], [10.0, 11.0])

    def test_volume_wrappers_without_chapters_fall_back_to_page(self) -> None:
        scraper = _scraper()
        scraper._parse_page(BeautifulSoup(EMPTY_VOLUMES_PAGE, "html.parser"))

        volumes = scraper.seasons_manager.seasons
        self.assertEqual([v.name for v in volumes], ["Volume 1"])
        self.assertEqual([e.number for e in volumes[0].episodes.episodes], [3.0])


class LoadTests(unittest.TestCase):
    def test_missing_url_reports_reason(self) -> None:
        scraper = GetMangaInfo(url=None)
        self.assertFalse(scraper._load())
        self.assertIn("missing manga URL", scraper.last_error)

    def test_request_error_reports_reason(self) -> None:
        scraper = _scraper()
        scraper._client = mock.Mock()
        scraper._client.get.side_effect = RuntimeError("connection reset")

        self.assertFalse(scraper._load())
        self.assertIn("connection reset", scraper.last_error)

    def test_challenge_page_is_detected(self) -> None:
        scraper = _scraper()
        scraper._client = mock.Mock()
        scraper._client.get.return_value = _FakeResponse(
            "<html><head><title>Just a moment...</title></head></html>"
        )

        self.assertFalse(scraper._load())
        self.assertIn("anti-bot", scraper.last_error)

    def test_empty_page_reports_reason(self) -> None:
        scraper = _scraper()
        scraper._client = mock.Mock()
        scraper._client.get.return_value = _FakeResponse(
            "<html><head><title>Test Manga</title></head><body></body></html>"
        )

        self.assertFalse(scraper._load())
        self.assertIn("no volumes/chapters", scraper.last_error)

    def test_load_succeeds_with_standard_page(self) -> None:
        scraper = _scraper()
        scraper._client = mock.Mock()
        scraper._client.get.return_value = _FakeResponse(STANDARD_PAGE)

        self.assertTrue(scraper._load())
        self.assertEqual(len(scraper.get_volumes()), 2)
        self.assertIsNone(scraper.last_error)


if __name__ == "__main__":
    unittest.main()
