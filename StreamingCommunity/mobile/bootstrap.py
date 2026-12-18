"""Headless entry points for the Android (Kivy) shell.

The exposed services are declared in :mod:`StreamingCommunity.mobile.api`
(video via the shared download engine, plus anime, manga and books).  Keeping
this module free of configuration/engine imports is important: ``prepare()``
must run *before* :class:`~StreamingCommunity.utils.config.ConfigManager` is
instantiated, because that is when the configuration directory is resolved.
The only project import is the stdlib-only :mod:`StreamingCommunity.tls`
helper used to configure the bundled CA bundle early.
"""

from __future__ import annotations

import logging
import os
import sys

from StreamingCommunity import tls

logger = logging.getLogger(__name__)

# Android's OpenSSL ignores SSL_CERT_FILE (AT_SECURE), so setting the env is
# not enough by itself: transports also pass the CA file explicitly via
# StreamingCommunity.tls.  Force-set it here so httpx2/httpcore2 and libraries
# reading the variables directly see the bundled certifi path as early as
# possible, before any configuration/network module is imported.
_TLS_DIAGNOSTICS = tls.configure_ssl_environment()

APP_NAME = "StreamingCommunity"
HOME_ENV = "STREAMINGCOMMUNITY_HOME"
OUTPUT_ENV = "STREAMINGCOMMUNITY_OUTPUT"
ZLIB_CONFIG_ENV = "ZLIB_CONFIG_DIR"


def is_android() -> bool:
    """Return True when running inside a python-for-android bootstrap."""
    if os.environ.get("ANDROID_ARGUMENT") or os.environ.get("ANDROID_PRIVATE"):
        return True
    return "android" in sys.platform.lower()


def _android_private_dir() -> str | None:
    for key in ("ANDROID_PRIVATE", "ANDROID_APP_PATH"):
        value = os.environ.get(key)
        if value:
            return value

    try:
        from jnius import autoclass  # type: ignore[import-not-found]

        context = autoclass("org.kivy.android.PythonActivity").mActivity
        return str(context.getFilesDir().getAbsolutePath())
    except Exception:
        return None


def default_home() -> str:
    """Return the writable directory used for config, output and history."""
    configured = os.environ.get(HOME_ENV)
    if configured:
        return os.path.abspath(os.path.expanduser(configured))

    if is_android():
        private = _android_private_dir()
        if private:
            return os.path.abspath(private)

    # Desktop fallback: the repository root (parent of the package).
    return os.path.abspath(
        os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
    )


def prepare(home: str | None = None, output_root: str | None = None) -> dict[str, str]:
    """Configure environment variables and directories for the engine.

    Returns a small dict describing the resolved paths so the UI can display
    them.  Call this exactly once, before importing any other
    ``StreamingCommunity`` module.
    """
    resolved_home = (
        os.path.abspath(os.path.expanduser(home)) if home else default_home()
    )
    os.makedirs(resolved_home, exist_ok=True)

    resolved_output = (
        os.path.abspath(os.path.expanduser(output_root))
        if output_root
        else os.path.join(resolved_home, "Video")
    )
    os.makedirs(resolved_output, exist_ok=True)

    os.environ[HOME_ENV] = resolved_home
    os.environ[OUTPUT_ENV] = resolved_output

    conf_dir = os.path.join(resolved_home, "Conf")
    os.makedirs(conf_dir, exist_ok=True)

    # The Z-Library engine stores its session/config under ~/.config/zlib by
    # default, but Android's HOME is not a writable app directory.  Keep it
    # inside the app home so optional account sessions persist across starts.
    zlib_config_dir = os.path.join(resolved_home, ".config", "zlib")
    os.makedirs(zlib_config_dir, mode=0o700, exist_ok=True)
    try:
        os.chmod(zlib_config_dir, 0o700)
    except OSError:
        pass
    os.environ[ZLIB_CONFIG_ENV] = zlib_config_dir

    # Re-resolve now that app-private storage exists: if certifi's resource
    # cannot be read directly (zipimport), copy cacert.pem into private
    # storage and point every consumer (requests/curl/httpx2/OpenSSL) there.
    tls_diagnostics = tls.configure_ssl_environment(
        preferred_dir=os.path.join(resolved_home, ".config", "certs")
    )
    if not tls_diagnostics.get("readable") or not tls_diagnostics.get("certificates"):
        logger.warning(
            "TLS CA bundle unavailable: path=%r exists=%s readable=%s certificates=%s",
            tls_diagnostics.get("ca_bundle"),
            tls_diagnostics.get("exists"),
            tls_diagnostics.get("readable"),
            tls_diagnostics.get("certificates"),
        )
    else:
        logger.info(
            "TLS CA bundle: %s (%s certificates)",
            tls_diagnostics.get("ca_bundle"),
            tls_diagnostics.get("certificates"),
        )

    # On Android HOME may be unset or point at "/".  Other libraries resolve
    # caches/config via expanduser("~"), so point it at the private home too.
    if is_android():
        os.environ["HOME"] = resolved_home

    # Relative output folders ("Video", "Serie", ...) resolve against CWD.
    # Android's default CWD is "/" and is not writable.
    try:
        os.chdir(resolved_home)
    except OSError:
        pass

    return {
        "home": resolved_home,
        "output": resolved_output,
        "conf": conf_dir,
        "zlib_config": zlib_config_dir,
        "tls": tls_diagnostics,
    }
