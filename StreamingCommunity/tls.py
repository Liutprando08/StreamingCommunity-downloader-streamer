"""Deterministic TLS trust configuration for urllib, httpx2 and SMTP.

Android's OpenSSL build treats the process as secure (``AT_SECURE``) and
therefore ignores ``SSL_CERT_FILE``/``SSL_CERT_DIR`` when loading its default
trust store.  The embedded Python runtime also has no system CA directory, so
``ssl.create_default_context()`` without a ``cafile`` ends up with an empty
store and every HTTPS request fails with
``CERTIFICATE_VERIFY_FAILED``.

All transports must load the CA bundle bundled with the app explicitly.  This
module is intentionally dependency-free apart from stdlib and an optional
``certifi`` import so it can be used before the rest of the project is
imported.
"""

from __future__ import annotations

import logging
import os
import ssl
import tempfile
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)

# Variables read by Python's SSL module, requests, curl and httpx2/httpcore2.
# They are also exported for libraries that read them directly; the explicit
# contexts below are what make Android work even when OpenSSL ignores them.
CA_ENV_VARS = (
    "SSL_CERT_FILE",
    "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE",
)

CA_PEM_MARKER = b"-----BEGIN CERTIFICATE-----"


def _readable_file(path: str | None) -> bool:
    if not path:
        return False
    try:
        return (
            os.path.isfile(path)
            and os.access(path, os.R_OK)
            and os.path.getsize(path) > 0
        )
    except OSError:
        return False


def _certifi_candidates() -> tuple[list[str], Any]:
    candidates: list[str] = []
    try:
        import certifi
    except Exception:  # pragma: no cover - certifi is part of the Android bundle
        return candidates, None

    try:
        candidates.append(certifi.where())
    except Exception:
        logger.debug("tls: certifi.where() failed", exc_info=True)

    module_file = getattr(certifi, "__file__", None)
    if module_file:
        # Works for source and sourceless (pyc-only) python-for-android builds.
        candidates.append(os.path.join(os.path.dirname(module_file), "cacert.pem"))

    try:
        from importlib import resources

        asset = resources.files("certifi").joinpath("cacert.pem")
        try:
            candidate = os.fspath(asset)
        except TypeError:
            candidate = ""
        if candidate:
            candidates.append(candidate)
    except Exception:
        logger.debug("tls: importlib.resources lookup failed", exc_info=True)

    return candidates, certifi


def _write_ca_bundle(contents: str, preferred_dir: str) -> str:
    """Persist certifi's bundled PEM under app-private storage.

    Only used when certifi cannot expose its resource as a readable path
    (for example zipimport inside an unexpected packaging layout).
    """
    try:
        os.makedirs(preferred_dir, mode=0o700, exist_ok=True)
        try:
            os.chmod(preferred_dir, 0o700)
        except OSError:
            pass
        target = os.path.join(preferred_dir, "cacert.pem")
        if _readable_file(target):
            return target
        fd, temporary = tempfile.mkstemp(
            prefix=".cacert-", suffix=".pem", dir=preferred_dir
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(contents.encode("ascii"))
            try:
                os.chmod(temporary, 0o600)
            except OSError:
                pass
            os.replace(temporary, target)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        return target
    except Exception:
        logger.warning("tls: could not persist CA bundle to %s", preferred_dir, exc_info=True)
        return ""


def ca_bundle_path(preferred_dir: str | None = None) -> str:
    """Return a readable path to the CA bundle, or ``""`` if none is found.

    ``preferred_dir`` is an optional writable app-private directory used only
    if the bundle has to be copied out of certifi's package resource.
    """
    if preferred_dir:
        cached = os.path.join(preferred_dir, "cacert.pem")
        if _readable_file(cached):
            return os.path.abspath(cached)

    candidates, certifi = _certifi_candidates()
    for variable in CA_ENV_VARS:
        candidate = os.environ.get(variable)
        if candidate:
            candidates.append(candidate)

    for candidate in candidates:
        if _readable_file(candidate):
            return os.path.abspath(candidate)

    # Last resort: read the resource and copy it into app-private storage.
    if certifi is not None and preferred_dir:
        try:
            contents = certifi.contents()
        except Exception:
            logger.debug("tls: certifi.contents() failed", exc_info=True)
            contents = ""
        if contents:
            copied = _write_ca_bundle(contents, preferred_dir)
            if copied:
                return copied
    return ""


def configure_ssl_environment(
    *, preferred_dir: str | None = None
) -> dict[str, Any]:
    """Force-set certificate env vars to the resolved bundle and return stats.

    ``setdefault`` is not sufficient: Android or an earlier process may have
    exported a stale/unreadable path, and httpx2/httpcore2 only loads the file
    named by ``SSL_CERT_FILE`` explicitly.
    """
    path = ca_bundle_path(preferred_dir)
    if path:
        for variable in CA_ENV_VARS:
            os.environ[variable] = path
    return tls_diagnostics(path)


def tls_diagnostics(ca_bundle: str | None = None) -> dict[str, Any]:
    """Describe the resolved CA bundle and relevant environment variables."""
    path = ca_bundle_path() if ca_bundle is None else ca_bundle
    exists = bool(path) and os.path.isfile(path)
    readable = _readable_file(path)
    certificates = 0
    if readable:
        try:
            with open(path, "rb") as handle:
                data = handle.read()
            certificates = data.count(CA_PEM_MARKER)
        except OSError:
            readable = False
    return {
        "ca_bundle": path,
        "exists": exists,
        "readable": readable,
        "certificates": certificates,
        "env": {name: os.environ.get(name, "") for name in CA_ENV_VARS},
    }


def create_ssl_context(cafile: str | None = None) -> ssl.SSLContext:
    """Create a verifying client context that explicitly loads the CA file."""
    path = ca_bundle_path() if cafile is None else cafile
    if path:
        try:
            return ssl.create_default_context(cafile=path)
        except (OSError, ssl.SSLError, ValueError) as exc:
            logger.warning("tls: could not load CA bundle %s: %s", path, exc)
    return ssl.create_default_context()


def urllib_https_handler(cafile: str | None = None) -> urllib.request.HTTPSHandler:
    """Return a urllib HTTPS handler with an explicit SSL context.

    ``urllib`` otherwise creates its default context lazily, which on Android
    ignores the cert env vars and produces an empty trust store.
    """
    return urllib.request.HTTPSHandler(context=create_ssl_context(cafile))


def httpx_verify(verify: bool = True) -> bool | ssl.SSLContext:
    """Translate the ``REQUESTS.verify`` flag for httpx2's ``verify`` option.

    Passing an explicit ``SSLContext`` bypasses httpcore2's env-based context
    creation; returning ``True`` preserves its fallback when no CA file is
    available at all.
    """
    if not verify:
        return False
    path = ca_bundle_path()
    if not path:
        return True
    return create_ssl_context(path)


__all__ = [
    "CA_ENV_VARS",
    "ca_bundle_path",
    "configure_ssl_environment",
    "create_ssl_context",
    "httpx_verify",
    "tls_diagnostics",
    "urllib_https_handler",
]
