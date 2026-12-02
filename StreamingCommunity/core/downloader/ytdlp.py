# 26.11.26 - yt-dlp download engine for HLS and progressive (MP4) streams

from __future__ import annotations

import logging
import os
import re
import tempfile
from typing import Any, Callable
from urllib.parse import urljoin

import yt_dlp
from yt_dlp.utils import DownloadCancelled, DownloadError

# Internal utilities
from StreamingCommunity.core.ui.bar_manager import DownloadBarManager
from StreamingCommunity.source.utils.tracker import context_tracker, download_tracker
from StreamingCommunity.utils import config_manager, internet_manager, os_manager
from StreamingCommunity.utils.console.shared import console
from StreamingCommunity.utils.http_client import create_client, get_headers

from .filters import (
    is_audio,
    is_combined,
    is_raw_selector,
    select_audio,
    select_video,
    subtitle_languages,
)

# Config
EXTENSION_OUTPUT = config_manager.config.get("PROCESS", "extension")
SKIP_DOWNLOAD = config_manager.config.get_bool("DOWNLOAD", "skip_download")
REFRESH_RETRIES = config_manager.config.get_int(
    "DOWNLOAD", "hls_refresh_retry", default=3
)
logger = logging.getLogger(__name__)


def _cfg(section: str, key: str, default: Any = None) -> Any:
    try:
        return config_manager.config.get(section, key, default=default)
    except (ValueError, KeyError):
        return default


def _cfg_int(section: str, key: str, default: int = 0) -> int:
    try:
        return config_manager.config.get_int(section, key, default=default)
    except (ValueError, KeyError):
        return default


def _cfg_bool(section: str, key: str, default: bool = False) -> bool:
    try:
        return config_manager.config.get_bool(section, key, default=default)
    except (ValueError, KeyError):
        return default


def _best_fallback(formats: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Best format that already carries both video and audio."""
    combined = [fmt for fmt in formats if is_combined(fmt)]
    if combined:
        return max(
            combined,
            key=lambda fmt: (
                float(fmt.get("height") or 0),
                float(fmt.get("tbr") or 0),
            ),
        )
    videos = [fmt for fmt in formats if fmt.get("vcodec") != "none"]
    if videos:
        return max(
            videos,
            key=lambda fmt: (
                float(fmt.get("height") or 0),
                float(fmt.get("tbr") or 0),
            ),
        )
    audios = [fmt for fmt in formats if is_audio(fmt)]
    if audios:
        return max(audios, key=lambda fmt: float(fmt.get("tbr") or 0))
    return formats[-1] if formats else None


def _proxy() -> str | None:
    if not _cfg_bool("REQUESTS", "use_proxy", False):
        return None
    try:
        proxies = config_manager.config.get_dict("REQUESTS", "proxy") or {}
    except (ValueError, KeyError):
        return None
    if not isinstance(proxies, dict):
        return None
    return proxies.get("https") or proxies.get("http") or None


def _patch_android_ffmpeg(native_dir: str) -> str | None:
    """Point yt-dlp at the APK's ``libffmpeg.so`` / ``libffprobe.so``.

    yt-dlp looks for executables named ``ffmpeg``/``ffprobe``.  Android stores
    native libraries in ``nativeLibraryDir`` with a ``lib*.so`` name, so the
    post-processor is patched to return the real paths.  Version and feature
    detection is left to yt-dlp: it runs ``<path> -bsfs`` once and expects the
    version as a string, so overriding it would break ``check_version``.
    """
    ffmpeg_so = os.path.join(native_dir, "libffmpeg.so")
    if not os.path.isfile(ffmpeg_so):
        return None

    ffprobe_so = os.path.join(native_dir, "libffprobe.so")
    paths = {"ffmpeg": ffmpeg_so}
    if os.path.isfile(ffprobe_so):
        paths["ffprobe"] = ffprobe_so

    try:
        from yt_dlp.postprocessor import ffmpeg as ytdlp_ffmpeg
    except Exception:
        # Older/newer yt-dlp layouts: fall back to ffmpeg_location below.
        return ffmpeg_so

    processor = ytdlp_ffmpeg.FFmpegPostProcessor
    processor._determine_executables = lambda self: dict(paths)

    if "ffprobe" not in paths:
        # yt-dlp would call the original method with ``path=None`` and crash
        # inside ``Popen``; report the probe as unavailable instead.
        original_get_version = processor._get_ffmpeg_version

        def _get_ffmpeg_version(self, prog):
            if prog not in paths:
                return None, {}
            return original_get_version(self, prog)

        processor._get_ffmpeg_version = _get_ffmpeg_version

    return ffmpeg_so


# Android: the app process has no usable stderr for child processes.  Python's
# streams are redirected to logcat by python-for-android, but ffmpeg inherits
# the raw file descriptor, which points at /dev/null.  Without this capture a
# failing ffmpeg only reports an exit code and the reason (TLS error, HTTP 403,
# unrecognised playlist...) is lost.
ANDROID_FFMPEG_STDERR = os.path.join(
    os.environ.get("ANDROID_PRIVATE") or tempfile.gettempdir(),
    "ytdlp-ffmpeg-stderr.log",
)


def _reset_ffmpeg_stderr_log() -> None:
    try:
        with open(ANDROID_FFMPEG_STDERR, "wb"):
            pass
    except OSError:
        pass


def _install_ffmpeg_stderr_capture() -> None:
    """Mirror the stderr of yt-dlp's external downloaders into a file."""
    from yt_dlp.downloader import external

    if getattr(external.Popen, "_sc_captures_stderr", False):
        return

    base_popen = external.Popen

    class _CapturingPopen(base_popen):  # type: ignore[misc, valid-type]
        _sc_captures_stderr = True

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._sc_stderr_handle = None
            if kwargs.get("stderr") is None:
                try:
                    self._sc_stderr_handle = open(
                        ANDROID_FFMPEG_STDERR, "ab", buffering=0
                    )
                    kwargs["stderr"] = self._sc_stderr_handle
                except OSError:
                    self._sc_stderr_handle = None
            super().__init__(*args, **kwargs)

        def _sc_close_stderr(self) -> None:
            handle, self._sc_stderr_handle = self._sc_stderr_handle, None
            if handle is not None:
                handle.close()

        def wait(self, *args: Any, **kwargs: Any) -> Any:
            try:
                return super().wait(*args, **kwargs)
            finally:
                self._sc_close_stderr()

        def communicate(self, *args: Any, **kwargs: Any) -> Any:
            try:
                return super().communicate(*args, **kwargs)
            finally:
                self._sc_close_stderr()

        def __exit__(self, *exc_info: Any) -> Any:
            try:
                return super().__exit__(*exc_info)
            finally:
                self._sc_close_stderr()

    external.Popen = _CapturingPopen


def _dump_ffmpeg_stderr(limit: int = 40) -> None:
    """Print the tail of the captured ffmpeg output (logcat on Android)."""
    try:
        with open(ANDROID_FFMPEG_STDERR, encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()[-limit:]
    except OSError:
        return
    for line in lines:
        print(f"[ffmpeg] {line}")


def _ffmpeg_path() -> str | None:
    if os.environ.get("ANDROID_ARGUMENT"):
        try:
            from jnius import autoclass

            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            native_dir = activity.getApplicationInfo().nativeLibraryDir
            patched = _patch_android_ffmpeg(native_dir)

            if patched:
                current = os.environ.get("LD_LIBRARY_PATH")
                os.environ["LD_LIBRARY_PATH"] = (
                    f"{native_dir}{os.pathsep}{current}" if current else native_dir
                )
                return patched
            logger.warning("libffmpeg.so not found in %s", native_dir)
        except Exception:
            logger.exception("failed to configure the bundled ffmpeg")

    try:
        from StreamingCommunity.setup import get_ffmpeg_path

        return get_ffmpeg_path()
    except Exception:
        return None


class YTDLP_Downloader:
    """Download an HLS playlist or a progressive URL with yt-dlp.

    The public interface mirrors :class:`HLS_Downloader`: ``start()`` returns
    ``(path, kill_handler)``. ``playlist_resolver`` is used to mint a fresh
    signed playlist URL when the current one expires mid-download.
    """

    def __init__(
        self,
        url: str,
        output_path: str | None = None,
        headers: dict[str, str] | None = None,
        audio_only: bool = False,
        playlist_resolver: Callable[[], str | None] | None = None,
        download_id: str | None = None,
        site_name: str | None = None,
        is_hls: bool = True,
    ):
        self.url = str(url).strip()
        self.playlist_resolver = playlist_resolver
        self.custom_headers = headers if headers is not None else get_headers()
        self.audio_only = audio_only
        self.is_hls = is_hls

        if not output_path:
            output_path = f"download.{EXTENSION_OUTPUT}"

        self.output_path = os_manager.get_sanitize_path(output_path)
        if not os.path.splitext(self.output_path)[1]:
            self.output_path += f".{EXTENSION_OUTPUT}"

        self.output_ext = (
            os.path.splitext(self.output_path)[1].lstrip(".").lower()
            or EXTENSION_OUTPUT
        )

        # Tracking IDs - fall back to the current context like the other engines.
        self.download_id = download_id or context_tracker.download_id
        self.site_name = site_name or context_tracker.site_name

        self.file_already_exists = os.path.exists(self.output_path)
        self.error: str | None = None
        # Populated by ``extract_info`` so subtitles can be resolved after the
        # video/audio merge. ``_active_ydl`` lets the format selector reuse
        # yt-dlp for advanced native selectors.
        self._last_info: dict[str, Any] | None = None
        self._active_ydl: Any = None

    def start(self) -> tuple[str | None, bool]:
        """Run the download and return ``(output_path, cancelled)``."""
        if self.file_already_exists:
            console.print("[yellow]File already exists.")
            return self.output_path, False

        if SKIP_DOWNLOAD:
            console.print("[yellow]Skipping download as per configuration.")
            return self.output_path, False

        os.makedirs(os.path.dirname(self.output_path) or ".", exist_ok=True)

        if self.download_id:
            download_tracker.update_status(self.download_id, "downloading")

        console.print("[dim]Starting yt-dlp download ...")

        attempts = 0
        while True:
            attempts += 1
            try:
                self._download_once()
                break

            except DownloadCancelled:
                console.print("[yellow]Download cancelled.")
                self._complete(False, "cancelled")
                return None, True

            except KeyboardInterrupt:
                console.print("[yellow]Download interrupted.")
                self._complete(False, "cancelled")
                return None, True

            except DownloadError as exc:
                reason = str(exc) or exc.__class__.__name__
                if os.environ.get("ANDROID_ARGUMENT"):
                    _dump_ffmpeg_stderr()
                if self.playlist_resolver is not None and attempts <= REFRESH_RETRIES:
                    fresh = self._resolve_fresh_playlist()
                    if fresh and fresh != self.url:
                        console.print(
                            f"[yellow]Download failed ({reason}). Refreshing the "
                            f"playlist URL and retrying "
                            f"({attempts}/{REFRESH_RETRIES})..."
                        )
                        self.url = fresh
                        continue

                self.error = reason
                console.print(f"[red]Download failed: {reason}")
                self._complete(False, reason)
                return None, False

            except Exception as exc:
                self.error = str(exc)
                logger.exception("yt-dlp download failed")
                console.print(f"[red]Download failed: {exc}")
                self._complete(False, str(exc))
                return None, False

        final_path = self._find_output()
        if not final_path:
            reason = "Downloaded file not found"
            console.print(f"[red]{reason}")
            self._complete(False, reason)
            return None, False

        self._apply_subtitles(final_path)
        self._print_summary(final_path)
        self._complete(True, None, final_path)
        return final_path, False

    def _download_once(self) -> None:
        if os.environ.get("ANDROID_ARGUMENT"):
            _reset_ffmpeg_stderr_log()
            try:
                _install_ffmpeg_stderr_capture()
            except Exception:
                logger.debug("ffmpeg stderr capture unavailable", exc_info=True)
        with DownloadBarManager(self.download_id) as bar_mgr:
            bar_mgr.add_prebuilt_tasks([("video", "Video")])
            with yt_dlp.YoutubeDL(self._build_options(bar_mgr)) as ydl:  # type: ignore[arg-type]
                self._active_ydl = ydl
                try:
                    self._last_info = ydl.extract_info(self.url, download=True)  # type: ignore[arg-type]
                finally:
                    self._active_ydl = None

    def _format_selector(self) -> Any:
        """Return the yt-dlp format selector.

        A custom ``DOWNLOAD.ytdlp_format`` is passed through untouched. The
        default is a callable so the N_m3u8-style ``select_video`` and
        ``select_audio`` filters can select several tracks (for example every
        language listed in ``select_audio``).
        """
        custom = str(_cfg("DOWNLOAD", "ytdlp_format", "") or "").strip()
        if custom:
            return custom
        return self._select_streams

    def _select_with_ytdlp(
        self, formats: list[dict[str, Any]], selector: str
    ) -> list[dict[str, Any]]:
        """Let yt-dlp evaluate an advanced native selector."""
        ydl = self._active_ydl
        if ydl is None:
            return []
        try:
            built = ydl.build_format_selector(selector)
            return list(ydl._select_formats(formats, built))
        except Exception:
            logger.debug(
                "Could not evaluate yt-dlp selector %r", selector, exc_info=True
            )
            return []

    def _select_streams(self, ctx: dict[str, Any]) -> list[dict[str, Any]]:
        """Choose video and every requested audio track from the extracted info."""
        formats = list(ctx.get("formats") or [])
        if not formats:
            return []

        if self.audio_only:
            selected = select_audio(formats, _cfg("DOWNLOAD", "select_audio", ""))
            if selected:
                return self._merge_selected(formats, selected)
            fallback = _best_fallback(formats)
            return [fallback] if fallback else []

        selected: list[dict[str, Any]] = []
        select_video_value = str(_cfg("DOWNLOAD", "select_video", "best") or "best")

        if is_raw_selector(select_video_value):
            picked = self._select_with_ytdlp(formats, select_video_value)
            if picked:
                # A native selector that already includes audio is authoritative.
                if any(is_audio(fmt) or is_combined(fmt) for fmt in picked):
                    return picked
                selected.extend(picked[:1])

        if not selected:
            video = select_video(formats, select_video_value)
            if video is not None:
                selected.append(video)

        audios = select_audio(formats, _cfg("DOWNLOAD", "select_audio", ""))
        if audios:
            selected.extend(audios)
        elif selected and not is_combined(selected[0]):
            # No separate audio rendition: prefer a format that already has audio.
            fallback = _best_fallback(formats)
            if fallback is not None:
                selected = [fallback]

        if not selected:
            fallback = _best_fallback(formats)
            if fallback is not None:
                selected = [fallback]

        # Keep the order but drop duplicate format ids.
        unique: list[dict[str, Any]] = []
        seen: set[Any] = set()
        for fmt in selected:
            key = fmt.get("format_id")
            if key in seen:
                continue
            seen.add(key)
            unique.append(fmt)
        return self._merge_selected(formats, unique)

    def _merge_selected(
        self, formats: list[dict[str, Any]], selected: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Ask yt-dlp to merge the selected formats into one download.

        Returning a flat list from the format callable makes yt-dlp download
        every entry separately; a single dict with ``requested_formats`` makes
        it download all tracks and merge them into the output file. Format ids
        are sanitized by yt-dlp (no ``+``, ``/`` or brackets), so they can be
        joined with ``+`` safely.
        """
        if len(selected) <= 1:
            return selected

        format_ids = [str(fmt.get("format_id")) for fmt in selected]
        if any(not format_id or format_id == "None" for format_id in format_ids):
            return selected

        merged = self._select_with_ytdlp(formats, "+".join(format_ids))
        return merged or selected

    def _apply_subtitles(self, output_path: str) -> None:
        """Download the configured subtitle languages and mux them in.

        yt-dlp exposes HLS subtitle renditions, but some sites return a nested
        m3u8 playlist instead of a direct WebVTT file. The playlist is resolved
        here so the subtitles are real text, then ``join_subtitles`` adds them
        to the output (or they stay next to it when ``merge_subtitle`` is off).
        """
        if self.audio_only or not output_path:
            return

        info = self._last_info or {}
        subtitles = info.get("subtitles") or {}
        if not subtitles:
            return

        languages = subtitle_languages(
            subtitles, _cfg("DOWNLOAD", "select_subtitle", "")
        )
        if not languages:
            return

        downloaded: list[dict[str, str]] = []
        for language in languages:
            item = self._download_subtitle(
                output_path, language, subtitles.get(language) or []
            )
            if item:
                downloaded.append(item)

        if not downloaded:
            return

        if not _cfg_bool("PROCESS", "merge_subtitle", True):
            return

        try:
            from StreamingCommunity.core.processors import join_subtitles

            merged, _ = join_subtitles(output_path, downloaded, output_path)
        except Exception as exc:
            logger.warning("Could not merge subtitles: %s", exc)
            return

        if not merged:
            return

        for item in downloaded:
            try:
                os.remove(item["path"])
            except OSError:
                pass

    def _download_subtitle(
        self, output_path: str, language: str, formats: list[dict[str, Any]]
    ) -> dict[str, str] | None:
        if not formats:
            return None

        # Prefer a direct subtitle file; HLS renditions are resolved anyway.
        def sort_key(fmt: dict[str, Any]) -> int:
            ext = str(fmt.get("ext") or "").lower()
            return 0 if ext in ("vtt", "srt", "ass") else 1

        chosen = sorted(formats, key=sort_key)[0]
        url = chosen.get("url")
        if not url:
            return None

        headers = dict(self.custom_headers or {})
        for key, value in (chosen.get("http_headers") or {}).items():
            if value:
                headers[key] = value

        try:
            content = self._fetch_subtitle_content(str(url), headers)
        except Exception as exc:
            logger.warning("Could not download subtitle %s: %s", language, exc)
            return None

        if not content.strip():
            return None

        extension = self._subtitle_extension(content, chosen.get("ext"))
        stem = os.path.splitext(output_path)[0]
        safe_language = re.sub(r"[^\w.-]+", "_", str(language)) or "und"
        subtitle_path = f"{stem}.{safe_language}{extension}"
        with open(subtitle_path, "w", encoding="utf-8") as file:
            file.write(content)

        return {
            "path": subtitle_path,
            "name": str(language),
            "language": str(language),
        }

    def _fetch_subtitle_content(self, url: str, headers: dict[str, str]) -> str:
        with create_client(headers=headers) as client:
            response = client.get(url)
            response.raise_for_status()
            text = response.text

        if text.lstrip().startswith("#EXTM3U"):
            return self._resolve_hls_subtitle(text, url, headers)
        return text

    def _resolve_hls_subtitle(
        self, playlist: str, base_url: str, headers: dict[str, str]
    ) -> str:
        segment_urls = [
            urljoin(base_url, line.strip())
            for line in playlist.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        if not segment_urls:
            return playlist

        parts: list[str] = []
        with create_client(headers=headers) as client:
            for segment_url in segment_urls:
                response = client.get(segment_url)
                response.raise_for_status()
                parts.append(response.text)

        return self._merge_subtitle_parts(parts)

    @staticmethod
    def _merge_subtitle_parts(parts: list[str]) -> str:
        """Concatenate WebVTT segments, dropping duplicated headers."""
        if not parts:
            return ""
        if len(parts) == 1:
            return parts[0]

        merged: list[str] = []
        for index, part in enumerate(parts):
            text = part.replace("\r\n", "\n").strip("\ufeff\n")
            if index and text.lstrip().upper().startswith("WEBVTT"):
                lines = text.split("\n")
                cursor = 1
                while cursor < len(lines) and lines[cursor].strip():
                    cursor += 1
                text = "\n".join(lines[cursor + 1 :]).strip()
            if text:
                merged.append(text)
        return "\n\n".join(merged)

    @staticmethod
    def _subtitle_extension(content: str, hint: Any) -> str:
        if content.lstrip()[:16].upper().startswith("WEBVTT"):
            return ".vtt"
        if re.search(r"\d{2}:\d{2}:\d{2},\d{3}\s*-->", content):
            return ".srt"
        if "srt" in str(hint or "").lower():
            return ".srt"
        return ".vtt"

    def _build_options(self, bar_mgr: DownloadBarManager) -> dict[str, Any]:
        stem = os.path.splitext(self.output_path)[0].replace("%", "%%")
        headers = {
            key: value for key, value in (self.custom_headers or {}).items() if value
        }
        is_android = bool(os.environ.get("ANDROID_ARGUMENT"))
        options: dict[str, Any] = {
            "verbose": True,
            "format": self._format_selector(),
            "allow_multiple_audio_streams": True,
            "outtmpl": f"{stem}.%(ext)s",
            "noplaylist": True,
            # yt-dlp maps ``quiet`` to ffmpeg's ``-loglevel quiet``.  On Android
            # that silences the only explanation we would ever get for a failed
            # external download (exit code 183 is AVERROR_INVALIDDATA, i.e. "no
            # clue" without ffmpeg's stderr).  Keep yt-dlp's own output quiet via
            # the logger, but let ffmpeg log (verbose, since ``verbose`` below
            # is enabled) into the stderr capture.
            "quiet": not is_android,
            "no_warnings": True,
            "noprogress": True,
            "retries": max(1, _cfg_int("DOWNLOAD", "retry_count", 30)),
            "fragment_retries": max(1, _cfg_int("DOWNLOAD", "retry_count", 30)),
            "concurrent_fragment_downloads": 2
            if is_android
            else max(1, _cfg_int("DOWNLOAD", "thread_count", 8)),
            "http_headers": headers,
            "progress_hooks": [lambda data: self._progress_hook(bar_mgr, data)],
            "socket_timeout": 10
            if is_android
            else max(1, _cfg_int("REQUESTS", "timeout", 30)),
            "nopart": is_android,
        }

        if headers:
            user_agent = headers.get("User-Agent") or headers.get("user-agent")
            if user_agent:
                options["user_agent"] = user_agent

        if is_android and self.is_hls:
            # ffmpeg >= 7.1 enables ``extension_picky`` by default and rejects
            # HLS segments whose URL does not look like a media file.  The
            # vixsrc CDN serves MPEG-TS behind ``.../0000-0500.html`` URLs, so
            # ffmpeg aborts with AVERROR_INVALIDDATA (exit code 183).  Disable
            # the heuristic for every input; it is an HLS-demuxer option only.
            picky_off = ["-extension_picky", "0"]
            options["external_downloader_args"] = {
                "ffmpeg_i1": list(picky_off),
                "ffmpeg_i": list(picky_off),
            }

        if not self.audio_only:
            # Force the requested container even for single-format HLS streams.
            options["merge_output_format"] = self.output_ext
            options["remux_video"] = self.output_ext

        proxy = _proxy()
        if proxy:
            options["proxy"] = proxy

        if not _cfg_bool("REQUESTS", "verify", True):
            options["nocheckcertificate"] = True

        ffmpeg_path = _ffmpeg_path()
        if ffmpeg_path:
            options["ffmpeg_location"] = ffmpeg_path

        class _YtdlpLogger:
            def debug(self, msg: str) -> None:
                # Keep the external-downloader command line: it carries the URL
                # handed to ffmpeg, which is what we need to diagnose failures.
                if msg.startswith("[debug] ffmpeg command line"):
                    print(f"[yt-dlp] {msg}")
                elif not msg.startswith("[debug] "):
                    print(f"[yt-dlp] {msg}")

            def warning(self, msg: str) -> None:
                print(f"[yt-dlp WARN] {msg}")

            def error(self, msg: str) -> None:
                print(f"[yt-dlp ERROR] {msg}")

        options["logger"] = _YtdlpLogger()
        return options

    def _progress_hook(self, bar_mgr: DownloadBarManager, data: dict[str, Any]) -> None:
        if self.download_id and download_tracker.is_stopped(self.download_id):
            raise DownloadCancelled("cancelled by user")

        status = data.get("status")
        if status == "downloading":
            downloaded = data.get("downloaded_bytes") or 0
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            speed = data.get("speed") or 0.0
            eta = data.get("eta")

            percent = (downloaded / total * 100.0) if total else 0.0
            size = (
                f"{internet_manager.format_file_size(downloaded)}/"
                f"{internet_manager.format_file_size(total) if total else '??'}"
            )
            speed_text = (
                internet_manager.format_transfer_speed(float(speed))
                if speed
                else "0B/s"
            )
            duration = internet_manager.format_time(eta) if eta is not None else "--"

            payload: dict[str, Any] = {
                "task_key": "video",
                "label": "Video",
                "pct": percent,
                "speed": speed_text,
                "size": size,
                "duration": duration,
            }

            fragment_index = data.get("fragment_index")
            fragment_count = data.get("fragment_count")
            if fragment_index is not None and fragment_count:
                payload["segments"] = f"{fragment_index}/{fragment_count}"

            bar_mgr.handle_progress_line(payload)

        elif status == "finished":
            bar_mgr.handle_progress_line(
                {
                    "task_key": "video",
                    "label": "Video",
                    "pct": 100,
                    "speed": "0B/s",
                    "size": "",
                    "duration": "00:00",
                }
            )

    def _resolve_fresh_playlist(self) -> str | None:
        if self.playlist_resolver is None:
            return None
        try:
            fresh = self.playlist_resolver()
        except Exception as exc:
            logger.error("Playlist refresh failed: %s", exc)
            return None
        return str(fresh).strip() if fresh else None

    def _find_output(self) -> str | None:
        """Locate the produced file, tolerating yt-dlp extension choices."""
        if os.path.exists(self.output_path):
            return self.output_path

        directory = os.path.dirname(self.output_path) or "."
        stem = os.path.basename(os.path.splitext(self.output_path)[0])

        try:
            names = os.listdir(directory)
        except OSError:
            return None

        candidates: list[str] = []
        for name in names:
            if not (name == stem or name.startswith(f"{stem}.")):
                continue
            if os.path.splitext(name)[1].lower() in (".part", ".ytdl", ".temp"):
                continue
            candidates.append(os.path.join(directory, name))

        if not candidates:
            return None

        preferred = [
            candidate
            for candidate in candidates
            if os.path.splitext(candidate)[1].lstrip(".").lower() == self.output_ext
        ]

        if preferred:
            best = max(preferred, key=os.path.getsize)
            if os.path.abspath(best) != os.path.abspath(self.output_path):
                try:
                    os.replace(best, self.output_path)
                    return self.output_path
                except OSError:
                    return best
            return best

        # The container differs from the requested one (e.g. remux was skipped).
        # Return the real file instead of renaming it to a wrong extension.
        return max(candidates, key=os.path.getsize)

    def _complete(
        self,
        success: bool,
        error: str | None = None,
        path: str | None = None,
    ) -> None:
        if self.download_id:
            download_tracker.complete_download(
                self.download_id,
                success=success,
                error=error,
                path=os.path.abspath(path) if path else None,
            )

    def _print_summary(self, path: str) -> None:
        if not os.path.exists(path):
            return

        file_size = internet_manager.format_file_size(os.path.getsize(path))
        console.print("\n[green]Output:")
        console.print(f"  [cyan]Path: [red]{os.path.abspath(path)}")
        console.print(f"  [cyan]Size: [red]{file_size}")
