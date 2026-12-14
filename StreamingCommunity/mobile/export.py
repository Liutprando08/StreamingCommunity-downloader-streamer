"""Publish finished downloads to shared storage on Android.

The download engine writes into the app's private directory: that is required
for ffmpeg merging and is invisible to file managers, the gallery and USB/MTP.
After a successful download this module copies the finished file into the
public media collection:

    Movies/StreamingCommunity/Movie/<Title>/<Title>.mkv
    Movies/StreamingCommunity/Serie/<Title>/S01/....mkv

On Android 10+ the copy goes through ``MediaStore`` (no storage permission and
the video is indexed by the gallery).  Older releases fall back to a direct
copy into the public ``Movies`` directory, which needs
``WRITE_EXTERNAL_STORAGE`` (requested at startup by the Kivy shell).

A folder picked by the user with the system directory picker
(``OUTPUT.export_tree_uri``) takes precedence: the same relative layout is
mirrored below that tree through the Storage Access Framework, which also
allows saving to an SD card.  If no folder was picked, or the permission was
revoked, the automatic ``Movies/StreamingCommunity`` export above is used.

By default the private copy is removed after a successful export, so a film is
not stored twice.  ``OUTPUT.export_move = false`` keeps it; set
``OUTPUT.export_to_shared = false`` to disable the export entirely.
"""

from __future__ import annotations

import logging
import os
import posixpath
import shutil
from typing import Callable

logger = logging.getLogger(__name__)


class ExportCancelled(Exception):
    """Raised when the user cancels while the file is being copied out."""


ProgressCallback = Callable[[int, int], None]
CancelCallback = Callable[[], bool]

PUBLIC_COLLECTION = "StreamingCommunity"
VIDEO_ROOT = "Movies"
AUDIO_ROOT = "Music"
# MediaStore only accepts non-media files (PDF, EPUB, CBZ, ...) below
# Documents/ or Download/.
DOCUMENT_ROOT = "Documents"
SIDECAR_EXTENSIONS = (".srt", ".vtt", ".ass")
COPY_CHUNK = 1 << 20

_MIME_TYPES = {
    ".mkv": "video/x-matroska",
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".ts": "video/mp2t",
    ".avi": "video/x-msvideo",
    ".flv": "video/x-flv",
    ".wmv": "video/x-ms-wmv",
    ".3gp": "video/3gpp",
    ".pdf": "application/pdf",
    ".epub": "application/epub+zip",
    ".cbz": "application/vnd.comicbook+zip",
    ".cbr": "application/vnd.comicbook-rar",
    ".mobi": "application/x-mobipocket-ebook",
    ".azw3": "application/vnd.amazon.ebook",
    ".fb2": "application/x-fictionbook+xml",
    ".zip": "application/zip",
    ".txt": "text/plain",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".opus": "audio/opus",
    ".srt": "application/x-subrip",
    ".vtt": "text/vtt",
    ".ass": "text/plain",
}


def _is_android() -> bool:
    return bool(
        os.environ.get("ANDROID_ARGUMENT") or os.environ.get("ANDROID_PRIVATE")
    )


def _sdk_int() -> int:
    try:
        from jnius import autoclass  # type: ignore[import-not-found]

        return int(autoclass("android.os.Build$VERSION").SDK_INT)
    except Exception:
        return 0


def _config_bool(key: str, default: bool) -> bool:
    try:
        from StreamingCommunity.utils import config_manager

        return bool(config_manager.config.get_bool("OUTPUT", key, default=default))
    except Exception:
        return default


def _config_str(key: str, default: str = "") -> str:
    try:
        from StreamingCommunity.utils import config_manager

        return str(config_manager.config.get("OUTPUT", key, str, default=default) or "")
    except Exception:
        return default


def export_tree_uri() -> str:
    """Return the user-selected export tree URI, or an empty string."""
    return _config_str("export_tree_uri", "")


def export_tree_label() -> str:
    """Return the display name of the user-selected export folder."""
    return _config_str("export_tree_label", "") or export_tree_uri()


def _output_root() -> str | None:
    output = os.environ.get("STREAMINGCOMMUNITY_OUTPUT")
    if output:
        return os.path.abspath(output)

    home = os.environ.get("STREAMINGCOMMUNITY_HOME")
    if home:
        return os.path.abspath(os.path.join(home, "Video"))
    return None


def _relative_output_path(local_path: str) -> str | None:
    """Return the path of *local_path* relative to the output directory."""
    root = _output_root()
    if not root:
        return None
    try:
        relative = os.path.relpath(os.path.abspath(local_path), root)
    except ValueError:
        return None
    if relative == os.pardir or relative.startswith(os.pardir + os.sep):
        return None
    return relative


def _clean_parts(rel_dir: str) -> list[str]:
    parts = []
    for part in rel_dir.replace("\\", "/").split("/"):
        if part and part not in (".", ".."):
            parts.append(part)
    return parts


def _collection_root(name: str) -> str:
    """Return the top-level public directory that suits *name*."""
    mime = _mime_type(name)
    if mime.startswith("audio/"):
        return AUDIO_ROOT
    # Subtitles stay next to their video even though they are not video/*.
    if mime.startswith("video/") or os.path.splitext(name)[1].lower() in SIDECAR_EXTENSIONS:
        return VIDEO_ROOT
    return DOCUMENT_ROOT


def _public_dir(rel_dir: str, name: str) -> str:
    """Return the public ``RELATIVE_PATH`` for a download (POSIX separators)."""
    root = _collection_root(name)
    parts = _clean_parts(rel_dir)
    # The private tree already contains "Music/..." for audio; don't repeat it.
    if parts and parts[0].lower() == root.lower():
        parts = parts[1:]
    return posixpath.join(root, PUBLIC_COLLECTION, *parts) if parts else posixpath.join(
        root, PUBLIC_COLLECTION
    )


def _display_path(rel_dir: str, name: str) -> str:
    return posixpath.join(_public_dir(rel_dir, name), name)


def _mime_type(name: str) -> str:
    return _MIME_TYPES.get(os.path.splitext(name)[1].lower(), "application/octet-stream")


def _copy_to_stream(
    local_path: str,
    stream,
    chunk_size: int = COPY_CHUNK,
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> None:
    """Copy *local_path* into a Java ``OutputStream`` in bounded chunks.

    ``progress`` receives ``(written_bytes, total_bytes)``; ``should_cancel``
    is polled between chunks so a multi-gigabyte copy can be aborted without
    waiting for it to finish.
    """
    total = _file_size(local_path)
    done = 0
    if progress is not None:
        progress(0, total)
    with open(local_path, "rb") as source:
        while True:
            _raise_if_cancelled(should_cancel)
            chunk = source.read(chunk_size)
            if not chunk:
                break
            stream.write(chunk)
            done += len(chunk)
            if progress is not None:
                progress(done, total)


def _copy_to_path(
    local_path: str,
    target_path: str,
    chunk_size: int = COPY_CHUNK,
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> None:
    """Copy *local_path* to a plain filesystem path with progress support."""
    total = _file_size(local_path)
    done = 0
    if progress is not None:
        progress(0, total)
    with open(local_path, "rb") as source, open(target_path, "wb") as target:
        while True:
            _raise_if_cancelled(should_cancel)
            chunk = source.read(chunk_size)
            if not chunk:
                break
            target.write(chunk)
            done += len(chunk)
            if progress is not None:
                progress(done, total)


def _file_size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _raise_if_cancelled(should_cancel: CancelCallback | None) -> None:
    if should_cancel is not None and should_cancel():
        raise ExportCancelled("export cancelled by user")


def _set_pending(values, pending: int) -> None:
    try:
        values.put("is_pending", int(pending))
    except Exception:
        # Very old/new MediaStore builds may not expose the column; the entry
        # is still usable, it just becomes visible while being written.
        pass


def _insert_mediastore(
    local_path: str,
    rel_dir: str,
    name: str,
    collection,
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> None:
    from jnius import autoclass  # type: ignore[import-not-found]

    activity = autoclass("org.kivy.android.PythonActivity").mActivity
    resolver = activity.getContentResolver()
    ContentValues = autoclass("android.content.ContentValues")

    values = ContentValues()
    values.put("_display_name", name)
    values.put("mime_type", _mime_type(name))
    values.put("relative_path", _public_dir(rel_dir, name))
    _set_pending(values, 1)

    uri = resolver.insert(collection, values)
    if uri is None:
        raise RuntimeError("MediaStore refused the entry")

    try:
        stream = resolver.openOutputStream(uri)
        if stream is None:
            raise RuntimeError("MediaStore returned no output stream")
        try:
            _copy_to_stream(
                local_path,
                stream,
                progress=progress,
                should_cancel=should_cancel,
            )
        finally:
            try:
                stream.flush()
            finally:
                stream.close()

        finalized = ContentValues()
        _set_pending(finalized, 0)
        resolver.update(uri, finalized, None, None)
    except Exception:
        try:
            resolver.delete(uri, None, None)
        except Exception:
            pass
        raise


def _publish_mediastore(
    local_path: str,
    rel_dir: str,
    name: str,
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> None:
    from jnius import autoclass  # type: ignore[import-not-found]

    mime = _mime_type(name)
    if mime.startswith("audio/"):
        collection = autoclass("android.provider.MediaStore$Audio$Media").EXTERNAL_CONTENT_URI
    elif mime.startswith("video/"):
        collection = autoclass("android.provider.MediaStore$Video$Media").EXTERNAL_CONTENT_URI
    else:
        # Manga/books: the Video collection rejects non video/* MIME types.
        collection = autoclass("android.provider.MediaStore$Files").getContentUri("external")
    _insert_mediastore(
        local_path,
        rel_dir,
        name,
        collection,
        progress=progress,
        should_cancel=should_cancel,
    )


def _publish_sidecars(local_path: str, rel_dir: str) -> list[str]:
    """Publish subtitle sidecars next to the video, best effort.

    Returns the sidecars that were published successfully.
    """
    from jnius import autoclass  # type: ignore[import-not-found]

    Files = autoclass("android.provider.MediaStore$Files")
    collection = Files.getContentUri("external")

    published: list[str] = []
    stem = os.path.splitext(local_path)[0]
    for extension in SIDECAR_EXTENSIONS:
        sidecar = stem + extension
        if not os.path.isfile(sidecar):
            continue
        try:
            _insert_mediastore(sidecar, rel_dir, os.path.basename(sidecar), collection)
        except Exception:
            logger.warning("Could not publish %s", sidecar, exc_info=True)
            continue
        published.append(sidecar)
    return published


def _legacy_root() -> str:
    try:
        from jnius import autoclass  # type: ignore[import-not-found]

        environment = autoclass("android.os.Environment")
        return str(environment.getExternalStorageDirectory().getAbsolutePath())
    except Exception:
        return "/storage/emulated/0"


def _publish_legacy(
    local_path: str,
    rel_dir: str,
    name: str,
    root: str | None = None,
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> list[str]:
    root = root or _legacy_root()
    target_dir = os.path.join(
        root, *_public_dir(rel_dir, name).split(posixpath.sep)
    )
    os.makedirs(target_dir, exist_ok=True)
    target = os.path.join(target_dir, name)
    try:
        _copy_to_path(
            local_path,
            target,
            progress=progress,
            should_cancel=should_cancel,
        )
    except Exception:
        # Cancelled or failed: do not leave a truncated file in public storage.
        try:
            os.remove(target)
        except OSError:
            pass
        raise

    published: list[str] = []
    stem = os.path.splitext(local_path)[0]
    for extension in SIDECAR_EXTENSIONS:
        sidecar = stem + extension
        if not os.path.isfile(sidecar):
            continue
        try:
            shutil.copy2(sidecar, os.path.join(target_dir, os.path.basename(sidecar)))
        except OSError:
            logger.warning("Could not publish %s", sidecar, exc_info=True)
            continue
        published.append(sidecar)
    return published


def _publish_tree(
    local_path: str,
    rel_dir: str,
    name: str,
    tree_uri: str,
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> list[str]:
    """Publish the video and its sidecars into the user-selected tree.

    Returns the sidecars that were published successfully.  Raises when the
    video itself cannot be copied or the copy is cancelled.
    """
    from StreamingCommunity.mobile import saf

    saf.copy_into_tree(
        tree_uri,
        rel_dir,
        local_path,
        name,
        progress=progress,
        should_cancel=should_cancel,
    )

    published: list[str] = []
    stem = os.path.splitext(local_path)[0]
    for extension in SIDECAR_EXTENSIONS:
        sidecar = stem + extension
        if not os.path.isfile(sidecar):
            continue
        try:
            saf.copy_into_tree(
                tree_uri, rel_dir, sidecar, os.path.basename(sidecar)
            )
        except Exception:
            logger.warning("Could not publish %s", sidecar, exc_info=True)
            continue
        published.append(sidecar)
    return published


def _tree_display_path(rel_dir: str, name: str) -> str:
    """Return ``<selected folder>/<relative path>`` for the UI."""
    label = export_tree_label().rstrip("/") or "Cartella scelta"
    parts = _clean_parts(rel_dir)
    return posixpath.join(label, *parts, name) if parts else posixpath.join(label, name)


def _completion_marker(local_path: str) -> str:
    """Return the finish marker written by the yt-dlp engine (Android)."""
    return f"{os.path.splitext(local_path)[0]}.complete"


def _remove_local(local_path: str, sidecars: list[str] | None = None) -> None:
    # The marker is removed too so the private download folder can be pruned;
    # otherwise it stays behind and the folder is never empty.
    candidates = [local_path, _completion_marker(local_path), *(sidecars or [])]
    for candidate in candidates:
        try:
            os.remove(candidate)
        except FileNotFoundError:
            pass
        except OSError:
            logger.warning("Could not remove %s", candidate, exc_info=True)

    root = _output_root()
    folder = os.path.dirname(local_path)
    while root and folder and folder.startswith(root) and folder != root:
        try:
            os.rmdir(folder)
        except OSError:
            break
        folder = os.path.dirname(folder)


def publish_download(
    local_path: str,
    move: bool | None = None,
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> str | None:
    """Move *local_path* into shared storage and return its display path.

    ``progress`` and ``should_cancel`` let the UI follow and abort the copy;
    cancellation raises :class:`ExportCancelled` and leaves the private file
    untouched.  Returns ``None`` when the export is disabled, not running on
    Android, the file is outside the output directory, or the copy failed.
    """
    if not _is_android():
        return None
    if not _config_bool("export_to_shared", True):
        return None

    relative = _relative_output_path(local_path)
    if relative is None:
        return None
    rel_dir, name = os.path.split(relative)
    if not name:
        return None

    if move is None:
        move = _config_bool("export_move", True)

    tree_uri = export_tree_uri()
    if tree_uri:
        try:
            sidecars = _publish_tree(
                local_path,
                rel_dir,
                name,
                tree_uri,
                progress=progress,
                should_cancel=should_cancel,
            )
        except ExportCancelled:
            raise
        except Exception:
            # The folder may have been deleted or its permission revoked.
            # Keep the private copy and try the automatic export below.
            logger.exception(
                "Could not publish %s to the selected directory; "
                "falling back to Movies/%s",
                local_path,
                PUBLIC_COLLECTION,
            )
        else:
            if move:
                _remove_local(local_path, sidecars)
            return _tree_display_path(rel_dir, name)

    try:
        if _sdk_int() >= 29:
            _publish_mediastore(
                local_path,
                rel_dir,
                name,
                progress=progress,
                should_cancel=should_cancel,
            )
            try:
                sidecars = _publish_sidecars(local_path, rel_dir)
            except Exception:
                # The video is already published; subtitles are best effort
                # and must not turn a successful export into a failure.
                logger.warning("Could not publish sidecars", exc_info=True)
                sidecars = []
        else:
            sidecars = _publish_legacy(
                local_path,
                rel_dir,
                name,
                progress=progress,
                should_cancel=should_cancel,
            )
    except ExportCancelled:
        raise
    except Exception:
        logger.exception("Could not publish %s to shared storage", local_path)
        return None

    if move:
        _remove_local(local_path, sidecars)

    return _display_path(rel_dir, name)
