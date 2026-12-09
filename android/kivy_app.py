"""Kivy shell for the headless downloader (Android v1).

Supported services: StreamingCommunity and Altadefinizione.  Both already use
the yt-dlp download engine, so the app only needs a thin UI on top of
:mod:`StreamingCommunity.mobile.api`.
"""

from __future__ import annotations

import os
import socket
import threading
import time
import traceback
import uuid

from kivy.animation import Animation
from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, RoundedRectangle, Triangle
from kivy.metrics import dp
from kivy.properties import BooleanProperty, NumericProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget
from kivy.utils import escape_markup

from wakelock import WakeLock

# AES-128 HLS is delegated to the bundled ffmpeg, which is linked against
# OpenSSL and can therefore fetch the https:// playlist itself.
#
# Android's DNS resolver can be slow when the same host is resolved many
# times during a download.  Cache successful lookups for a short TTL instead
# of for the whole process lifetime.
_DNS_TTL = 60.0
_orig_getaddrinfo = socket.getaddrinfo
_dns_cache: dict[tuple, tuple[float, list]] = {}
_dns_lock = threading.Lock()


def _cached_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    key = (host, port, family, type, proto, flags)
    now = time.monotonic()
    with _dns_lock:
        cached = _dns_cache.get(key)
        if cached is not None and now - cached[0] < _DNS_TTL:
            return cached[1]

    result = _orig_getaddrinfo(host, port, family, type, proto, flags)
    with _dns_lock:
        _dns_cache[key] = (now, result)
    return result


socket.getaddrinfo = _cached_getaddrinfo

# ``prepare`` must run before importing anything that instantiates ConfigManager.
from StreamingCommunity.mobile import bootstrap

PATHS = bootstrap.prepare()

from StreamingCommunity.mobile import api  # noqa: E402  (import order matters)

api.configure()


# ── theme ─────────────────────────────────────────────────────────────────
# Plain-Kivy dark theme: flat surfaces, rounded corners and one warm accent.
# Everything is drawn with canvas instructions, so the APK does not need any
# image assets beyond Kivy's default theme.
_BG = (0.043, 0.051, 0.071, 1)            # #0B0D12
_SURFACE = (0.082, 0.098, 0.129, 1)       # #151922
_SURFACE_HI = (0.110, 0.133, 0.173, 1)    # #1C222C
_SURFACE_DOWN = (0.149, 0.176, 0.227, 1)  # #262D3A
_BORDER = (0.157, 0.188, 0.243, 1)        # #28303E
_TEXT = (0.957, 0.969, 0.980, 1)          # #F4F7FA
_MUTED = (0.580, 0.631, 0.702, 1)         # #949FB3
_ACCENT = (0.902, 0.282, 0.302, 1)        # #E6484D
_ACCENT_DOWN = (0.741, 0.208, 0.227, 1)   # #BD353A
_ACCENT_SOFT = (0.208, 0.106, 0.118, 1)   # #351B1E
_GHOST_TEXT = (0.718, 0.757, 0.820, 1)    # #B7C1D1
_SUCCESS = (0.263, 0.831, 0.627, 1)       # #43D4A0
_ERROR = (0.969, 0.443, 0.443, 1)         # #F77171
_INFO_BG = (0.070, 0.086, 0.114, 1)       # #12161D
_ERROR_BG = (0.192, 0.082, 0.090, 1)      # #311517
_SUCCESS_BG = (0.071, 0.145, 0.122, 1)    # #12251F
_WARNING_BG = (0.180, 0.125, 0.063, 1)    # #2E2010
_WARNING = (0.949, 0.722, 0.294, 1)       # #F2B84B

_MUTED_HEX = "#949FB3"

_BUTTON_STYLES = {
    "primary": {
        "bg": _ACCENT,
        "down": _ACCENT_DOWN,
        "selected": _ACCENT_DOWN,
        "disabled_bg": (0.118, 0.133, 0.165, 1),
        "text": _TEXT,
        "disabled_text": (0.447, 0.486, 0.549, 1),
    },
    "secondary": {
        "bg": _SURFACE_HI,
        "down": _SURFACE_DOWN,
        "selected": _ACCENT_SOFT,
        "disabled_bg": (0.094, 0.110, 0.141, 1),
        "text": _TEXT,
        "disabled_text": (0.447, 0.486, 0.549, 1),
    },
    "ghost": {
        "bg": (0, 0, 0, 0),
        "down": (1, 1, 1, 0.07),
        "selected": _ACCENT_SOFT,
        "disabled_bg": (0, 0, 0, 0),
        "text": _GHOST_TEXT,
        "disabled_text": (0.361, 0.396, 0.463, 1),
    },
    "row": {
        "bg": _SURFACE,
        "down": _SURFACE_DOWN,
        "selected": _ACCENT_SOFT,
        "disabled_bg": _SURFACE,
        "text": _TEXT,
        "disabled_text": _MUTED,
    },
}

_STATUS_STYLES = {
    "info": (_INFO_BG, _TEXT),
    "success": (_SUCCESS_BG, _SUCCESS),
    "error": (_ERROR_BG, _ERROR),
    "warning": (_WARNING_BG, _WARNING),
}

_DOWNLOAD_STATUS_LABELS = {
    "starting": "Avvio",
    "downloading": "Download",
    "Downloading ...": "Download",
    "cancelling...": "Annullamento",
    "cancelled": "Annullato",
    "completed": "Completato",
    "failed": "Fallito",
    "timed_out": "Tempo scaduto",
}


def _truncate(value: object, limit: int = 160) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _clean_text(value: object) -> str:
    """Collapse whitespace so API-provided titles stay on one line."""
    return " ".join(str(value or "").split())


def _fit_text(widget: Label, inset: float = 0.0) -> Label:
    """Keep ``text_size`` in sync with the widget width.

    The text block is centred by Kivy's default style, so a horizontal inset
    creates the visual padding while keeping ``halign='left'`` usable.
    """

    def _update(instance, size):
        instance.text_size = (max(0.0, size[0] - inset), None)

    widget.bind(size=_update)
    _update(widget, widget.size)
    return widget


def _ffmpeg_hint() -> str:
    """Return a short ffmpeg status string for the status bar."""
    try:
        from StreamingCommunity.setup import get_ffmpeg_path

        path = get_ffmpeg_path()
    except Exception:
        path = None

    if path:
        return "Pronto · ffmpeg disponibile"
    return "Attenzione: ffmpeg non trovato (serve per unire video e audio)"


def _request_storage_permission() -> None:
    """Ask for WRITE_EXTERNAL_STORAGE on Android 9 and older.

    Android 10+ exports through MediaStore, which needs no permission.  On
    older releases the fallback copies into /sdcard/Movies directly.
    """
    try:
        from jnius import autoclass

        if int(autoclass("android.os.Build$VERSION").SDK_INT) >= 29:
            return
        from android.permissions import Permission, request_permissions

        request_permissions([Permission.WRITE_EXTERNAL_STORAGE])
    except Exception:
        pass


def _style_android_system_bars() -> None:
    """Match the Android status/navigation bars to the app background."""
    if not os.environ.get("ANDROID_ARGUMENT"):
        return
    try:
        from jnius import autoclass

        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        window = activity.getWindow()
        layout = autoclass("android.view.WindowManager$LayoutParams")
        window.addFlags(layout.FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS)
        color = autoclass("android.graphics.Color").parseColor("#0B0D12")
        window.setStatusBarColor(color)
        window.setNavigationBarColor(color)
    except Exception:
        pass


def _destination_hint() -> str:
    if os.environ.get("ANDROID_ARGUMENT"):
        try:
            from StreamingCommunity.mobile import saf

            label = saf.saved_label()
            if label:
                return label
        except Exception:
            pass
        return "Movies/StreamingCommunity"
    return PATHS["output"]


def _destination_markup() -> str:
    return (
        "[color=" + _MUTED_HEX + "]Salva in:[/color] "
        + escape_markup(_destination_hint())
    )


def _can_pick_directory() -> bool:
    if not os.environ.get("ANDROID_ARGUMENT"):
        return False
    try:
        from StreamingCommunity.mobile import saf

        return saf.is_android()
    except Exception:
        return False


# ── themed widgets ────────────────────────────────────────────────────────
class RoundedButton(Button):
    """Button with a canvas-drawn rounded background.

    Plain Kivy widgets are used on purpose: the Android v1 build avoids
    KivyMD while still getting consistent colours and press feedback.
    """

    selected = BooleanProperty(False)

    def __init__(self, text: str = "", *, variant: str = "secondary",
                 radius: float = dp(13), **kwargs):
        kwargs.setdefault("background_normal", "")
        kwargs.setdefault("background_down", "")
        kwargs.setdefault("background_disabled_normal", "")
        kwargs.setdefault("background_disabled_down", "")
        kwargs.setdefault("background_color", (0, 0, 0, 0))
        self._variant = variant
        self._radius = radius
        super().__init__(text=text, **kwargs)

        style = _BUTTON_STYLES.get(variant, _BUTTON_STYLES["secondary"])
        with self.canvas.before:
            self._bg_color = Color(*style["bg"])
            self._bg_rect = RoundedRectangle(radius=[radius])

        self.color = style["text"]
        self.bind(
            pos=self._paint,
            size=self._paint,
            state=self._paint,
            disabled=self._paint,
            selected=self._paint,
        )
        self._paint()

    def _paint(self, *_args):
        style = _BUTTON_STYLES.get(self._variant, _BUTTON_STYLES["secondary"])
        if self.disabled:
            background = style["disabled_bg"]
            foreground = style["disabled_text"]
        elif self.state == "down":
            background = style["down"]
            foreground = style["text"]
        elif self.selected:
            background = style["selected"]
            foreground = style["text"]
        else:
            background = style["bg"]
            foreground = style["text"]

        self._bg_color.rgba = background
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._bg_rect.radius = [self._radius]
        self.color = foreground


class RowButton(RoundedButton):
    """Left-aligned list row with an accent marker when selected."""

    def __init__(self, text: str = "", **kwargs):
        kwargs.setdefault("markup", True)
        kwargs.setdefault("halign", "left")
        kwargs.setdefault("valign", "middle")
        kwargs.setdefault("shorten", True)
        kwargs.setdefault("shorten_from", "right")
        kwargs.setdefault("max_lines", 1)
        super().__init__(text=text, variant="row", radius=dp(12), **kwargs)
        _fit_text(self, dp(32))

        with self.canvas.before:
            self._marker_color = Color(0, 0, 0, 0)
            self._marker = RoundedRectangle(radius=[dp(2)])

        self.bind(pos=self._paint_row, size=self._paint_row,
                  selected=self._paint_row)
        self._paint_row()

    def _paint_row(self, *_args):
        self._marker_color.rgba = _ACCENT if self.selected else (0, 0, 0, 0)
        self._marker.pos = (self.x + dp(2), self.y + dp(11))
        self._marker.size = (dp(3), max(0.0, self.height - dp(22)))


class ThemedSpinnerOption(RoundedButton):
    def __init__(self, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(44))
        super().__init__(
            variant="row",
            radius=dp(8),
            font_size="13sp",
            **kwargs,
        )


class ThemedSpinner(Spinner):
    def __init__(self, **kwargs):
        kwargs.setdefault("background_normal", "")
        kwargs.setdefault("background_down", "")
        kwargs.setdefault("background_disabled_normal", "")
        kwargs.setdefault("background_disabled_down", "")
        kwargs.setdefault("background_color", (0, 0, 0, 0))
        kwargs.setdefault("font_size", "13sp")
        kwargs.setdefault("color", _TEXT)
        kwargs.setdefault("option_cls", ThemedSpinnerOption)
        super().__init__(**kwargs)

        with self.canvas.before:
            self._bg_color = Color(*_SURFACE_HI)
            self._bg_rect = RoundedRectangle(radius=[dp(13)])
            self._chevron_color = Color(*_MUTED)
            self._chevron = Triangle()

        self.bind(pos=self._paint, size=self._paint, state=self._paint,
                  disabled=self._paint)
        self._paint()

    def _paint(self, *_args):
        if self.disabled:
            background = (0.094, 0.110, 0.141, 1)
            foreground = (0.447, 0.486, 0.549, 1)
            chevron = (0.361, 0.396, 0.463, 1)
        elif self.state == "down":
            background = _SURFACE_DOWN
            foreground = _TEXT
            chevron = _TEXT
        else:
            background = _SURFACE_HI
            foreground = _TEXT
            chevron = _MUTED

        self._bg_color.rgba = background
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._chevron_color.rgba = chevron

        # Small downward triangle hinting that the control opens a menu.
        right = self.right - dp(13)
        cy = self.center_y
        self._chevron.points = [
            right - dp(9), cy + dp(2.5),
            right, cy + dp(2.5),
            right - dp(4.5), cy - dp(2.5),
        ]
        self.color = foreground


class ThemedTextInput(TextInput):
    """TextInput without the default atlas background, with focus outline."""

    def __init__(self, **kwargs):
        kwargs.setdefault("background_normal", "")
        kwargs.setdefault("background_active", "")
        kwargs.setdefault("background_disabled_normal", "")
        kwargs.setdefault("background_color", (0, 0, 0, 0))
        kwargs.setdefault("foreground_color", _TEXT)
        kwargs.setdefault("disabled_foreground_color", _MUTED)
        kwargs.setdefault("hint_text_color", _MUTED)
        kwargs.setdefault("cursor_color", _ACCENT)
        kwargs.setdefault("selection_color", (*_ACCENT[:3], 0.35))
        kwargs.setdefault("font_size", "15sp")
        kwargs.setdefault("padding", [dp(13), dp(11)])
        super().__init__(**kwargs)

        # TextInput draws its caret and its hint/foreground colour in
        # ``canvas.before``.  Insert our background at the very start of that
        # canvas, otherwise its Color instruction would also tint the text (and
        # the opaque rectangle would cover the caret).
        self._border_color = Color(*_BORDER)
        self._border_rect = RoundedRectangle(radius=[dp(13)])
        self._bg_color = Color(*_SURFACE_HI)
        self._bg_rect = RoundedRectangle(radius=[dp(12)])
        before = self.canvas.before
        before.insert(0, self._bg_rect)
        before.insert(0, self._bg_color)
        before.insert(0, self._border_rect)
        before.insert(0, self._border_color)

        self.bind(pos=self._paint, size=self._paint, focus=self._paint,
                  disabled=self._paint)
        self._paint()

    def _paint(self, *_args):
        focused = bool(self.focus) and not self.disabled
        self._border_color.rgba = _ACCENT if focused else _BORDER
        self._bg_color.rgba = _SURFACE_DOWN if focused else _SURFACE_HI

        self._border_rect.pos = self.pos
        self._border_rect.size = self.size
        self._bg_rect.pos = (self.x + dp(1), self.y + dp(1))
        self._bg_rect.size = (
            max(0.0, self.width - dp(2)),
            max(0.0, self.height - dp(2)),
        )


class Card(BoxLayout):
    """Rounded surface with a one-pixel border."""

    def __init__(self, *, bg=_SURFACE, border=_BORDER, radius=dp(16), **kwargs):
        super().__init__(**kwargs)
        self._radius = radius
        with self.canvas.before:
            self._border_color = Color(*border)
            self._border_rect = RoundedRectangle(radius=[radius])
            self._bg_color = Color(*bg)
            self._bg_rect = RoundedRectangle(radius=[max(dp(1), radius - dp(1))])

        self.bind(pos=self._paint, size=self._paint)
        self._paint()

    def _paint(self, *_args):
        self._border_rect.pos = self.pos
        self._border_rect.size = self.size
        self._bg_rect.pos = (self.x + dp(1), self.y + dp(1))
        self._bg_rect.size = (
            max(0.0, self.width - dp(2)),
            max(0.0, self.height - dp(2)),
        )


class StatusBanner(Label):
    """Small tinted banner used for search/download feedback."""

    def __init__(self, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(42))
        kwargs.setdefault("font_size", "12sp")
        kwargs.setdefault("color", _TEXT)
        kwargs.setdefault("halign", "left")
        kwargs.setdefault("valign", "middle")
        kwargs.setdefault("max_lines", 2)
        kwargs.setdefault("shorten", False)
        super().__init__(**kwargs)
        _fit_text(self, dp(24))

        with self.canvas.before:
            self._bg_color = Color(*_INFO_BG)
            self._bg_rect = RoundedRectangle(radius=[dp(10)])
            self._marker_color = Color(*_TEXT)
            self._marker = RoundedRectangle(radius=[dp(1.5)])

        self.bind(pos=self._paint, size=self._paint)
        self._paint()

    def _paint(self, *_args):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._marker.pos = (self.x + dp(1), self.y + dp(8))
        self._marker.size = (dp(3), max(0.0, self.height - dp(16)))

    def set_message(self, text: str, kind: str = "info") -> None:
        background, foreground = _STATUS_STYLES.get(
            kind, _STATUS_STYLES["info"]
        )
        self._bg_color.rgba = background
        self._marker_color.rgba = foreground
        self.color = foreground
        self.text = text


class ThemedProgressBar(Widget):
    """Rounded two-tone progress track."""

    value = NumericProperty(0)
    max = NumericProperty(100)

    def __init__(self, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(8))
        super().__init__(**kwargs)

        with self.canvas:
            self._track_color = Color(*_SURFACE_HI)
            self._track = RoundedRectangle(radius=[dp(4)])
            self._fill_color = Color(*_ACCENT)
            self._fill = RoundedRectangle(radius=[dp(4)])

        self.bind(pos=self._paint, size=self._paint, value=self._paint,
                  max=self._paint)
        self._paint()

    def _paint(self, *_args):
        self._track.pos = self.pos
        self._track.size = self.size

        maximum = self.max or 100
        try:
            ratio = float(self.value) / float(maximum)
        except (TypeError, ValueError, ZeroDivisionError):
            ratio = 0.0
        ratio = min(1.0, max(0.0, ratio))

        self._fill.pos = self.pos
        self._fill.size = (self.width * ratio, self.height)


class AccentRule(Widget):
    """Vertical brand accent used next to the app title."""

    def __init__(self, **kwargs):
        kwargs.setdefault("size_hint_x", None)
        kwargs.setdefault("width", dp(4))
        super().__init__(**kwargs)
        with self.canvas:
            self._color = Color(*_ACCENT)
            self._rect = RoundedRectangle(radius=[dp(2)])
        self.bind(pos=self._paint, size=self._paint)
        self._paint()

    def _paint(self, *_args):
        self._rect.pos = (self.x, self.y + dp(8))
        self._rect.size = (self.width, max(0.0, self.height - dp(16)))


def _section_label(text: str) -> Label:
    label = Label(
        text=f"[b]{text}[/b]",
        markup=True,
        color=_MUTED,
        font_size="10sp",
        size_hint_y=None,
        height=dp(18),
        halign="left",
        valign="middle",
    )
    return _fit_text(label, dp(32))


def _placeholder_label(text: str) -> Label:
    label = Label(
        text=text,
        color=_MUTED,
        font_size="12sp",
        size_hint_y=None,
        height=dp(46),
        halign="center",
        valign="middle",
    )
    return _fit_text(label, dp(24))


class SearchResultButton(RowButton):
    def __init__(self, entry: dict, on_pick, **kwargs):
        self.entry = entry
        name = escape_markup(_clean_text(entry.get("name")) or "Senza titolo")
        year = _clean_text(entry.get("year"))
        kind = "Serie" if entry.get("type") == "tv" else "Film"
        meta = " · ".join(part for part in (year, kind) if part)
        text = (
            f"[b]{name}[/b]\n"
            f"[color={_MUTED_HEX}][size=11sp]{meta}[/size][/color]"
        )
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(60))
        kwargs.setdefault("max_lines", 2)
        super().__init__(text=text, **kwargs)
        self.bind(on_release=lambda *_: on_pick(entry))


class EpisodeButton(RowButton):
    def __init__(self, season: int, episode: dict, on_pick, **kwargs):
        self.season = season
        self.index = int(episode.get("index") or 0)
        name = escape_markup(
            _clean_text(episode.get("name"))
            or f"Episodio {self.index}"
        )
        text = (
            f"[b]E{self.index:02d}[/b]   "
            f"[color={_MUTED_HEX}]{name}[/color]"
        )
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(46))
        kwargs.setdefault("max_lines", 1)
        super().__init__(text=text, **kwargs)
        self.bind(on_release=lambda *_: on_pick(season, episode))


class MobileRoot(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(
            orientation="vertical",
            padding=[dp(10), dp(8), dp(10), dp(8)],
            spacing=dp(8),
            **kwargs,
        )

        self.service_ids: dict[str, str] = {}
        self.entry: dict | None = None
        self.selection: tuple[int, int] | None = None
        self.seasons: dict[int, list[dict]] = {}
        self.download_id: str | None = None
        self._busy = False
        self._wakelock = WakeLock()
        self._result_buttons: list[SearchResultButton] = []
        self._episode_buttons: list[EpisodeButton] = []

        self._build_header()
        self._build_destination()
        self._build_main()
        self._build_download_bar()

        hint = _ffmpeg_hint()
        self._set_status(
            hint, "warning" if hint.startswith("Attenzione") else "info"
        )
        self._sync_download_button()

        Clock.schedule_interval(self._poll_download, 0.5)

    # ── layout ────────────────────────────────────────────────────────────
    def _build_header(self):
        brand = BoxLayout(size_hint_y=None, height=dp(30), spacing=dp(9))
        brand.add_widget(AccentRule())

        title = Label(
            text="[b]StreamingCommunity[/b]",
            markup=True,
            color=_TEXT,
            font_size="19sp",
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            max_lines=1,
        )
        brand.add_widget(_fit_text(title))
        self.title_label = title

        badge = Label(
            text="MOBILE",
            color=_MUTED,
            font_size="9sp",
            bold=True,
            size_hint_x=None,
            width=dp(54),
            halign="right",
            valign="middle",
        )
        brand.add_widget(_fit_text(badge))
        self.add_widget(brand)

        row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(7))
        self.service_spinner = ThemedSpinner(
            text="StreamingCommunity",
            font_size="12sp",
            size_hint_x=None,
            width=dp(142),
        )
        for service in api.list_services():
            self.service_ids[service["label"]] = service["id"]
            self.service_spinner.values.append(service["label"])
        row.add_widget(self.service_spinner)

        self.query_input = ThemedTextInput(
            hint_text="Titolo…",
            multiline=False,
            write_tab=False,
        )
        self.query_input.bind(on_text_validate=lambda *_: self.search())
        row.add_widget(self.query_input)

        self.search_button = RoundedButton(
            text="Cerca",
            variant="primary",
            size_hint_x=None,
            width=dp(68),
            font_size="13sp",
            bold=True,
        )
        self.search_button.bind(on_release=lambda *_: self.search())
        row.add_widget(self.search_button)
        self.add_widget(row)

        self.status = StatusBanner()
        self.add_widget(self.status)

    def _build_destination(self):
        card = Card(
            orientation="vertical",
            size_hint_y=None,
            height=dp(72),
            padding=[dp(12), dp(7), dp(12), dp(7)],
            spacing=dp(3),
        )

        self.destination_label = Label(
            text=_destination_markup(),
            markup=True,
            color=_TEXT,
            size_hint_y=None,
            height=dp(18),
            font_size="12sp",
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            max_lines=1,
        )
        card.add_widget(_fit_text(self.destination_label))

        row = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(7))
        self.destination_button = RoundedButton(
            text="Scegli cartella",
            variant="secondary",
            font_size="12sp",
            disabled=not _can_pick_directory(),
        )
        self.destination_button.bind(
            on_release=lambda *_: self.choose_destination()
        )
        row.add_widget(self.destination_button)

        self.reset_destination_button = RoundedButton(
            text="Predefinita",
            variant="ghost",
            font_size="12sp",
            size_hint_x=None,
            width=dp(94),
            disabled=not _can_pick_directory(),
        )
        self.reset_destination_button.bind(
            on_release=lambda *_: self.reset_destination()
        )
        row.add_widget(self.reset_destination_button)
        card.add_widget(row)
        self.add_widget(card)

    def _build_main(self):
        self._scroll = ScrollView(
            size_hint=(1, 1),
            bar_width=dp(3),
            bar_color=(*_ACCENT[:3], 0.55),
            bar_inactive_color=(0, 0, 0, 0),
            scroll_type=["bars", "content"],
        )
        self._content = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(8),
            padding=[0, dp(2), 0, dp(8)],
        )
        self._content.bind(
            minimum_height=self._content.setter("height")
        )

        self.results_heading = _section_label("RISULTATI")
        self._content.add_widget(self.results_heading)

        self.results_grid = GridLayout(
            cols=1, spacing=dp(6), size_hint_y=None
        )
        self.results_grid.bind(
            minimum_height=self.results_grid.setter("height")
        )
        self.results_grid.add_widget(
            _placeholder_label("Cerca un titolo per iniziare.")
        )
        self._content.add_widget(self.results_grid)

        # Series-only sections are added to the scroll content on demand.
        self.details_box = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            height=dp(68),
            spacing=dp(6),
        )
        self.details_box.add_widget(_section_label("STAGIONI"))
        self.season_spinner = ThemedSpinner(
            text="Stagioni",
            disabled=True,
            size_hint_y=None,
            height=dp(44),
        )
        self.season_spinner.bind(text=self._on_season)
        self.details_box.add_widget(self.season_spinner)

        self.episodes_box = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(6),
        )
        self.episodes_box.bind(
            minimum_height=self.episodes_box.setter("height")
        )
        self.episodes_heading = _section_label("EPISODI")
        self.episodes_box.add_widget(self.episodes_heading)
        self.episodes_grid = GridLayout(
            cols=1, spacing=dp(6), size_hint_y=None
        )
        self.episodes_grid.bind(
            minimum_height=self.episodes_grid.setter("height")
        )
        self.episodes_box.add_widget(self.episodes_grid)

        self._scroll.add_widget(self._content)
        self.add_widget(self._scroll)

    def _build_download_bar(self):
        card = Card(
            orientation="vertical",
            size_hint_y=None,
            height=dp(104),
            padding=[dp(12), dp(10), dp(12), dp(10)],
            spacing=dp(7),
        )

        row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        self.download_button = RoundedButton(
            text="Scarica",
            variant="primary",
            font_size="15sp",
            bold=True,
            disabled=True,
        )
        self.download_button.bind(
            on_release=lambda *_: self.start_download()
        )
        row.add_widget(self.download_button)

        self.cancel_button = RoundedButton(
            text="Annulla",
            variant="ghost",
            font_size="13sp",
            size_hint_x=None,
            width=dp(86),
            disabled=True,
        )
        self.cancel_button.bind(
            on_release=lambda *_: self.cancel_download()
        )
        row.add_widget(self.cancel_button)
        card.add_widget(row)

        self.progress = ThemedProgressBar(max=100, value=0)
        card.add_widget(self.progress)

        self.progress_label = Label(
            text="Pronto",
            size_hint_y=None,
            height=dp(18),
            font_size="11sp",
            color=_MUTED,
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            max_lines=1,
        )
        card.add_widget(_fit_text(self.progress_label))
        self.add_widget(card)

    # ── helpers ───────────────────────────────────────────────────────────
    def _service_id(self) -> str:
        return self.service_ids.get(
            self.service_spinner.text, "streamingcommunity"
        )

    def _set_status(self, message: object, kind: str = "info"):
        self.status.set_message(_truncate(message, 220), kind)

    def _set_progress(self, message: object, kind: str = "info"):
        self.progress_label.text = _truncate(message, 120)
        self.progress_label.color = {
            "info": _MUTED,
            "success": _SUCCESS,
            "error": _ERROR,
        }.get(kind, _MUTED)

    def _set_busy(self, busy: bool):
        self._busy = busy
        self.search_button.disabled = busy
        self.service_spinner.disabled = busy
        self.cancel_button.disabled = not (busy and self.download_id)
        self._sync_download_button()

    def _sync_download_button(self):
        if self.entry is None:
            text = "Scarica"
            enabled = False
        elif (self.entry.get("type") or "film") != "tv":
            text = "Scarica film"
            enabled = True
        elif self.selection is not None:
            season, episode = self.selection
            text = f"Scarica S{season}E{episode:02d}"
            enabled = True
        else:
            text = "Scegli un episodio"
            enabled = False

        self.download_button.text = text
        self.download_button.disabled = self._busy or not enabled

    def _attach_series_sections(self):
        if self.details_box.parent is None:
            self._content.add_widget(self.details_box)
        if self.episodes_box.parent is None:
            self._content.add_widget(self.episodes_box)

    def _detach_series_sections(self):
        for box in (self.details_box, self.episodes_box):
            if box.parent is not None:
                box.parent.remove_widget(box)

    def _clear_details(self):
        self.selection = None
        self.seasons.clear()
        self.season_spinner.values = []
        self.season_spinner.text = "Stagioni"
        self.season_spinner.disabled = True
        self.episodes_grid.clear_widgets()
        self.episodes_heading.text = "[b]EPISODI[/b]"
        self._episode_buttons = []
        self._detach_series_sections()
        self._sync_download_button()

    def _scroll_to_details(self):
        """Put the season selector at the top of the viewport.

        ``ScrollView.scroll_to`` only guarantees minimal visibility, which for
        a short details box leaves the episodes below the fold.  Aligning the
        box explicitly shows the season spinner and the first episodes.
        """
        if self.details_box.parent is None:
            return
        travel = self._content.height - self._scroll.height
        if travel <= 0:
            return
        target = (self.details_box.top - self._scroll.height) / travel
        target = min(1.0, max(0.0, target))
        Animation(scroll_y=target, d=0.25, t="out_quad").start(self._scroll)

    # ── destination ───────────────────────────────────────────────────────
    def _refresh_destination(self):
        self.destination_label.text = _destination_markup()

    def choose_destination(self):
        if not _can_pick_directory():
            return

        try:
            from StreamingCommunity.mobile import saf
        except Exception as exc:
            self._set_status(
                f"Selettore cartella non disponibile: {exc}", "error"
            )
            return

        self._set_status("Scegli la cartella di salvataggio…")
        saf.choose_directory(
            lambda uri, label: Clock.schedule_once(
                lambda *_: self._on_destination_chosen(uri, label), 0
            )
        )

    def _on_destination_chosen(self, uri, label):
        if not uri:
            self._set_status(
                "Nessuna cartella selezionata: resta il percorso predefinito."
            )
            return
        self._refresh_destination()
        self._set_status(
            f"I download verranno salvati in: {label or uri}", "success"
        )

    def reset_destination(self):
        try:
            from StreamingCommunity.mobile import saf

            saf.clear_destination()
        except Exception as exc:
            self._set_status(
                f"Impossibile ripristinare la cartella: {exc}", "error"
            )
            return
        self._refresh_destination()
        self._set_status("Cartella predefinita ripristinata.", "success")

    def _run_bg(self, func, on_success, on_error=None):
        if self._busy:
            return

        self._set_busy(True)

        def worker():
            try:
                result = func()
            except Exception as exc:  # surface to the UI thread
                traceback.print_exc()
                Clock.schedule_once(
                    lambda *_, err=exc: self._finish_bg(
                        None, err, on_success, on_error
                    ),
                    0,
                )
                return

            Clock.schedule_once(
                lambda *_, res=result: self._finish_bg(
                    res, None, on_success, on_error
                ),
                0,
            )

        threading.Thread(target=worker, daemon=True).start()

    def _finish_bg(self, result, error, on_success, on_error):
        self._set_busy(False)
        if error is not None:
            if on_error:
                on_error(error)
            else:
                self._set_status(f"Errore: {error}", "error")
            return
        on_success(result)

    # ── search ────────────────────────────────────────────────────────────
    def search(self):
        query = self.query_input.text.strip()
        if not query:
            self._set_status("Inserisci un titolo da cercare.", "warning")
            return

        service = self._service_id()
        self._set_status("Ricerca in corso…")
        self._run_bg(
            lambda: api.search(service, query),
            self._render_results,
            lambda exc: self._set_status(
                f"Ricerca fallita: {exc}", "error"
            ),
        )

    def _render_results(self, entries: list[dict]):
        self.results_grid.clear_widgets()
        self._result_buttons = []
        self.entry = None
        self._clear_details()

        if not entries:
            self.results_heading.text = "[b]RISULTATI[/b]"
            self.results_grid.add_widget(
                _placeholder_label(
                    "Nessun risultato. Prova con un altro titolo."
                )
            )
            self._set_status("Nessun risultato.")
            self._scroll.scroll_y = 1
            return

        self.results_heading.text = (
            f"[b]RISULTATI[/b]  "
            f"[color={_MUTED_HEX}]{len(entries)}[/color]"
        )
        for entry in entries:
            button = SearchResultButton(entry, self._on_entry)
            self._result_buttons.append(button)
            self.results_grid.add_widget(button)

        self._set_status(
            f"{len(entries)} risultati · seleziona un titolo"
        )
        self._scroll.scroll_y = 1

    def _on_entry(self, entry: dict):
        if self._busy:
            return

        self.entry = entry
        self._clear_details()

        for button in self._result_buttons:
            button.selected = button.entry is entry

        if (entry.get("type") or "film") != "tv":
            self._sync_download_button()
            self._set_status(f"Film selezionato: {entry.get('name')}")
            return

        self._set_status(f"Carico le stagioni di {entry.get('name')}…")
        service = self._service_id()
        self._run_bg(
            lambda: api.get_details(service, entry),
            self._render_series,
            lambda exc: self._set_status(
                f"Stagioni non disponibili: {exc}", "error"
            ),
        )

    def _render_series(self, details: dict):
        seasons = details.get("seasons") or []
        if not seasons:
            self._set_status("Nessuna stagione trovata.", "error")
            return

        self.seasons.clear()
        labels = []
        for season in seasons:
            number = season.get("number")
            self.seasons[number] = season.get("episodes") or []
            labels.append(f"S{number}")

        self._attach_series_sections()
        self.season_spinner.values = labels
        self.season_spinner.disabled = False
        self.season_spinner.text = labels[0]
        self._render_episodes(seasons[0].get("number"))
        self._set_status(
            f"{len(seasons)} stagioni · scegli un episodio"
        )
        Clock.schedule_once(lambda *_: self._scroll_to_details(), 0.15)

    def _on_season(self, _spinner, text: str):
        if self._busy or not text.startswith("S"):
            return
        try:
            number = int(text[1:])
        except ValueError:
            return
        self._render_episodes(number)
        episodes = self.seasons.get(number, [])
        self._set_status(
            f"Stagione S{number} · {len(episodes)} episodi"
        )
        Clock.schedule_once(lambda *_: self._scroll_to_details(), 0.1)

    def _render_episodes(self, season_number):
        self.episodes_grid.clear_widgets()
        self._episode_buttons = []
        self.selection = None
        self._sync_download_button()

        episodes = self.seasons.get(season_number, [])
        self.episodes_heading.text = (
            f"[b]EPISODI[/b]  "
            f"[color={_MUTED_HEX}]S{season_number}[/color]"
        )
        for episode in episodes:
            button = EpisodeButton(
                season_number, episode, self._on_episode
            )
            self._episode_buttons.append(button)
            self.episodes_grid.add_widget(button)

        if not episodes:
            self.episodes_grid.add_widget(
                _placeholder_label("Nessun episodio per questa stagione.")
            )
            self._set_status("Nessun episodio per questa stagione.")

    def _on_episode(self, season: int, episode: dict):
        if self._busy:
            return
        index = int(episode.get("index") or 0)
        self.selection = (season, index)
        for button in self._episode_buttons:
            button.selected = (
                button.season == season and button.index == index
            )
        self._sync_download_button()
        name = _clean_text(episode.get("name"))
        suffix = f" · {name}" if name else ""
        self._set_status(f"Selezionato S{season}E{index:02d}{suffix}")

    # ── download ──────────────────────────────────────────────────────────
    def start_download(self):
        if self._busy or not self.entry:
            return

        season = episode = None
        if self.selection:
            season, episode = self.selection

        self.download_id = uuid.uuid4().hex[:12]
        service = self._service_id()
        entry = self.entry
        download_id = self.download_id
        self.progress.value = 0
        self._set_progress("Avvio download…")
        self._set_status("Download in corso…")
        self._set_busy(True)
        self._wakelock.acquire()

        def worker():
            try:
                result = api.download(
                    service,
                    entry,
                    season=season,
                    episode=episode,
                    download_id=download_id,
                )
            except Exception as exc:
                traceback.print_exc()
                Clock.schedule_once(
                    lambda *_: self._download_finished(
                        {
                            "success": False,
                            "error": str(exc),
                        }
                    ),
                    0,
                )
                return

            Clock.schedule_once(
                lambda *_: self._download_finished(result), 0
            )

        threading.Thread(target=worker, daemon=True).start()

    def _download_finished(self, result: dict):
        self._wakelock.release()
        # Stop polling immediately: the tracker has the final state already
        # and would otherwise overwrite the message below every 0.5s.
        self.download_id = None
        self._set_busy(False)

        if result.get("success"):
            self.progress.value = 100
            path = result.get("path")
            if (
                os.environ.get("ANDROID_ARGUMENT")
                and not result.get("exported")
            ):
                self._set_progress("Completato (memoria privata)")
                self._set_status(
                    "File salvato nella memoria privata: esportazione in "
                    f"{_destination_hint()} non riuscita",
                    "error",
                )
            else:
                self._set_progress("Completato", "success")
                self._set_status(f"Salvato in {path}", "success")
        elif (result.get("error") or "") == "cancelled":
            self._set_progress("Download annullato")
            self._set_status("Download annullato.")
        else:
            error = result.get("error") or "errore"
            self._set_progress("Download fallito", "error")
            self._set_status(f"Download fallito: {error}", "error")

        self._sync_download_button()

    def cancel_download(self):
        if not self.download_id:
            return
        api.cancel(self.download_id)
        self.cancel_button.disabled = True
        self._set_progress("Annullamento…")
        self._set_status("Annullamento in corso…")

    def _poll_download(self, _dt):
        if not self.download_id:
            return

        state = api.download_state(self.download_id)
        if not state:
            return

        try:
            value = float(state.get("progress") or 0)
        except (TypeError, ValueError):
            value = 0.0
        self.progress.value = value

        raw_status = str(state.get("status") or "")
        status = _DOWNLOAD_STATUS_LABELS.get(raw_status, raw_status)
        percentage = f"{value:.1f}%".replace(".", ",")
        parts = [
            status,
            percentage,
            str(state.get("speed") or ""),
            str(state.get("size") or ""),
        ]
        self._set_progress(" · ".join(part for part in parts if part))


class StreamingCommunityMobileApp(App):
    title = "StreamingCommunity"

    def build(self):
        Window.clearcolor = _BG
        Window.softinput_mode = "below_target"
        _style_android_system_bars()
        _request_storage_permission()
        self.root_widget = MobileRoot()
        return self.root_widget

    def on_stop(self):
        root = getattr(self, "root_widget", None)
        if root is not None:
            root._wakelock.release()


def main():
    StreamingCommunityMobileApp().run()


if __name__ == "__main__":
    main()
