# 03.12.26 - 1Waves: TMDB-backed catalog served by the site's own JSON API.
#
# The site is a Next.js front-end over TMDB. Its API rejects requests without a
# browser-like ``Referer``/``Origin`` pair, so every call goes through
# ``_get_json`` which adds them. Search results already carry the full TMDB
# metadata (overview, poster, dates), so no extra TMDB key is needed.

from __future__ import annotations

import logging

from httpx2 import HTTPError

from StreamingCommunity.services._base import site_constants
from StreamingCommunity.services._base.object import Episode, Season, SeasonManager
from StreamingCommunity.utils.http_client import create_client, get_userAgent

# Variable
DEFAULT_BASE_URL = "https://www.1waves.gd"
IMAGE_BASE = "https://image.tmdb.org/t/p/w342"
logger = logging.getLogger(__name__)


def _base_url() -> str:
    """Return the configured 1Waves host, falling back to the built-in one."""
    try:
        configured = site_constants.FULL_URL
    except Exception:
        configured = ""
    return (str(configured or "").strip() or DEFAULT_BASE_URL).rstrip("/")


def _headers() -> dict[str, str]:
    base = _base_url()
    return {
        "user-agent": get_userAgent(),
        "accept": "application/json, text/plain, */*",
        "referer": f"{base}/",
        "origin": base,
    }


def _get_json(path: str, params: dict | None = None):
    """GET a 1Waves API path with the headers the site requires."""
    url = f"{_base_url()}{path}"
    with create_client(headers=_headers()) as client:
        response = client.get(url, params=params)
        response.raise_for_status()
        return response.json()


def _image_url(path: str | None) -> str:
    if not path:
        return ""
    path = str(path).strip()
    if path.startswith("http://") or path.startswith("https://"):
        return path
    return f"{IMAGE_BASE}{path}"


def _year(date: str | None) -> str:
    text = str(date or "").strip()
    return text[:4] if len(text) >= 4 else ""


def _media_type(item: dict) -> str | None:
    kind = str(item.get("media_type") or "").strip().lower()
    if kind == "tv":
        return "tv"
    if kind in ("movie", "film"):
        return "film"
    if kind:
        # The search endpoint also returns people/collections; they are not
        # downloadable titles and must not reach the results table.
        return None
    # The search endpoint normally includes ``media_type``; infer it from the
    # fields TMDB uses for TV shows when it is missing.
    return "tv" if item.get("first_air_date") or item.get("name") else "film"


def _build_entry(item: dict) -> dict | None:
    """Turn one search result into the payload consumed by ``__init__``."""
    tmdb_id = item.get("id")
    if tmdb_id is None:
        return None

    media_type = _media_type(item)
    if media_type is None:
        return None
    is_tv = media_type == "tv"
    title = item.get("name") if is_tv else item.get("title")
    title = title or item.get("name") or item.get("title")
    if not title:
        return None

    date = item.get("first_air_date") if is_tv else item.get("release_date")
    try:
        numeric_id = int(tmdb_id)
    except (TypeError, ValueError):
        return None
    return {
        "id": numeric_id,
        "name": str(title),
        "type": "tv" if is_tv else "film",
        "url": f"{_base_url()}/{'tv' if is_tv else 'movie'}/{tmdb_id}",
        "year": _year(date),
        "tmdb_id": str(tmdb_id),
        "desc": str(item.get("overview") or ""),
        "image": _image_url(item.get("poster_path")),
        "provider_language": str(item.get("original_language") or ""),
    }


def search_titles(query: str, limit: int = 30) -> list[dict]:
    """Search the 1Waves catalog and return entry payloads."""
    query = str(query or "").strip()
    if not query:
        return []

    try:
        data = _get_json("/api/search/query", params={"query": query})
    except (HTTPError, ValueError) as exc:
        logger.warning("1Waves search failed: %s", exc)
        return []

    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        if isinstance(data, dict) and data.get("error"):
            logger.warning("1Waves search rejected: %s", data.get("error"))
        return []

    entries: list[dict] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        entry = _build_entry(item)
        if entry:
            entries.append(entry)
            if len(entries) >= limit:
                break
    return entries


class GetSerieInfo:
    """Seasons/episodes for a 1Waves series, identified by its TMDB id."""

    def __init__(
        self,
        tmdb_id: str | int | None,
        series_name: str | None = None,
        url: str | None = None,
    ):
        self.tmdb_id = str(tmdb_id or "").strip()
        self.series_name = series_name or ""
        self.url = url
        self.seasons_manager = SeasonManager()
        self._details_loaded = False

    def _load_details(self) -> bool:
        if self._details_loaded:
            return bool(self.seasons_manager.seasons)
        self._details_loaded = True

        if not self.tmdb_id:
            return False

        try:
            data = _get_json(f"/api/tv/{self.tmdb_id}")
        except (HTTPError, ValueError) as exc:
            logger.warning("1Waves TV details failed for %s: %s", self.tmdb_id, exc)
            return False

        for season_data in data.get("seasons") or []:
            if not isinstance(season_data, dict):
                continue
            number = season_data.get("season_number")
            if number is None:
                continue
            # Season 0 ("Specials") is not part of the normal season flow and
            # would shift the 1-based selection index shown to the user.
            try:
                season_number = int(number)
            except (TypeError, ValueError):
                continue
            if season_number <= 0:
                continue
            self.seasons_manager.add(
                Season(
                    number=season_number,
                    name=season_data.get("name") or f"Stagione {season_number}",
                    tmdb_id=self.tmdb_id,
                )
            )
        return bool(self.seasons_manager.seasons)

    def getNumberSeason(self) -> int:
        self._load_details()
        return len(self.seasons_manager)

    def getEpisodeSeasons(self, season_number: int) -> list:
        try:
            season_number = int(season_number)
        except (TypeError, ValueError):
            return []
        self._load_details()
        season = self.seasons_manager.get_season_by_number(season_number)
        if not season:
            return []
        if season.episodes.episodes:
            return season.episodes.episodes

        try:
            data = _get_json(f"/api/tv/{self.tmdb_id}/season/{season_number}")
        except (HTTPError, ValueError) as exc:
            logger.warning(
                "1Waves season %s failed for %s: %s",
                season_number,
                self.tmdb_id,
                exc,
            )
            return []

        for episode_data in data.get("episodes") or []:
            if not isinstance(episode_data, dict):
                continue
            number = episode_data.get("episode_number")
            if number is None:
                continue
            try:
                episode_number = int(number)
            except (TypeError, ValueError):
                continue
            season.episodes.add(
                Episode(
                    number=episode_number,
                    name=episode_data.get("name") or f"Episodio {episode_number}",
                    id=f"{self.tmdb_id}_{season_number}_{episode_number}",
                    description=episode_data.get("overview") or "",
                    image=_image_url(episode_data.get("still_path")),
                    duration=episode_data.get("runtime"),
                    tmdb_id=self.tmdb_id,
                )
            )
        return season.episodes.episodes

    def selectEpisode(self, season_number: int, episode_index: int):
        episodes = self.getEpisodeSeasons(season_number)
        if not episodes or episode_index < 0 or episode_index >= len(episodes):
            return None
        return episodes[episode_index]
