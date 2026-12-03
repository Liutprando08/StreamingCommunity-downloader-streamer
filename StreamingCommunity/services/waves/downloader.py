# 03.12.26 - 1Waves playback via Vidrock.
#
# 1Waves only provides the TMDB catalog; the actual streams come from the
# Vidrock embed. Its API returns source URLs encrypted with AES-GCM (the key
# below is shipped by the player itself). Each source URL is a master HLS
# playlist; the CDN requires the Vidrock ``Origin`` header, which is passed to
# both the resolver and yt-dlp.

from __future__ import annotations

import base64
import logging
import os
from typing import Any

from httpx2 import HTTPError

# pycryptodome is a project dependency; ``Cryptodome`` is the namespace some
# Android builds ship instead. If neither is available the service simply
# reports that no source can be decrypted.
try:
    from Crypto.Cipher import AES
except Exception:  # pragma: no cover - depends on the host packaging
    try:
        from Cryptodome.Cipher import AES
    except Exception:
        AES = None

# Downloader
from StreamingCommunity.core.downloader import download_hls

# Internal utilities
from StreamingCommunity.services._base import Entries, site_constants
from StreamingCommunity.services._base.tv_display_manager import map_episode_title
from StreamingCommunity.services._base.tv_download_manager import (
    process_episode_download,
    process_season_selection,
)
from StreamingCommunity.utils import config_manager, os_manager, start_message
from StreamingCommunity.utils.console.shared import console
from StreamingCommunity.utils.http_client import create_client, get_userAgent

# Logic
from .scrapper import GetSerieInfo

# Variable
extension_output = config_manager.config.get("PROCESS", "extension")
SITE_LABEL = "1Waves"
VIDROCK_BASE = "https://vidrock.to"
VIDROCK_KEY = bytes.fromhex(
    "7f3e9c2a8b5d1f4e6a9c3b7d2e5f8a1c4b6d9e2f5a8c1b4d7e9f2a5c8b1d4e7f"
)
logger = logging.getLogger(__name__)


def _vidrock_headers() -> dict[str, str]:
    return {
        "user-agent": get_userAgent(),
        "accept": "application/json, text/plain, */*",
        "referer": f"{VIDROCK_BASE}/",
        "origin": VIDROCK_BASE,
    }


def _playlist_headers() -> dict[str, str]:
    return {
        "user-agent": get_userAgent(),
        "referer": f"{VIDROCK_BASE}/",
        "origin": VIDROCK_BASE,
    }


def _decrypt_url(value: str | None) -> str | None:
    """Decrypt a Vidrock source URL (base64url: 12-byte IV + ciphertext + tag)."""
    text = str(value or "").strip()
    if not text or AES is None:
        return None
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        if len(raw) <= 28:  # IV (12) + tag (16)
            return None
        cipher = AES.new(VIDROCK_KEY, AES.MODE_GCM, nonce=raw[:12])
        return cipher.decrypt_and_verify(raw[12:-16], raw[-16:]).decode("utf-8")
    except Exception as exc:  # malformed/foreign payloads must not break a search
        logger.debug("Vidrock: cannot decrypt source URL: %s", exc)
        return None


def _get_sources(
    tmdb_id: str | int | None,
    is_series: bool,
    season: int | None = None,
    episode: int | None = None,
) -> list[dict[str, str]]:
    """Return the decrypted Vidrock sources, English first."""
    if not tmdb_id:
        return []

    path = (
        f"/api/tv/{tmdb_id}/{season}/{episode}"
        if is_series
        else f"/api/movie/{tmdb_id}"
    )
    try:
        with create_client(headers=_vidrock_headers()) as client:
            response = client.get(f"{VIDROCK_BASE}{path}")
            response.raise_for_status()
            data = response.json()
    except (HTTPError, ValueError) as exc:
        console.print(f"[yellow]Vidrock: source lookup failed: {exc}")
        return []

    if not isinstance(data, dict):
        return []

    sources: list[dict[str, str]] = []
    for name, info in data.items():
        if not isinstance(info, dict):
            continue
        playlist = _decrypt_url(info.get("url"))
        if not playlist:
            continue
        source_type = str(info.get("type") or "").strip().lower()
        if source_type and source_type != "hls" and ".m3u8" not in playlist:
            continue
        sources.append(
            {
                "name": str(name),
                "language": str(info.get("language") or ""),
                "url": playlist,
            }
        )

    sources.sort(key=lambda item: 0 if item["language"].lower() == "english" else 1)
    return sources


def _playlist_reachable(url: str) -> bool:
    """Check that a decrypted playlist answers with an HLS manifest."""
    try:
        with create_client(headers=_playlist_headers(), timeout=15) as client:
            response = client.get(url)
            if response.status_code != 200:
                return False
            return "#EXTM3U" in (response.text or "")[:512]
    except Exception:
        return False


def _resolve_playlist(
    tmdb_id: str | int | None,
    is_series: bool,
    season: int | None = None,
    episode: int | None = None,
) -> str | None:
    """Pick the first reachable Vidrock source for the requested media."""
    sources = _get_sources(tmdb_id, is_series, season, episode)
    if not sources:
        console.print("[red]1Waves: no playable source found")
        return None

    for source in sources:
        if _playlist_reachable(source["url"]):
            console.print(
                f"[green]1Waves: using [cyan]{source['name']}"
                f"[green] ({source['language'] or 'unknown language'})"
            )
            return source["url"]

    console.print("[yellow]1Waves: no verified source, trying the first candidate")
    return sources[0]["url"]


def _tmdb_id(value: Any) -> str:
    return str(getattr(value, "tmdb_id", None) or getattr(value, "id", "") or "").strip()


def download_film(select_title: Entries) -> tuple[str | None, Any] | None:
    start_message()
    console.print(
        f"\n[yellow]Download: [red]{SITE_LABEL} → [cyan]{select_title.name} \n"
    )

    tmdb_id = _tmdb_id(select_title)
    if not tmdb_id:
        console.print("[red]No TMDB ID available for this title")
        return None

    def resolve_playlist() -> str | None:
        return _resolve_playlist(tmdb_id, False)

    master_playlist = resolve_playlist()
    if master_playlist is None:
        console.print("[red]Error: No master playlist found")
        return None

    mp4_name = f"{os_manager.get_sanitize_file(select_title.name)}.{extension_output}"
    mp4_path = os.path.join(
        site_constants.MOVIE_FOLDER, mp4_name.replace(f".{extension_output}", "")
    )

    return download_hls(
        url=master_playlist,
        output_path=os.path.join(mp4_path, mp4_name),
        headers=_playlist_headers(),
        playlist_resolver=resolve_playlist,
    )


def download_episode(
    obj_episode, index_season_selected, index_episode_selected, scrape_serie
):
    start_message()
    console.print(
        f"\n[yellow]Download: [red]{SITE_LABEL} → [cyan]{scrape_serie.series_name} [white]\\ [magenta]{obj_episode.name} ([cyan]S{index_season_selected}E{index_episode_selected}) \n"
    )

    tmdb_id = _tmdb_id(scrape_serie)
    episode_number = getattr(obj_episode, "number", None) or index_episode_selected
    if not tmdb_id:
        console.print("[red]No TMDB ID available for this series")
        return None, False

    def resolve_playlist() -> str | None:
        return _resolve_playlist(
            tmdb_id, True, index_season_selected, episode_number
        )

    master_playlist = resolve_playlist()
    if master_playlist is None:
        console.print("[red]Error: No master playlist found")
        return None, False

    mp4_name = f"{map_episode_title(scrape_serie.series_name, index_season_selected, index_episode_selected, obj_episode.name)}.{extension_output}"
    mp4_path = os.path.join(
        site_constants.SERIES_FOLDER,
        scrape_serie.series_name,
        f"S{index_season_selected}",
    )

    return download_hls(
        url=master_playlist,
        output_path=os.path.join(mp4_path, mp4_name),
        headers=_playlist_headers(),
        playlist_resolver=resolve_playlist,
    )


def download_series(
    select_season: Entries,
    season_selection: str | None = None,
    episode_selection: str | None = None,
    scrape_serie=None,
) -> None:
    start_message()
    tmdb_id = _tmdb_id(select_season)
    if not tmdb_id:
        console.print("[red]No TMDB ID available for this series")
        return

    if scrape_serie is None:
        scrape_serie = GetSerieInfo(tmdb_id, select_season.name, url=select_season.url)
        scrape_serie.getNumberSeason()
    seasons_count = len(scrape_serie.seasons_manager)

    def download_episode_callback(
        season_number: int, download_all: bool, episode_selection: str | None = None
    ):
        def download_video_callback(obj_episode, season_idx, episode_idx):
            return download_episode(obj_episode, season_idx, episode_idx, scrape_serie)

        process_episode_download(
            index_season_selected=season_number,
            scrape_serie=scrape_serie,
            download_video_callback=download_video_callback,
            download_all=download_all,
            episode_selection=episode_selection,
        )

    return process_season_selection(
        scrape_serie=scrape_serie,
        seasons_count=seasons_count,
        season_selection=season_selection,
        episode_selection=episode_selection,
        download_episode_callback=download_episode_callback,
    )


def stream_film(select_title: Entries):
    from StreamingCommunity.streaming.session import stream_content

    start_message()
    console.print(
        f"\n[yellow]Streaming: [red]{SITE_LABEL} → [cyan]{select_title.name}\n"
    )

    tmdb_id = _tmdb_id(select_title)
    if not tmdb_id:
        console.print("[red]No TMDB ID available for this title")
        return

    master_playlist = _resolve_playlist(tmdb_id, False)
    if master_playlist is None:
        console.print("[red]Error: No master playlist found")
        return

    player = os.environ.get("STREAMING_PLAYER") or None
    port = int(os.environ.get("STREAMING_PORT", "0"))

    stream_content(
        playlist_url=master_playlist,
        headers=_playlist_headers(),
        preferred_player=player,
        port=port,
    )


def stream_episode(
    obj_episode, index_season_selected, index_episode_selected, scrape_serie
):
    from StreamingCommunity.streaming.session import stream_content

    start_message()
    console.print(
        f"\n[yellow]Streaming: [red]{SITE_LABEL} → [cyan]{scrape_serie.series_name} [white]\\ [magenta]{obj_episode.name} ([cyan]S{index_season_selected}E{index_episode_selected})\n"
    )

    tmdb_id = _tmdb_id(scrape_serie)
    episode_number = getattr(obj_episode, "number", None) or index_episode_selected
    if not tmdb_id:
        console.print("[red]No TMDB ID available for this series")
        return

    master_playlist = _resolve_playlist(
        tmdb_id, True, index_season_selected, episode_number
    )
    if master_playlist is None:
        console.print("[red]Error: No master playlist found")
        return

    player = os.environ.get("STREAMING_PLAYER") or None
    port = int(os.environ.get("STREAMING_PORT", "0"))

    stream_content(
        playlist_url=master_playlist,
        headers=_playlist_headers(),
        preferred_player=player,
        port=port,
    )


def stream_series(
    select_season: Entries,
    season_selection: str | None = None,
    episode_selection: str | None = None,
    scrape_serie=None,
):
    start_message()
    tmdb_id = _tmdb_id(select_season)
    if not tmdb_id:
        console.print("[red]No TMDB ID available for this series")
        return

    if scrape_serie is None:
        scrape_serie = GetSerieInfo(tmdb_id, select_season.name, url=select_season.url)
        scrape_serie.getNumberSeason()
    seasons_count = len(scrape_serie.seasons_manager)

    def stream_episode_callback(
        season_number: int, download_all: bool, episode_selection: str | None = None
    ):
        def stream_video_callback(obj_episode, season_idx, episode_idx):
            return stream_episode(obj_episode, season_idx, episode_idx, scrape_serie)

        process_episode_download(
            index_season_selected=season_number,
            scrape_serie=scrape_serie,
            download_video_callback=stream_video_callback,
            download_all=download_all,
            episode_selection=episode_selection,
        )

    return process_season_selection(
        scrape_serie=scrape_serie,
        seasons_count=seasons_count,
        season_selection=season_selection,
        episode_selection=episode_selection,
        download_episode_callback=stream_episode_callback,
    )
