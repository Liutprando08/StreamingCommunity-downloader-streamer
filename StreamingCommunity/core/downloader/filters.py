# 29.11.26 - Map the N_m3u8DL-RE style select_* filters to yt-dlp formats.
"""Helpers shared by the yt-dlp download engine.

The rest of the project (and every existing ``Conf/config.json``) uses the
N_m3u8DL-RE selection syntax::

    select_audio:    lang='ita|eng':for=best
    select_subtitle: lang='ita|eng':for=all
    select_video:    res=1080:for=best

These helpers translate that syntax to yt-dlp format dictionaries so adding a
language or a subtitle in the configuration actually adds it to the download.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

# N_m3u8DL-RE filter keys we understand. Anything else (for example a raw
# yt-dlp selector such as ``bv*[height<=1080]``) is left to yt-dlp.
_KNOWN_KEYS = {
    "for",
    "lang",
    "name",
    "id",
    "role",
    "res",
    "height",
    "width",
    "bwmin",
    "bwmax",
    "codecs",
    "frame",
    "segsmin",
    "segsmax",
    "ch",
    "range",
    "url",
    "plistdurmin",
    "plistdurmax",
}


def parse_filter(filter_value: Any) -> dict[str, str]:
    """Parse ``key=value:key=value`` into a lower-cased dictionary.

    Values may be wrapped in single or double quotes, matching the syntax used
    by N_m3u8DL-RE. Empty values are ignored.
    """
    parsed: dict[str, str] = {}
    if filter_value is None:
        return parsed

    for part in str(filter_value).split(":"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip().lower()
        value = value.strip().strip("'\"")
        if key and value:
            parsed[key] = value
    return parsed


def is_raw_selector(filter_value: Any) -> bool:
    """Return True when the value looks like a native yt-dlp selector."""
    value = str(filter_value or "").strip()
    if not value:
        return False
    if any(token in value for token in ("[", "]", "+", "/")):
        return True
    return any(key not in _KNOWN_KEYS for key in parse_filter(value))


def split_languages(value: str | None) -> list[str]:
    """Split ``ita|eng|Ita`` into a list, dropping empty entries."""
    if not value:
        return []
    return [item.strip() for item in str(value).split("|") if item.strip()]


def matches_language(value: str, patterns: Iterable[str]) -> bool:
    """Case-insensitive match following N_m3u8DL-RE semantics.

    A pattern matches when it equals the value or is contained in it, so
    ``ita`` also matches ``forced-ita`` and ``English`` matches ``eng`` when
    the extractor exposes the display name.
    """
    lowered = (value or "").lower()
    if not lowered:
        return False
    return any(pattern.lower() in lowered for pattern in patterns if pattern)


def _format_language(fmt: dict[str, Any]) -> str:
    return str(
        fmt.get("language")
        or fmt.get("format_note")
        or fmt.get("format_id")
        or ""
    )


def _format_name(fmt: dict[str, Any]) -> str:
    return str(fmt.get("format_note") or fmt.get("format_id") or "")


def _quality_key(fmt: dict[str, Any]) -> tuple[float, float, float, float]:
    return (
        float(fmt.get("height") or 0),
        float(fmt.get("width") or 0),
        float(fmt.get("tbr") or fmt.get("abr") or 0),
        float(fmt.get("quality") or 0),
    )


def _audio_quality_key(fmt: dict[str, Any]) -> tuple[float, float, float]:
    return (
        float(fmt.get("tbr") or fmt.get("abr") or 0),
        float(fmt.get("audio_channels") or fmt.get("channels") or 0),
        float(fmt.get("quality") or 0),
    )


def is_audio(fmt: dict[str, Any]) -> bool:
    return fmt.get("acodec") != "none" and fmt.get("vcodec") == "none"


def is_video(fmt: dict[str, Any]) -> bool:
    return fmt.get("vcodec") != "none" and fmt.get("acodec") == "none"


def is_combined(fmt: dict[str, Any]) -> bool:
    return fmt.get("vcodec") != "none" and fmt.get("acodec") != "none"


def _selection_count(for_value: str, default: int = 1) -> int | None:
    """Return how many formats ``for=`` asks for.

    ``None`` means "all"; an integer means the first N tracks.
    """
    value = (for_value or "best").strip().lower()
    if value in ("all", "a"):
        return None
    match = re.fullmatch(r"(?:best|worst)(\d+)?", value)
    if match:
        return int(match.group(1) or default)
    return default


def _is_worst(for_value: str) -> bool:
    return str(for_value or "").strip().lower().startswith("worst")


def select_video(
    formats: list[dict[str, Any]], filter_value: Any
) -> dict[str, Any] | None:
    """Pick one video format using ``select_video``."""
    videos = [fmt for fmt in formats if is_video(fmt)]
    if not videos:
        videos = [fmt for fmt in formats if fmt.get("vcodec") != "none"]
    if not videos:
        return None

    parsed = parse_filter(filter_value)
    for_value = parsed.get("for", "best")
    candidates = videos

    raw_value = str(filter_value or "").strip()
    if raw_value.isdigit() and "res" not in parsed:
        wanted = int(raw_value)
        matching = [
            fmt
            for fmt in candidates
            if (fmt.get("height") or 0) <= wanted
        ]
        if matching:
            candidates = matching

    if "res" in parsed:
        raw = parsed["res"].strip()
        minimum = raw.endswith("*")
        target = raw.rstrip("*")
        try:
            wanted = int(target)
        except ValueError:
            wanted = None
        if wanted:
            matching = [
                fmt
                for fmt in candidates
                if (fmt.get("height") == wanted or fmt.get("width") == wanted)
            ]
            if minimum:
                matching = [
                    fmt
                    for fmt in candidates
                    if (fmt.get("height") or 0) >= wanted
                    or (fmt.get("width") or 0) >= wanted
                ]
            if matching:
                candidates = matching

    for key in ("height", "width"):
        if key in parsed:
            try:
                wanted = int(parsed[key])
            except ValueError:
                continue
            matching = [fmt for fmt in candidates if fmt.get(key) == wanted]
            if matching:
                candidates = matching

    for key, compare in (("bwmin", lambda value, wanted: value >= wanted),
                         ("bwmax", lambda value, wanted: value <= wanted)):
        if key not in parsed:
            continue
        try:
            wanted = float(parsed[key])
        except ValueError:
            continue
        matching = [
            fmt
            for fmt in candidates
            if compare(float(fmt.get("tbr") or fmt.get("vbr") or 0), wanted)
        ]
        if matching:
            candidates = matching

    if "codecs" in parsed:
        pattern = parsed["codecs"]
        matching = [
            fmt
            for fmt in candidates
            if re.search(pattern, str(fmt.get("vcodec") or ""), re.IGNORECASE)
        ]
        if matching:
            candidates = matching

    candidates = sorted(candidates, key=_quality_key, reverse=not _is_worst(for_value))
    if _selection_count(for_value, 1) is None:
        return candidates[0] if candidates else None
    return candidates[0]


def select_audio(
    formats: list[dict[str, Any]], filter_value: Any
) -> list[dict[str, Any]]:
    """Pick audio formats using ``select_audio``.

    ``for=all`` (and ``for=bestN``) returns several tracks, which is what makes
    adding a language in the configuration add that language to the output.
    """
    audios = [fmt for fmt in formats if is_audio(fmt)]
    if not audios:
        return []

    parsed = parse_filter(filter_value)
    for_value = parsed.get("for", "best")
    candidates = audios

    lang_patterns = split_languages(parsed.get("lang"))
    name_patterns = split_languages(parsed.get("name"))
    id_patterns = split_languages(parsed.get("id"))
    language_filter_matched = False

    if lang_patterns:
        matching = [
            fmt
            for fmt in candidates
            if matches_language(_format_language(fmt), lang_patterns)
        ]
        if matching:
            candidates = matching
            language_filter_matched = True
    if name_patterns:
        candidates = [
            fmt
            for fmt in candidates
            if matches_language(_format_name(fmt), name_patterns)
        ]
    if id_patterns:
        candidates = [
            fmt
            for fmt in candidates
            if matches_language(str(fmt.get("format_id") or ""), id_patterns)
        ]
    if "role" in parsed:
        role = parsed["role"].lower()
        candidates = [
            fmt
            for fmt in candidates
            if role in str(fmt.get("role") or "").lower()
        ]

    # Never return an empty audio selection when the playlist has audio: a
    # missing language should fall back to the best available track.
    if not candidates:
        candidates = audios

    candidates = sorted(candidates, key=_audio_quality_key, reverse=not _is_worst(for_value))

    # ``for=best`` traditionally means "the single best track". Users often
    # add a second language to the ``lang`` list and expect it to be added,
    # though. When every candidate exposes a real language code, keep the best
    # track of each language instead of dropping all but one. A single
    # language (the default Italian list) still yields one track.
    if (
        language_filter_matched
        and str(for_value).strip().lower() == "best"
        and all(fmt.get("language") for fmt in candidates)
    ):
        per_language: dict[str, dict[str, Any]] = {}
        for fmt in candidates:
            key = str(fmt.get("language")).lower()
            per_language.setdefault(key, fmt)
        if len(per_language) > 1:
            return list(per_language.values())

    count = _selection_count(for_value, 1)
    return list(candidates if count is None else candidates[:count])


def subtitle_name(available: dict[str, Any], language: str) -> str:
    """Best display name for a subtitle language."""
    formats = available.get(language) or []
    if isinstance(formats, dict):
        formats = [formats]
    for fmt in formats:
        if not isinstance(fmt, dict):
            continue
        name = fmt.get("name") or fmt.get("format_note")
        if name:
            return str(name)
    return str(language)


def subtitle_languages(
    available: dict[str, Any], filter_value: Any
) -> list[str]:
    """Return the subtitle languages that match ``select_subtitle``.

    ``select_subtitle: "false"`` disables subtitles. ``for=all`` selects every
    matching language; ``for=best``/``for=bestN`` limits the result.
    """
    if not available:
        return []

    raw = str(filter_value or "").strip()
    if raw.lower() in ("false", "none", "off", "0", "disabled"):
        return []

    parsed = parse_filter(raw)
    for_value = parsed.get("for", "all")
    lang_patterns = split_languages(parsed.get("lang"))
    name_patterns = split_languages(parsed.get("name"))

    if lang_patterns:
        languages = [
            language
            for language in available
            if matches_language(language, lang_patterns)
            or matches_language(subtitle_name(available, language), lang_patterns)
        ]
    elif name_patterns:
        languages = [
            language
            for language in available
            if matches_language(subtitle_name(available, language), name_patterns)
            or matches_language(language, name_patterns)
        ]
    else:
        languages = list(available)

    if _is_worst(for_value):
        languages = list(reversed(languages))
    count = _selection_count(for_value, 1)
    return list(languages if count is None else languages[:count])
