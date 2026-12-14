"""Storage Access Framework helpers for the Android shell.

The user can pick any folder (internal storage, SD card, USB drive) with the
system directory picker.  The resulting tree URI is granted persistable
read/write access and stored in ``OUTPUT.export_tree_uri`` so it survives app
restarts.  Finished downloads are then written below that tree through
``DocumentsContract``; the automatic ``Movies/StreamingCommunity`` export is
used as a fallback when no folder was chosen or the permission was revoked.

Everything that touches pyjnius is imported inside the functions so this module
stays importable on the desktop (and in unit tests).
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

REQUEST_CODE = 0x5343  # arbitrary, only used by this app
_CHUNK_SIZE = 1 << 20

# Directory names that cannot be represented as a document display name.
_INVALID_NAME_CHARS = "/\\\x00"

_saved_callback = None
_listener_bound = False


# ── config persistence ────────────────────────────────────────────────────
def _config_manager():
    from StreamingCommunity.utils import config_manager

    return config_manager


def _config_str(key: str, default: str = "") -> str:
    try:
        value = _config_manager().config.get("OUTPUT", key, str, default=default)
    except Exception:
        return default
    return str(value or default)


def saved_uri() -> str:
    """Return the persisted tree URI, or an empty string."""
    return _config_str("export_tree_uri", "")


def saved_label() -> str:
    """Return the human-readable name of the selected folder."""
    return _config_str("export_tree_label", "") or saved_uri()


def set_destination(uri: str, label: str = "") -> None:
    """Persist the selected tree URI and its display name."""
    manager = _config_manager()
    manager.config.set_key("OUTPUT", "export_tree_uri", uri or "")
    manager.config.set_key("OUTPUT", "export_tree_label", label or "")
    manager.save_config()


def clear_destination() -> None:
    """Forget the selected folder and release the persisted permission."""
    uri = saved_uri()
    try:
        set_destination("", "")
    except Exception:
        logger.warning("Could not clear the export directory", exc_info=True)

    if not uri or not is_android():
        return
    try:
        from jnius import autoclass

        Uri = autoclass("android.net.Uri")
        Intent = autoclass("android.content.Intent")
        resolver = _activity().getContentResolver()
        flags = (
            Intent.FLAG_GRANT_READ_URI_PERMISSION
            | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
        )
        resolver.releasePersistableUriPermission(Uri.parse(uri), flags)
    except Exception:
        logger.debug("Could not release tree permission for %s", uri, exc_info=True)


# ── names ─────────────────────────────────────────────────────────────────
def sanitize_name(name: str) -> str:
    """Make *name* safe as a document display name."""
    cleaned = "".join(
        "_" if char in _INVALID_NAME_CHARS else char for char in str(name or "")
    ).strip()
    return cleaned or "Untitled"


def split_parts(rel_dir: str) -> list[str]:
    """Split a relative directory path into safe, non-empty components."""
    parts: list[str] = []
    for part in str(rel_dir or "").replace("\\", "/").split("/"):
        if part and part not in (".", ".."):
            parts.append(sanitize_name(part))
    return parts


# ── Android plumbing ──────────────────────────────────────────────────────
def is_android() -> bool:
    return bool(
        os.environ.get("ANDROID_ARGUMENT") or os.environ.get("ANDROID_PRIVATE")
    )


def _activity():
    from jnius import autoclass

    return autoclass("org.kivy.android.PythonActivity").mActivity


def _document(tree_uri: str):
    """Return ``(root_id, root_uri)`` for a tree URI."""
    from jnius import autoclass

    Uri = autoclass("android.net.Uri")
    DocumentsContract = autoclass("android.provider.DocumentsContract")

    uri = Uri.parse(tree_uri)
    root_id = DocumentsContract.getTreeDocumentId(uri)
    root_uri = DocumentsContract.buildDocumentUriUsingTree(uri, root_id)
    return root_id, root_uri


def _query_name(resolver, document_uri) -> str:
    from jnius import autoclass

    Document = autoclass("android.provider.DocumentsContract$Document")
    cursor = resolver.query(
        document_uri, [Document.COLUMN_DISPLAY_NAME], None, None, None
    )
    if cursor is None:
        return ""
    try:
        if cursor.moveToFirst():
            return str(cursor.getString(0) or "")
        return ""
    finally:
        cursor.close()


def _find_child(resolver, tree_uri, parent_id: str, name: str, directory: bool):
    """Return the document URI of an existing child, or ``None``."""
    from jnius import autoclass

    DocumentsContract = autoclass("android.provider.DocumentsContract")
    Document = autoclass("android.provider.DocumentsContract$Document")
    Uri = autoclass("android.net.Uri")

    tree = Uri.parse(tree_uri)
    children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, parent_id)
    projection = [
        Document.COLUMN_DOCUMENT_ID,
        Document.COLUMN_DISPLAY_NAME,
        Document.COLUMN_MIME_TYPE,
    ]
    cursor = resolver.query(children, projection, None, None, None)
    if cursor is None:
        return None
    try:
        while cursor.moveToNext():
            child_name = str(cursor.getString(1) or "")
            mime = str(cursor.getString(2) or "")
            is_dir = mime == Document.MIME_TYPE_DIR
            if child_name == name and is_dir == directory:
                document_id = str(cursor.getString(0) or "")
                return DocumentsContract.buildDocumentUriUsingTree(tree, document_id)
    finally:
        cursor.close()
    return None


def _ensure_directory(resolver, tree_uri: str, parent_id: str, parent_uri, name: str):
    """Create (or reuse) a sub-directory and return ``(id, uri)``."""
    from jnius import autoclass

    DocumentsContract = autoclass("android.provider.DocumentsContract")
    Document = autoclass("android.provider.DocumentsContract$Document")

    existing = _find_child(resolver, tree_uri, parent_id, name, directory=True)
    if existing is not None:
        document_id = DocumentsContract.getDocumentId(existing)
        return document_id, existing

    created = DocumentsContract.createDocument(
        resolver, parent_uri, Document.MIME_TYPE_DIR, name
    )
    if created is None:
        raise RuntimeError(f"Could not create the directory {name!r}")
    return DocumentsContract.getDocumentId(created), created


def _write_file(
    resolver,
    parent_id: str,
    parent_uri,
    tree_uri: str,
    name: str,
    mime: str,
    local_path: str,
    progress=None,
    should_cancel=None,
):
    """Copy *local_path* into a document, replacing an existing file."""
    from jnius import autoclass

    DocumentsContract = autoclass("android.provider.DocumentsContract")

    uri = _find_child(resolver, tree_uri, parent_id, name, directory=False)
    if uri is None:
        uri = DocumentsContract.createDocument(resolver, parent_uri, mime, name)
    if uri is None:
        raise RuntimeError(f"Could not create the file {name!r}")

    try:
        try:
            stream = resolver.openOutputStream(uri, "wt")
        except Exception:
            # "wt" (truncate) is not implemented by every provider.
            stream = resolver.openOutputStream(uri, "w")
        if stream is None:
            raise RuntimeError("The document provider returned no output stream")
        try:
            from StreamingCommunity.mobile.export import (
                _file_size,
                _raise_if_cancelled,
            )

            total = _file_size(local_path)
            done = 0
            if progress is not None:
                progress(0, total)
            with open(local_path, "rb") as source:
                while True:
                    _raise_if_cancelled(should_cancel)
                    chunk = source.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    stream.write(chunk)
                    done += len(chunk)
                    if progress is not None:
                        progress(done, total)
        finally:
            try:
                stream.flush()
            finally:
                stream.close()
    except Exception:
        # Remove the partial document too when the copy was cancelled: the
        # file was already truncated by ``openOutputStream``, so leaving it
        # would expose a broken video.
        try:
            DocumentsContract.deleteDocument(resolver, uri)
        except Exception:
            pass
        raise


def copy_into_tree(
    tree_uri: str,
    rel_dir: str,
    local_path: str,
    name: str | None = None,
    progress=None,
    should_cancel=None,
) -> None:
    """Copy *local_path* below *tree_uri* into ``rel_dir``.

    The relative directory is mirrored below the selected folder, e.g.
    ``Movie/Matrix/Matrix.mkv``.  Raises on any provider error so the caller
    can fall back to the automatic shared-storage export.
    """
    name = name or os.path.basename(local_path)
    resolver = _activity().getContentResolver()
    parent_id, parent_uri = _document(tree_uri)

    for part in split_parts(rel_dir):
        parent_id, parent_uri = _ensure_directory(
            resolver, tree_uri, parent_id, parent_uri, part
        )

    _write_file(
        resolver,
        parent_id,
        parent_uri,
        tree_uri,
        sanitize_name(name),
        _mime_type(name),
        local_path,
        progress=progress,
        should_cancel=should_cancel,
    )


def _mime_type(name: str) -> str:
    from StreamingCommunity.mobile.export import _mime_type as export_mime

    return export_mime(name)


# ── directory picker ──────────────────────────────────────────────────────
def _on_activity_result(request_code, result_code, intent) -> None:
    global _saved_callback

    if request_code != REQUEST_CODE:
        return

    callback = _saved_callback
    _saved_callback = None
    if callback is None:
        return

    try:
        from jnius import autoclass

        Activity = autoclass("android.app.Activity")
        Intent = autoclass("android.content.Intent")

        if result_code != Activity.RESULT_OK or intent is None:
            callback(None, None)
            return

        uri = intent.getData()
        if uri is None:
            callback(None, None)
            return

        resolver = _activity().getContentResolver()
        take_flags = (
            Intent.FLAG_GRANT_READ_URI_PERMISSION
            | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
        )
        try:
            resolver.takePersistableUriPermission(uri, take_flags)
        except Exception:
            # Not every provider supports persisted grants; the URI still works
            # for this session.
            logger.warning("Could not persist the directory permission", exc_info=True)

        try:
            _, root_uri = _document(str(uri))
            label = _query_name(resolver, root_uri)
        except Exception:
            logger.warning("Could not read the folder name", exc_info=True)
            label = ""
        if not label:
            label = str(uri).rstrip("/").rsplit("/", 1)[-1]

        try:
            set_destination(str(uri), label)
        except Exception:
            logger.warning("Could not save the selected directory", exc_info=True)

        callback(str(uri), label)
    except Exception:
        logger.exception("Could not handle the directory picker result")
        callback(None, None)


def _ensure_listener() -> None:
    global _listener_bound

    if _listener_bound:
        return
    from android import activity

    activity.bind(on_activity_result=_on_activity_result)
    _listener_bound = True


def choose_directory(callback) -> None:
    """Open the system folder picker and call *callback(uri, label)*.

    The callback receives ``(None, None)`` when the user cancels or when no
    picker is available.  Call this from the Kivy (UI) thread.
    """
    global _saved_callback

    if not is_android():
        callback(None, None)
        return

    try:
        from jnius import autoclass

        Intent = autoclass("android.content.Intent")

        _ensure_listener()
        _saved_callback = callback

        intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
        intent.addFlags(
            Intent.FLAG_GRANT_READ_URI_PERMISSION
            | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
            | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
        )
        _activity().startActivityForResult(intent, REQUEST_CODE)
    except Exception:
        _saved_callback = None
        logger.exception("Could not open the directory picker")
        callback(None, None)
