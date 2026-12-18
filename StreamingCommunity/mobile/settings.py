"""Read/write the ``Conf/*.json`` files for the Android settings screen.

The structured tabs describe the most useful options; the raw JSON editor can
edit every file.  Writes are validated and atomic, and the live ConfigManager
is reloaded so changes apply without restarting the app.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import urllib.parse
from typing import Any

from StreamingCommunity import tls

logger = logging.getLogger(__name__)

CONF_FILE_NAMES = (
    "config.json",
    "login.json",
    "domains.json",
    "remote_cdm.json",
)

# Domains shown as editable fields; other sections remain available through
# the raw JSON editor.
_DOMAIN_SERVICES = (
    ("streamingcommunity", "StreamingCommunity"),
    ("altadefinizione", "Altadefinizione"),
    ("animeunity", "AnimeUnity"),
    ("animeworld", "AnimeWorld"),
    ("mangaworld", "MangaWorld"),
    ("zlibrary", "Z-Library"),
)

SETTINGS_TABS: tuple[dict[str, Any], ...] = (
    {
        "id": "download",
        "label": "Download",
        "fields": (
            {
                "file": "config.json",
                "path": "DOWNLOAD.thread_count",
                "label": "Thread download (1-16)",
                "kind": "int",
                "default": 8,
                "min": 1,
                "max": 16,
            },
            {
                "file": "config.json",
                "path": "DOWNLOAD.retry_count",
                "label": "Tentativi download",
                "kind": "int",
                "default": 30,
                "min": 1,
            },
            {
                "file": "config.json",
                "path": "DOWNLOAD.concurrent_download",
                "label": "Download paralleli",
                "kind": "bool",
                "default": True,
            },
            {
                "file": "config.json",
                "path": "DOWNLOAD.cleanup_tmp_folder",
                "label": "Pulisci cartella temporanea",
                "kind": "bool",
                "default": True,
            },
            {
                "file": "config.json",
                "path": "DOWNLOAD.hls_resume",
                "label": "Riprendi download HLS",
                "kind": "bool",
                "default": True,
            },
            {
                "file": "config.json",
                "path": "DOWNLOAD.mp4_resume",
                "label": "Riprendi download MP4",
                "kind": "bool",
                "default": True,
            },
            {
                "file": "config.json",
                "path": "DOWNLOAD.max_speed",
                "label": "Velocità massima (es. 5M, vuoto = illimitata)",
                "kind": "str",
                "default": "",
            },
            {
                "file": "config.json",
                "path": "DOWNLOAD.ytdlp_format",
                "label": "Formato yt-dlp personalizzato",
                "kind": "str",
                "default": "",
            },
        ),
    },
    {
        "id": "output",
        "label": "Output",
        "fields": (
            {
                "file": "config.json",
                "path": "OUTPUT.export_to_shared",
                "label": "Esporta in memoria condivisa",
                "kind": "bool",
                "default": True,
            },
            {
                "file": "config.json",
                "path": "OUTPUT.export_move",
                "label": "Sposta il file dopo l'esportazione",
                "kind": "bool",
                "default": True,
            },
            {
                "file": "config.json",
                "path": "OUTPUT.add_siteName",
                "label": "Aggiungi il nome servizio alla cartella",
                "kind": "bool",
                "default": False,
            },
            {
                "file": "config.json",
                "path": "OUTPUT.movie_folder_name",
                "label": "Cartella film",
                "kind": "str",
                "default": "Movie",
            },
            {
                "file": "config.json",
                "path": "OUTPUT.serie_folder_name",
                "label": "Cartella serie",
                "kind": "str",
                "default": "Serie",
            },
            {
                "file": "config.json",
                "path": "OUTPUT.anime_folder_name",
                "label": "Cartella anime",
                "kind": "str",
                "default": "Anime",
            },
            {
                "file": "config.json",
                "path": "OUTPUT.manga_folder_name",
                "label": "Cartella manga",
                "kind": "str",
                "default": "Manga",
            },
            {
                "file": "config.json",
                "path": "OUTPUT.book_folder_name",
                "label": "Cartella libri",
                "kind": "str",
                "default": "Books",
            },
            {
                "file": "config.json",
                "path": "OUTPUT.map_episode_name",
                "label": "Schema nome episodio",
                "kind": "str",
                "default": "%(episode_name) S%(season)E%(episode)",
            },
        ),
    },
    {
        "id": "network",
        "label": "Rete",
        "fields": (
            {
                "file": "config.json",
                "path": "REQUESTS.verify",
                "label": "Verifica certificati TLS",
                "kind": "bool",
                "default": True,
            },
            {
                "file": "config.json",
                "path": "REQUESTS.timeout",
                "label": "Timeout richieste (secondi)",
                "kind": "int",
                "default": 30,
                "min": 1,
            },
            {
                "file": "config.json",
                "path": "REQUESTS.max_retry",
                "label": "Tentativi richieste",
                "kind": "int",
                "default": 8,
                "min": 0,
            },
            {
                "file": "config.json",
                "path": "REQUESTS.use_proxy",
                "label": "Usa proxy",
                "kind": "bool",
                "default": False,
            },
            {
                "file": "config.json",
                "path": "REQUESTS.proxy.http",
                "label": "Proxy HTTP",
                "kind": "proxy",
                "default": "",
                "hint_text": "http://host:porta",
            },
            {
                "file": "config.json",
                "path": "REQUESTS.proxy.https",
                "label": "Proxy HTTPS",
                "kind": "proxy",
                "default": "",
                "hint_text": "http://host:porta",
            },
        ),
    },
    {
        "id": "zlibrary",
        "label": "Z-Library",
        "fields": (
            {
                "file": "login.json",
                "path": "zlibrary.email",
                "label": "Email account",
                "kind": "str",
                "default": "",
            },
            {
                "file": "login.json",
                "path": "zlibrary.password",
                "label": "Password",
                "kind": "str",
                "default": "",
                "secret": True,
                "strip": False,
            },
            {
                "file": "login.json",
                "path": "zlibrary.remix_userid",
                "label": "Remix user ID",
                "kind": "str",
                "default": "",
            },
            {
                "file": "login.json",
                "path": "zlibrary.remix_userkey",
                "label": "Remix user key",
                "kind": "str",
                "default": "",
                "secret": True,
                "strip": False,
            },
            {
                "file": "config.json",
                "path": "ZLIBRARY.search_count",
                "label": "Risultati per ricerca",
                "kind": "int",
                "default": 20,
                "min": 1,
                "max": 50,
            },
            {
                "file": "config.json",
                "path": "ZLIBRARY.default_language",
                "label": "Lingua predefinita (es. italian)",
                "kind": "str",
                "default": "",
            },
            {
                "file": "config.json",
                "path": "ZLIBRARY.default_extension",
                "label": "Formato predefinito (es. PDF)",
                "kind": "str",
                "default": "",
            },
            {
                "file": "config.json",
                "path": "ZLIBRARY.fetch_cover",
                "label": "Scarica copertina",
                "kind": "bool",
                "default": False,
            },
            {
                "file": "config.json",
                "path": "ZLIBRARY.proxy",
                "label": "Proxy Z-Library",
                "kind": "proxy",
                "default": "",
                "hint_text": "http://host:porta",
            },
            {
                "file": "config.json",
                "path": "ZLIBRARY.download_retries",
                "label": "Tentativi download libro",
                "kind": "int",
                "default": 3,
                "min": 1,
            },
        ),
    },
    {
        "id": "domains",
        "label": "Domini",
        "fields": tuple(
            {
                "file": "domains.json",
                "path": f"{service}.full_url",
                "label": label,
                "kind": "url",
                "default": "",
                "hint_text": "https://esempio.com",
            }
            for service, label in _DOMAIN_SERVICES
        ),
    },
)

_TABS_BY_ID = {tab["id"]: tab for tab in SETTINGS_TABS}
_LOCK = threading.RLock()


class SettingsError(RuntimeError):
    """Raised for invalid JSON, invalid values or file write failures."""


def conf_dir() -> str:
    """Return the writable ``Conf`` directory for the current app home."""
    home = os.environ.get("STREAMINGCOMMUNITY_HOME")
    base = os.path.abspath(os.path.expanduser(home)) if home else os.getcwd()
    return os.path.join(base, "Conf")


def _file_path(file_name: str) -> str:
    if file_name not in CONF_FILE_NAMES:
        raise SettingsError(f"File di configurazione non supportato: {file_name}")
    return os.path.join(conf_dir(), file_name)


def load_file(file_name: str) -> dict[str, Any]:
    """Read and validate one configuration file, returning ``{}`` if absent."""
    path = _file_path(file_name)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise SettingsError(
            f"{file_name}: JSON non valido (riga {exc.lineno})"
        ) from exc
    except OSError as exc:
        raise SettingsError(f"Impossibile leggere {file_name}: {exc}") from exc
    if not isinstance(data, dict):
        raise SettingsError(f"{file_name} deve contenere un oggetto JSON.")
    return data


def get_raw(file_name: str) -> str:
    """Return the file text for the raw editor (``{}`` if missing)."""
    path = _file_path(file_name)
    if not os.path.exists(path):
        return "{\n}\n"
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError as exc:
        raise SettingsError(f"Impossibile leggere {file_name}: {exc}") from exc


def get_path(data: dict[str, Any], path: str, default: Any = None) -> Any:
    current: Any = data
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current


def set_path(data: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    current = data
    for part in parts[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    current[parts[-1]] = value


def bool_value(value: Any) -> bool:
    """Normalise bools as well as the strings users may type in raw JSON."""
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "si", "sì", "on"}
    return bool(value)


_URL_SCHEMES = ("http", "https")
_PROXY_SCHEMES = ("http", "https", "socks4", "socks5", "socks5h")


def _validate_endpoint(
    text: str,
    label: str,
    schemes: tuple[str, ...],
    *,
    allow_empty: bool,
) -> str:
    """Validate and normalise a domain/proxy URL typed in the settings UI.

    Empty domains are allowed (the service falls back to its built-in host),
    while malformed values are rejected before anything is written so a typo
    cannot break the Android app on the next launch.
    """
    if not text:
        if allow_empty:
            return ""
        raise SettingsError(f"{label}: inserisci un indirizzo valido.")

    if any(char.isspace() for char in text):
        raise SettingsError(f"{label}: l'indirizzo non può contenere spazi.")

    try:
        parts = urllib.parse.urlsplit(text)
        _ = parts.port  # validates a malformed/out-of-range port
    except ValueError as exc:
        raise SettingsError(f"{label}: indirizzo non valido ({exc}).") from exc

    scheme = parts.scheme.lower()
    if scheme not in schemes:
        expected = " o ".join(f"{item}://" for item in schemes)
        raise SettingsError(f"{label}: usa un indirizzo {expected} valido.")
    if not parts.hostname:
        raise SettingsError(f"{label}: manca il nome host nell'indirizzo.")
    if parts.query or parts.fragment:
        raise SettingsError(
            f"{label}: l'indirizzo non deve contenere parametri o frammenti."
        )

    path = parts.path.rstrip("/")
    return urllib.parse.urlunsplit((scheme, parts.netloc, path, "", ""))


def _coerce(field: dict[str, Any], value: Any) -> Any:
    kind = field.get("kind", "str")
    label = field.get("label") or field.get("path", "Campo")

    if kind == "bool":
        if isinstance(value, bool):
            return value
        return bool_value(value)

    if kind == "int":
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError) as exc:
            raise SettingsError(f"{label}: inserisci un numero valido.") from exc
        minimum = field.get("min")
        maximum = field.get("max")
        if minimum is not None and number < minimum:
            raise SettingsError(f"{label}: il valore minimo è {minimum}.")
        if maximum is not None and number > maximum:
            raise SettingsError(f"{label}: il valore massimo è {maximum}.")
        return number

    text = "" if value is None else str(value)
    if field.get("strip", True):
        text = text.strip()
    if kind == "url":
        return _validate_endpoint(text, label, _URL_SCHEMES, allow_empty=True)
    if kind == "proxy":
        return _validate_endpoint(text, label, _PROXY_SCHEMES, allow_empty=True)
    return text


def tab_by_id(tab_id: str) -> dict[str, Any]:
    tab = _TABS_BY_ID.get(tab_id)
    if tab is None:
        raise SettingsError(f"Sezione impostazioni sconosciuta: {tab_id}")
    return tab


def read_tab_values(tab_id: str) -> dict[tuple[str, str], Any]:
    """Return ``{(file, path): value}`` for the fields of a structured tab."""
    tab = tab_by_id(tab_id)
    files: dict[str, dict[str, Any]] = {}
    values: dict[tuple[str, str], Any] = {}
    for field in tab["fields"]:
        file_name = field["file"]
        if file_name not in files:
            files[file_name] = load_file(file_name)
        path = field["path"]
        values[(file_name, path)] = get_path(
            files[file_name], path, field.get("default")
        )
    return values


def save_tab_values(
    tab_id: str, values: dict[tuple[str, str], Any]
) -> None:
    """Coerce, validate and save the fields of a structured tab."""
    tab = tab_by_id(tab_id)
    with _LOCK:
        files: dict[str, dict[str, Any]] = {}
        for field in tab["fields"]:
            key = (field["file"], field["path"])
            if key not in values:
                continue
            file_name = field["file"]
            if file_name not in files:
                files[file_name] = load_file(file_name)
            set_path(
                files[file_name],
                field["path"],
                _coerce(field, values[key]),
            )
        for file_name, data in files.items():
            _write_file(file_name, data)
    if files:
        _reload_runtime()


def save_raw(file_name: str, text: str) -> None:
    """Validate raw editor text as a JSON object and save it."""
    _file_path(file_name)  # validate the file name before parsing
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SettingsError(
            f"{file_name}: JSON non valido (riga {exc.lineno}, "
            f"colonna {exc.colno}): {exc.msg}"
        ) from exc
    if not isinstance(data, dict):
        raise SettingsError(f"{file_name} deve contenere un oggetto JSON.")
    with _LOCK:
        _write_file(file_name, data)
    _reload_runtime()


def _write_file(file_name: str, data: dict[str, Any]) -> None:
    path = _file_path(file_name)
    directory = os.path.dirname(path)
    try:
        os.makedirs(directory, exist_ok=True)
        fd, temporary = tempfile.mkstemp(
            prefix=".settings-", suffix=".json", dir=directory, text=True
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=4, ensure_ascii=False)
                handle.write("\n")
            os.replace(temporary, path)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
    except OSError as exc:
        raise SettingsError(f"Impossibile salvare {file_name}: {exc}") from exc


def zlibrary_summary() -> dict[str, Any]:
    """Return the active Z-Library configuration without making requests."""
    from StreamingCommunity.services.zlibrary import client as zclient

    return {
        "configured_domain": zclient.configured_domain(),
        "proxy": zclient.configured_proxy(),
        "has_credentials": bool(zclient.has_configured_credentials()),
        "storage_dir": str(zclient.storage_dir()),
        "tls": tls.tls_diagnostics(),
    }


def check_zlibrary() -> dict[str, Any]:
    """Probe the Z-Library mirrors using the saved configuration.

    Blocking network call: the settings UI runs it in a worker thread.
    """
    from StreamingCommunity.services.zlibrary import client as zclient

    return dict(zclient.mirror_report())


def _reload_runtime() -> None:
    """Apply saved files to the already-instantiated ConfigManager."""
    try:
        from StreamingCommunity.utils.config import config_manager
    except Exception:
        config_manager = None

    if config_manager is not None:
        try:
            config_manager.cache.clear()
            config_manager._load_config()
            config_manager._load_login()
            config_manager._update_settings_from_config()
            config_manager._load_site_data_from_file()
            if os.path.exists(config_manager.remote_cdm_path):
                config_manager._load_remote_cdm()
        except Exception:
            logger.warning("Could not reload configuration", exc_info=True)

    try:
        from StreamingCommunity.services.zlibrary import client as zclient

        zclient.reset_client()
    except Exception:
        pass

    try:
        from StreamingCommunity.mobile import api

        api.clear_cache()
    except Exception:
        pass
