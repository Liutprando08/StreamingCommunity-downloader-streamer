# 16.10.25 - MangaWorld manga info via DOM scraping

from __future__ import annotations

import logging
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from StreamingCommunity.services._base.object import Episode, Season, SeasonManager
from StreamingCommunity.utils.http_client import create_client_curl, get_userAgent

# Variable
headers = {"user-agent": get_userAgent()}
logger = logging.getLogger(__name__)

_CHAPTER_NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)")
# Phrases that only appear on anti-bot / "enable JavaScript" interstitials.
_CHALLENGE_MARKERS = (
    "just a moment",
    "attention required",
    "cf-chl",
    "captcha",
    "enable javascript and cookies to continue",
    "checking your browser",
)


def _get_shared_client():
    # MangaWorld sits behind Cloudflare: a real browser TLS fingerprint is far
    # less likely to be challenged than plain httpx. The factory transparently
    # falls back to httpx2 where curl_cffi is unavailable (Android builds).
    return create_client_curl(headers=headers)


def _challenge_marker(html: str) -> str | None:
    lowered = (html or "").lower()
    for marker in _CHALLENGE_MARKERS:
        if marker in lowered:
            return marker
    return None


def _parse_chapter_number(name: str, fallback: int) -> float:
    """Extract a numeric chapter number from a label such as 'Capitolo 1196'."""
    match = _CHAPTER_NUMBER_RE.search(name or "")
    if not match:
        return fallback
    try:
        return float(match.group(1))
    except ValueError:
        return fallback


class GetMangaInfo:
    """Scrape a MangaWorld manga page for its volumes and chapters."""

    def __init__(
        self,
        url: str | None = None,
        manga_name: str | None = None,
    ):
        self.url = url
        self.manga_name = manga_name or ""
        self.seasons_manager = SeasonManager()
        self._client = _get_shared_client()
        self._loaded = False
        # Filled in by _load() so callers can explain an empty result instead
        # of just printing "No volumes/chapters found".
        self.last_error: str | None = None
        self.page_title: str = ""

    def _load(self) -> bool:
        if self._loaded:
            return bool(self.seasons_manager.seasons)
        self._loaded = True

        if not self.url:
            self.last_error = "missing manga URL"
            return False

        try:
            response = self._client.get(self.url)
            response.raise_for_status()
        except Exception as e:
            # curl_cffi and httpx2 raise different exception trees.
            self.last_error = f"{type(e).__name__}: {e}"
            logger.warning(f"Manga page scrape failed: {e}")
            return False

        html = response.text or ""
        soup = BeautifulSoup(html, "html.parser")
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        self.page_title = title
        self._parse_page(soup)

        if not self.seasons_manager.seasons:
            marker = _challenge_marker(html)
            if marker:
                self.last_error = (
                    f"anti-bot page detected ({marker!r}); the request was blocked"
                )
            else:
                self.last_error = (
                    f"page loaded but no volumes/chapters were found "
                    f"(title={title!r}, {len(html)} bytes)"
                )
            logger.warning(
                "MangaWorld parse produced no volumes for %s: %s",
                self.url,
                self.last_error,
            )
        return bool(self.seasons_manager.seasons)

    def _parse_page(self, soup: BeautifulSoup) -> None:
        # Primary structure: #chapterList -> .volume (one per volume)
        volume_elements = soup.select(".volume")

        if volume_elements:
            for index, element in enumerate(volume_elements, 1):
                volume_label = element.select_one(
                    ".volume-name"
                ) or element.select_one(".volume-head")
                volume_name = (
                    volume_label.get_text(" ", strip=True)
                    if volume_label
                    else f"Volume {index}"
                )
                volume_number = _parse_chapter_number(volume_name, index)

                season = Season(number=volume_number, name=volume_name)
                self._add_chapters_from_container(season, element)

                # Keep volumes even if empty so ordering/numbering stays intact
                self.seasons_manager.add(season)

            # If the volume wrappers exist but none of them carried chapters,
            # the inner markup probably changed: retry on the whole page before
            # declaring the title empty.
            if any(s.episodes.episodes for s in self.seasons_manager.seasons):
                return
            self.seasons_manager = SeasonManager()

        # Fallback: every chapter link on the page, grouped under one volume.
        season = Season(number=1, name="Volume 1")
        self._add_chapters_from_container(season, soup)
        if season.episodes.episodes:
            self.seasons_manager.add(season)

    def _chapter_anchors(self, container) -> list:
        """Return chapter anchors in display order, tolerating markup changes."""
        anchors = []
        for row in container.select(".ch-row"):
            link = row.select_one("a.ch[href]") or row.select_one("a[href]")
            if link is not None:
                anchors.append(link)
        if anchors:
            return anchors

        # New/alternate layout without .ch-row: every reader link is a chapter.
        anchors = container.select('a[href*="/read/"]')
        unique = []
        seen: set[str] = set()
        for link in anchors:
            href = link.get("href", "")
            if not isinstance(href, str) or not href or href in seen:
                continue
            seen.add(href)
            unique.append(link)
        return unique

    def _add_chapters_from_container(self, season: Season, container) -> None:
        chapter_number_fallback = 1
        for chapter in self._chapter_anchors(container):
            link = chapter
            href = link.get("href", "")
            if not isinstance(href, str) or not href:
                continue

            # Prefer the dedicated name node: the anchor text also contains the
            # release date, which would leak into episode names and file names.
            name_label = link.select_one(".ch-name")
            name = (
                name_label.get_text(" ", strip=True)
                if name_label
                else link.get_text(" ", strip=True)
            )
            number = _parse_chapter_number(name, chapter_number_fallback)
            chapter_number_fallback = int(number) + 1
            url = href if href.startswith("http") else urljoin(self.url or "", href)

            season.episodes.add(
                Episode(
                    id=href.rstrip("/").split("/")[-1],
                    number=number,
                    name=name or f"Capitolo {int(number)}",
                    url=url,
                )
            )

    def get_volumes(self) -> list[Season]:
        self._load()
        return self.seasons_manager.seasons

    def get_chapters_in_volume(self, volume_number) -> list[Episode]:
        self._load()
        season = self.seasons_manager.get_season_by_number(volume_number)
        if not season:
            return []
        return season.episodes.episodes

    def get_all_chapters(self) -> list[tuple[Season, Episode]]:
        self._load()
        result: list[tuple[Season, Episode]] = []
        for season in sorted(self.seasons_manager.seasons, key=lambda s: s.number or 0):
            for ep in sorted(season.episodes.episodes, key=lambda e: e.number or 0):
                result.append((season, ep))
        return result

    def close(self):
        try:
            self._client.close()
        except Exception:
            pass
