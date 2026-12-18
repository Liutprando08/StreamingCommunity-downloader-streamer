"""Minimal headless API used by the Android shell.

Services are declared in :data:`SERVICES` and driven through the TUI provider
layer, which already knows each catalog's flow (seasons/episodes, volumes/
chapters, or one atomic file per result).  The module is intentionally
synchronous; the Kivy app calls it from worker threads and polls
:func:`download_state` from the UI thread.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from typing import Any, Callable

# Imported after ``bootstrap.prepare()`` in the Android app.
from StreamingCommunity.services._base.object import Entries
from StreamingCommunity.source.utils.tracker import context_tracker, download_tracker

SERVICES: dict[str, dict[str, str]] = {
    "streamingcommunity": {
        "label": "StreamingCommunity",
        "module": "StreamingCommunity.services.streamingcommunity",
    },
    "altadefinizione": {
        "label": "Altadefinizione",
        "module": "StreamingCommunity.services.altadefinizione",
    },
    "animeunity": {
        "label": "AnimeUnity",
        "module": "StreamingCommunity.services.animeunity",
    },
    "animeworld": {
        "label": "AnimeWorld",
        "module": "StreamingCommunity.services.animeworld",
    },
    "mangaworld": {
        "label": "MangaWorld",
        "module": "StreamingCommunity.services.mangaworld",
    },
    "zlibrary": {
        "label": "Z-Library",
        "module": "StreamingCommunity.services.zlibrary",
    },
}

# Flow-specific nouns for the Android UI.  Books are atomic (one file per
# entry), manga walks volumes/chapters, the rest use seasons/episodes.
_VIDEO_LABELS = {
    "entity": "Serie",
    "film": "Film",
    "season": "Stagione",
    "seasons": "Stagioni",
    "episode": "Episodio",
    "episodes": "Episodi",
    "prefix": "S",
}
_MANGA_LABELS = {
    "entity": "Manga",
    "film": "Manga",
    "season": "Volume",
    "seasons": "Volumi",
    "episode": "Capitolo",
    "episodes": "Capitoli",
    "prefix": "V",
}
_BOOK_LABELS = {
    "entity": "Libro",
    "film": "Libro",
    "season": "",
    "seasons": "",
    "episode": "",
    "episodes": "",
    "prefix": "",
}

_LOCK = threading.RLock()
_scrapers: dict[tuple[str, str], Any] = {}
_providers: dict[str, Any] = {}

# Cancellation events for the shared-storage copy that runs after the
# downloader has already closed its tracker entry.  The tracker drops its own
# stop event when a download completes, so the export phase needs its own.
_EXPORT_LOCK = threading.Lock()
_export_cancels: dict[str, threading.Event] = {}


class MobileError(RuntimeError):
    """Raised for user-facing failures in the mobile API."""


def configure() -> None:
    """Switch the shared engine into headless (UI) mode.

    This disables Rich progress rendering and console-only output while keeping
    :class:`~StreamingCommunity.source.utils.tracker.DownloadTracker` updates
    available for the UI.
    """
    os.environ["STREAMINGCOMMUNITY_FORCE_YTDLP"] = "1"
    context_tracker.is_gui = True


def list_services() -> list[dict[str, Any]]:
    """Return the service chips plus the flow metadata the Android UI needs."""
    services: list[dict[str, Any]] = []
    for key, value in SERVICES.items():
        try:
            provider = _provider(key)
        except MobileError:
            # A provider that is not registered in this build must not take
            # the whole service list (and the app start-up) down with it.
            continue
        category = str(getattr(provider, "category", "") or "")
        labels = (
            _MANGA_LABELS
            if category == "Manga"
            else _BOOK_LABELS
            if category == "Books"
            else _VIDEO_LABELS
        )
        services.append(
            {
                "id": key,
                "label": value["label"],
                "category": category,
                "flow": str(getattr(provider, "flow", "episode")),
                "supports_seasons": bool(
                    getattr(provider, "supports_seasons", True)
                ),
                "requires_login": "requires_login" in value,
                **labels,
            }
        )
    return services


def _provider(service: str):
    """Return the TUI provider for *service* (single source of flow logic)."""
    if service not in SERVICES:
        raise MobileError(f"Unsupported service: {service}")

    with _LOCK:
        provider = _providers.get(service)
        if provider is None:
            from StreamingCommunity.cli.tui.providers import registry

            provider = registry.get(service)
            if provider is None:
                raise MobileError(f"Unsupported service: {service}")
            _providers[service] = provider
        return provider


_BASE_ENTRY_FIELDS = (
    "id",
    "name",
    "type",
    "year",
    "url",
    "imdb_id",
    "slug",
    "desc",
    "score",
)
_EXTRA_ENTRY_FIELDS = (
    "size",
    "provider_language",
    "tmdb_id",
    "authors",
    "extension",
    "image",
)


def _entry_payload(entry: Entries, provider: Any | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": entry.id,
        "name": entry.name or "",
        "type": entry.type or "film",
        "year": entry.year or "",
        "url": entry.url or "",
        "imdb_id": getattr(entry, "imdb_id", "") or "",
        "slug": entry.slug or "",
        "desc": entry.desc or "",
        "score": entry.score or "",
    }
    for field in _EXTRA_ENTRY_FIELDS:
        value = getattr(entry, field, None)
        if value not in (None, ""):
            payload[field] = value
    # Keep the anonymous EAPI /dl/<token> link across the Android payload
    # round-trip so downloading a search hit does not need a second detail
    # request (and still works when only the search mirror answered).
    download_url = getattr(entry, "_download_url", None)
    if download_url not in (None, ""):
        payload["_download_url"] = str(download_url)
    if provider is not None:
        # The Android UI uses this instead of guessing from ``type`` (anime
        # hits use TV/OVA/ONA while manga/books are their own media types).
        payload["series"] = bool(provider.is_series(entry))
        payload["category"] = str(getattr(provider, "category", "") or "")
    return payload


def _entry_from_payload(payload: dict[str, Any]) -> Entries:
    extras = {
        key: value
        for key, value in payload.items()
        if key not in _BASE_ENTRY_FIELDS and key not in ("series", "category")
    }
    return Entries(
        id=payload.get("id"),
        name=payload.get("name"),
        type=payload.get("type") or "film",
        url=payload.get("url"),
        year=payload.get("year") or "",
        imdb_id=payload.get("imdb_id") or "",
        slug=payload.get("slug") or "",
        desc=payload.get("desc") or "",
        score=payload.get("score") or "",
        **extras,
    )


def search(service: str, query: str, limit: int = 30) -> list[dict[str, Any]]:
    """Search a service and return JSON-friendly entries."""
    query = (query or "").strip()
    if not query:
        return []

    provider = _provider(service)
    try:
        entries = list(provider.search(query))[:limit]
    except Exception as exc:  # network / parsing errors become user-facing
        raise MobileError(f"Search failed: {exc}") from exc

    return [_entry_payload(entry, provider) for entry in entries]


def _scraper(service: str, entry: Entries):
    provider = _provider(service)
    key = (
        service,
        str(entry.url or getattr(entry, "slug", "") or entry.imdb_id or entry.id),
    )
    with _LOCK:
        scraper = _scrapers.get(key)
        if scraper is not None:
            return scraper

    # Scraper construction hits the network for some services (AnimeWorld),
    # so do not hold the global lock while it runs.
    scraper = provider.new_series_scraper(entry)

    with _LOCK:
        existing = _scrapers.get(key)
        if existing is not None:
            return existing
        _scrapers[key] = scraper
        return scraper


def _episode_payload(episode: Any, index: int, provider: Any) -> dict[str, Any]:
    labels = _MANGA_LABELS if getattr(provider, "category", "") == "Manga" else _VIDEO_LABELS
    return {
        "index": index + 1,
        "number": getattr(episode, "number", index + 1),
        "name": getattr(episode, "name", None)
        or f"{labels['episode']} {index + 1}",
    }


def get_details(service: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Return seasons/volumes and episodes/chapters for a series entry."""
    provider = _provider(service)
    entry = _entry_from_payload(payload)

    if not provider.is_series(entry) or not getattr(
        provider, "supports_seasons", True
    ):
        return {"type": "atomic", "name": entry.name, "seasons": []}

    try:
        scraper = _scraper(service, entry)
        seasons: list[dict[str, Any]] = []
        for season in provider.seasons(scraper):
            episodes = provider.episodes(scraper, season.number)
            seasons.append(
                {
                    "number": season.number,
                    "name": getattr(season, "name", "") or "",
                    "episodes": [
                        _episode_payload(episode, index, provider)
                        for index, episode in enumerate(episodes)
                    ],
                }
            )
    except Exception as exc:
        raise MobileError(f"Could not load episodes: {exc}") from exc

    return {"type": "series", "name": entry.name, "seasons": seasons}


def _media_type(entry: Entries, provider: Any | None = None) -> str:
    category = str(getattr(provider, "category", "") or "")
    if category == "Manga":
        return "Manga"
    if category == "Books":
        return "Libro"
    if provider is not None:
        return "Serie" if provider.is_series(entry) else "Film"
    return "Serie" if (entry.type or "film") == "tv" else "Film"


def _title(
    entry: Entries,
    season: int | None,
    episode: int | None,
    provider: Any | None = None,
) -> str:
    if season is None or episode is None:
        return entry.name or "Download"
    if provider is not None and getattr(provider, "category", "") == "Manga":
        return f"{entry.name or 'Manga'} V{season} C{episode}"
    return f"{entry.name or 'Series'} S{season}E{episode}"


def _export_download(download_id: str, path: str) -> tuple[str | None, bool]:
    """Copy the finished file to shared storage, reporting progress.

    Returns ``(published_path, cancelled)``.  ``published_path`` is ``None``
    when the export is disabled or failed (the private file is kept).
    Cancellation aborts the copy without touching the private file.
    """
    from StreamingCommunity.mobile.export import ExportCancelled, publish_download
    from StreamingCommunity.utils import internet_manager

    cancel_event = threading.Event()
    with _EXPORT_LOCK:
        _export_cancels[download_id] = cancel_event

    last_report = -1.0

    def on_progress(done: int, total: int) -> None:
        nonlocal last_report
        now = time.monotonic()
        finished = bool(total) and done >= total
        if not finished and now - last_report < 0.25:
            return
        last_report = now
        percent = (done / total * 100.0) if total else 0.0
        size = None
        if total:
            size = (
                f"{internet_manager.format_file_size(done)}/"
                f"{internet_manager.format_file_size(total)}"
            )
        download_tracker.update_export_progress(download_id, percent, size)

    try:
        published = publish_download(
            path,
            progress=on_progress,
            should_cancel=cancel_event.is_set,
        )
        return published, False
    except ExportCancelled:
        return None, True
    finally:
        with _EXPORT_LOCK:
            _export_cancels.pop(download_id, None)


def download(
    service: str,
    payload: dict[str, Any],
    season: int | None = None,
    episode: int | None = None,
    download_id: str | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Download a film, book, episode or chapter. Blocking: call from a thread."""
    provider = _provider(service)
    entry = _entry_from_payload(payload)
    download_id = download_id or uuid.uuid4().hex[:12]

    context_tracker.is_gui = True
    context_tracker.reset_download_result()
    context_tracker.download_id = download_id
    context_tracker.site_name = service
    context_tracker.media_type = _media_type(entry, provider)
    context_tracker.title = _title(entry, season, episode, provider)

    download_tracker.start_download(
        download_id,
        context_tracker.title,
        service,
        context_tracker.media_type,
    )
    download_tracker.update_status(download_id, "starting")

    if on_event:
        on_event({"event": "started", "download_id": download_id})

    result: Any = None
    error: str | None = None
    try:
        if (
            provider.flow == "episode"
            and season is not None
            and episode is not None
        ):
            scraper = _scraper(service, entry)
            # A fresh scraper may not have seasons/volumes cached yet; loading
            # them first makes downloads work without a prior get_details()
            # call (and is a no-op when they are cached).
            provider.seasons(scraper)
            episodes = provider.episodes(scraper, season)
            if not (1 <= episode <= len(episodes)):
                raise MobileError(
                    f"Episode {episode} is out of range (1-{len(episodes)})"
                )
            result = provider.download_episode(
                episodes[episode - 1], season, episode, scraper
            )
        else:
            result = provider.download_film(entry)
    except Exception as exc:
        error = str(exc)
        download_tracker.update_status(download_id, "failed")

    path: str | None = None
    stopped = False
    if isinstance(result, tuple):
        path = result[0]
        stopped = bool(result[1]) if len(result) > 1 else False
    elif isinstance(result, str):
        path = result

    success = bool(path) and not error and not stopped
    if not success and error is None:
        if stopped:
            error = "cancelled"
        elif not path:
            # Prefer the reason reported by the engine over a generic message.
            reported = context_tracker.download_errors
            error = reported[-1] if reported else "No downloadable stream found"

    # Android keeps downloads in the private directory (needed by ffmpeg);
    # move the finished file into Movies/StreamingCommunity so it is visible
    # to file managers and the gallery.  On failure the private copy is kept.
    exported = False
    export_cancelled = False
    if success and path:
        try:
            published, export_cancelled = _export_download(download_id, path)
        except Exception:
            published = None
        if published:
            path = published
            exported = True

    # yt-dlp already closes the tracker entry; this is a no-op in that case.
    download_tracker.complete_download(
        download_id,
        success=success,
        error="export_cancelled" if export_cancelled else error,
        path=path,
    )

    if on_event:
        on_event(
            {
                "event": "finished",
                "download_id": download_id,
                "success": success,
                "path": path,
                "exported": exported,
                "export_cancelled": export_cancelled,
                "error": error,
            }
        )

    return {
        "download_id": download_id,
        "success": success,
        "path": path,
        "exported": exported,
        "export_cancelled": export_cancelled,
        "stopped": stopped,
        "error": error,
    }


def download_state(download_id: str) -> dict[str, Any] | None:
    """Return the latest tracker snapshot for a download (UI polling)."""
    for item in download_tracker.get_active_downloads():
        if item.get("id") == download_id:
            return item
    for item in download_tracker.get_history():
        if item.get("id") == download_id:
            return item
    return None


def cancel(download_id: str) -> None:
    download_tracker.request_stop(download_id)
    with _EXPORT_LOCK:
        event = _export_cancels.get(download_id)
    if event is not None:
        event.set()


def history(limit: int = 20) -> list[dict[str, Any]]:
    return download_tracker.get_history()[:limit]


def clear_cache() -> None:
    """Drop cached service modules/scrapers (e.g. after changing the domain)."""
    with _LOCK:
        _scrapers.clear()
        _providers.clear()
