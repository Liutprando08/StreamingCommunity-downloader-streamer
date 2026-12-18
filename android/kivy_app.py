"""Kivy shell for the headless downloader (Android v1).

Supported services are declared in :data:`StreamingCommunity.mobile.api.SERVICES`
(video, anime, manga and books).  They all go through the shared download
engine, so the app only needs a thin UI on top of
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
from kivy.graphics import (
    Color,
    Ellipse,
    Line,
    Rectangle,
    RoundedRectangle,
    Triangle,
)
from kivy.graphics.texture import Texture
from kivy.metrics import dp
from kivy.properties import BooleanProperty, NumericProperty
from kivy.uix.anchorlayout import AnchorLayout
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget
from kivy.utils import escape_markup

from foreground import DownloadNotification
try:
    from wakelock import WakeLock
except ImportError:  # pragma: no cover - module missing from this build

    class WakeLock:  # type: ignore[no-redef]
        """No-op stand-in so the app still runs without the wakelock module."""

        def acquire(self) -> None:
            pass

        def release(self) -> None:
            pass


# SDL finishes the activity on Android's back button before Python ever sees
# the key.  Trapping it makes SDL forward the event to Kivy (as Escape), so the
# app can move a running download to the background instead of killing it.
if os.environ.get("ANDROID_ARGUMENT"):
    os.environ.setdefault("SDL_ANDROID_TRAP_BACK_BUTTON", "1")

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

from StreamingCommunity.mobile import api, settings  # noqa: E402  (import order matters)

api.configure()


# ── theme ─────────────────────────────────────────────────────────────────
# Plain-Kivy dark theme.  Surfaces are translucent so the warm glow painted by
# the root backdrop shows through, and every control is drawn with canvas
# instructions: the APK still needs no image assets beyond Kivy's default theme.
_BG_TOP = (0.063, 0.086, 0.137)       # #101623
_BG_BOTTOM = (0.020, 0.024, 0.035)    # #050609
_BG = (*_BG_BOTTOM, 1)

_SURFACE = (0.075, 0.086, 0.114, 0.90)       # #13161D
_SURFACE_SOLID = (0.075, 0.086, 0.114, 1)
_SURFACE_HI = (0.106, 0.122, 0.161, 1)       # #1B1F29
_SURFACE_DOWN = (0.141, 0.161, 0.208, 1)     # #242935
_BORDER = (0.153, 0.173, 0.227, 1)           # #272C3A
_BORDER_SOFT = (0.114, 0.129, 0.173, 1)      # #1D212C
_TEXT = (0.961, 0.969, 0.984, 1)             # #F5F7FB
_MUTED = (0.561, 0.604, 0.686, 1)            # #8F9AAF
_GHOST_TEXT = (0.729, 0.765, 0.831, 1)       # #BAC3D4

_ACCENT = (1.0, 0.302, 0.361, 1)             # #FF4D5C
_ACCENT_2 = (1.0, 0.545, 0.361, 1)           # #FF8B5C
_ACCENT_DOWN = (0.843, 0.220, 0.275, 1)      # #D73846
_ACCENT_SOFT = (0.220, 0.086, 0.106, 1)      # #38161B

_SUCCESS = (0.310, 0.855, 0.663, 1)          # #4FDAA9
_ERROR = (0.980, 0.463, 0.463, 1)            # #FA7676
_WARNING = (0.965, 0.741, 0.318, 1)          # #F6BD51

_ACCENT_HEX = "#FF7A86"
_MUTED_HEX = "#8F9AAF"

_BUTTON_STYLES = {
    "primary": {
        "bg": _ACCENT,
        "down": _ACCENT_DOWN,
        "selected": _ACCENT_DOWN,
        "selected_text": _TEXT,
        "disabled_bg": (0.114, 0.129, 0.169, 1),
        "text": _TEXT,
        "disabled_text": (0.400, 0.435, 0.502, 1),
    },
    "secondary": {
        "bg": _SURFACE_HI,
        "down": _SURFACE_DOWN,
        "selected": _ACCENT_SOFT,
        "selected_text": _TEXT,
        "disabled_bg": (0.090, 0.102, 0.133, 1),
        "text": _TEXT,
        "disabled_text": (0.400, 0.435, 0.502, 1),
    },
    "ghost": {
        "bg": (0, 0, 0, 0),
        "down": (1, 1, 1, 0.07),
        "selected": _ACCENT_SOFT,
        "selected_text": _TEXT,
        "disabled_bg": (0, 0, 0, 0),
        "text": _GHOST_TEXT,
        "disabled_text": (0.322, 0.353, 0.416, 1),
    },
    "row": {
        "bg": _SURFACE,
        "down": _SURFACE_DOWN,
        "selected": _ACCENT_SOFT,
        "selected_text": _TEXT,
        "disabled_bg": _SURFACE,
        "text": _TEXT,
        "disabled_text": _MUTED,
    },
    "chip": {
        "bg": (0.098, 0.114, 0.149, 0.92),
        "down": _SURFACE_DOWN,
        "selected": _ACCENT_SOFT,
        "selected_text": _ACCENT,
        "disabled_bg": (0.086, 0.098, 0.125, 1),
        "text": _MUTED,
        "disabled_text": (0.373, 0.404, 0.467, 1),
    },
}

_STATUS_STYLES = {
    "info": ((0.086, 0.102, 0.137, 0.82), _GHOST_TEXT, _ACCENT),
    "success": ((0.055, 0.145, 0.118, 0.82), (0.561, 0.933, 0.788, 1), _SUCCESS),
    "error": ((0.180, 0.075, 0.090, 0.86), (0.992, 0.663, 0.663, 1), _ERROR),
    "warning": ((0.180, 0.125, 0.055, 0.86), (0.984, 0.808, 0.478, 1), _WARNING),
}

_PROGRESS_COLORS = {
    "accent": (_ACCENT, _ACCENT_2),
    "success": (_SUCCESS, (0.643, 0.969, 0.831, 1)),
    "error": (_ERROR, (1.0, 0.682, 0.682, 1)),
}

_DOWNLOAD_STATUS_LABELS = {
    "starting": "Avvio",
    "downloading": "Download",
    "Downloading ...": "Download",
    "exporting": "Esportazione",
    "cancelling...": "Annullamento",
    "cancelled": "Annullato",
    "completed": "Completato",
    "failed": "Fallito",
    "timed_out": "Tempo scaduto",
}

_POSTER_PALETTE = (
    ((0.290, 0.227, 0.694), (0.565, 0.412, 0.980)),
    ((0.114, 0.325, 0.612), (0.239, 0.565, 0.949)),
    ((0.075, 0.400, 0.400), (0.200, 0.702, 0.651)),
    ((0.451, 0.243, 0.094), (0.839, 0.494, 0.208)),
    ((0.478, 0.137, 0.263), (0.902, 0.337, 0.478)),
    ((0.243, 0.180, 0.494), (0.478, 0.353, 0.867)),
)


def _truncate(value: object, limit: int = 160) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _clean_text(value: object) -> str:
    """Collapse whitespace so API-provided titles stay on one line."""
    return " ".join(str(value or "").split())


def _entry_is_series(entry: dict) -> bool:
    """Return whether a search hit walks the season/detail flow.

    The mobile API sends ``series`` explicitly because a hit's ``type`` is not
    reliable across catalogs (anime uses TV/OVA/ONA, films use movie/film).
    """
    if "series" in entry:
        return bool(entry.get("series"))
    return (entry.get("type") or "film") == "tv"


def _entry_kind(entry: dict) -> str:
    """Human label for a result row, aware of manga and books."""
    category = entry.get("category")
    if category == "Manga":
        return "Manga"
    if category == "Books":
        return "Libro"
    if category == "Anime":
        return "Anime" if _entry_is_series(entry) else "Film"
    return "Serie" if _entry_is_series(entry) else "Film"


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


def _request_notification_permission() -> None:
    """Ask for POST_NOTIFICATIONS (Android 13+) so the download notification shows."""
    try:
        from jnius import autoclass

        if int(autoclass("android.os.Build$VERSION").SDK_INT) < 33:
            return
        from android.permissions import request_permissions

        request_permissions(["android.permission.POST_NOTIFICATIONS"])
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
        color = autoclass("android.graphics.Color").parseColor("#050609")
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


def _can_pick_directory() -> bool:
    if not os.environ.get("ANDROID_ARGUMENT"):
        return False
    try:
        from StreamingCommunity.mobile import saf

        return saf.is_android()
    except Exception:
        return False


def _poster_initials(name: str) -> str:
    words = [
        word for word in _clean_text(name).split()
        if any(char.isalnum() for char in word)
    ]
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()


def _poster_colors(name: str):
    seed = 0
    for char in name:
        seed = (seed * 31 + ord(char)) & 0xFFFFFFFF
    return _POSTER_PALETTE[seed % len(_POSTER_PALETTE)]


def _backdrop_texture() -> Texture:
    """Build a small vertical gradient with a warm glow near the header.

    The 64×128 texture is stretched to the window, which keeps startup cheap
    while giving the app a soft, modern backdrop.
    """
    width, height = 64, 128
    data = bytearray(width * height * 4)
    for row in range(height):
        t = row / (height - 1)
        base = [
            _BG_BOTTOM[channel]
            + (_BG_TOP[channel] - _BG_BOTTOM[channel]) * t
            for channel in range(3)
        ]
        for col in range(width):
            dx = ((col + 0.5) / width - 0.5) / 0.66
            dy = (t - 1.0) / 0.62
            glow = max(0.0, 1.0 - (dx * dx + dy * dy))
            glow = glow * glow * 0.55
            values = (
                min(1.0, base[0] + 0.26 * glow),
                min(1.0, base[1] + 0.055 * glow),
                min(1.0, base[2] + 0.105 * glow),
            )
            index = (row * width + col) * 4
            data[index] = int(values[0] * 255)
            data[index + 1] = int(values[1] * 255)
            data[index + 2] = int(values[2] * 255)
            data[index + 3] = 255

    texture = Texture.create(size=(width, height), colorfmt="rgba")
    texture.blit_buffer(bytes(data), colorfmt="rgba", bufferfmt="ubyte")
    texture.mag_filter = "linear"
    texture.min_filter = "linear"
    return texture


# ── icons ─────────────────────────────────────────────────────────────────
class Icon(Widget):
    """Small vector icon drawn with canvas instructions.

    Using vector shapes keeps the APK asset-free and lets the icons inherit the
    theme colours (including dimming when a parent button is disabled).
    """

    def __init__(self, kind: str, *, color=_TEXT,
                 size=(dp(18), dp(18)), line_width=dp(1.7), **kwargs):
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("size", size)
        super().__init__(**kwargs)
        self._kind = kind
        with self.canvas:
            self._c1 = Color(*color)
            self._l1 = Line(width=line_width, cap="round", joint="round")
            self._c2 = Color(*color)
            self._l2 = Line(width=line_width, cap="round", joint="round")
            self._c3 = Color(*color)
            self._l3 = Line(width=line_width, cap="round", joint="round")
            self._c4 = Color(*color)
            self._tri = Triangle(points=[0, 0, 0, 0, 0, 0])
            self._c5 = Color(*color)
            self._ellipse = Ellipse(pos=(0, 0), size=(0, 0))

        self.bind(pos=self._paint, size=self._paint)
        self._paint()

    def set_color(self, color) -> None:
        for instruction in (self._c1, self._c2, self._c3, self._c4, self._c5):
            instruction.rgba = color

    def _paint(self, *_args):
        x, y = self.pos
        width, height = self.size
        cx = x + width / 2.0
        cy = y + height / 2.0
        s = min(width, height)

        # Clear the previous shape; each Line can only hold one primitive.
        for line in (self._l1, self._l2, self._l3):
            line.points = []
        self._tri.points = [0, 0, 0, 0, 0, 0]
        self._ellipse.pos = (0, 0)
        self._ellipse.size = (0, 0)

        kind = self._kind
        if kind == "search":
            radius = s * 0.28
            self._l1.circle = (cx - s * 0.06, cy + s * 0.06, radius)
            self._l2.points = [
                cx + radius * 0.55, cy - radius * 0.55,
                cx + s * 0.36, cy - s * 0.36,
            ]
        elif kind == "chevron":
            self._l1.points = [
                cx - s * 0.16, cy + s * 0.17,
                cx + s * 0.14, cy,
                cx - s * 0.16, cy - s * 0.17,
            ]
        elif kind == "download":
            self._l1.points = [cx, cy + s * 0.32, cx, cy - s * 0.06]
            self._l2.points = [
                cx - s * 0.31, cy - s * 0.36,
                cx + s * 0.31, cy - s * 0.36,
            ]
            self._tri.points = [
                cx - s * 0.23, cy + s * 0.04,
                cx + s * 0.23, cy + s * 0.04,
                cx, cy - s * 0.24,
            ]
        elif kind == "folder":
            self._l1.rounded_rectangle = (
                x + s * 0.10, y + s * 0.20,
                s * 0.80, s * 0.52, s * 0.10,
            )
            self._l2.points = [
                x + s * 0.22, y + s * 0.72,
                x + s * 0.22, y + s * 0.80,
                x + s * 0.44, y + s * 0.80,
                x + s * 0.51, y + s * 0.72,
            ]
        elif kind == "close":
            self._l1.points = [
                cx - s * 0.21, cy - s * 0.21,
                cx + s * 0.21, cy + s * 0.21,
            ]
            self._l2.points = [
                cx + s * 0.21, cy - s * 0.21,
                cx - s * 0.21, cy + s * 0.21,
            ]
        elif kind == "reset":
            self._l1.circle = (
                cx, cy, s * 0.28, 40, 330, 32,
            )
            self._tri.points = [
                cx + s * 0.15, cy + s * 0.34,
                cx + s * 0.33, cy + s * 0.24,
                cx + s * 0.14, cy + s * 0.13,
            ]
        elif kind == "settings":
            # Two horizontal sliders with round knobs.
            top_y = cy + s * 0.16
            bottom_y = cy - s * 0.16
            self._l1.points = [
                cx - s * 0.34, top_y, cx + s * 0.34, top_y,
            ]
            self._l2.points = [
                cx - s * 0.34, bottom_y, cx + s * 0.34, bottom_y,
            ]
            knob_radius = s * 0.075
            self._l3.circle = (
                cx + s * 0.14, top_y, knob_radius, 0, 360, 24,
            )
            knob_x = cx - s * 0.16
            self._ellipse.pos = (
                knob_x - knob_radius, bottom_y - knob_radius,
            )
            self._ellipse.size = (knob_radius * 2, knob_radius * 2)
        elif kind == "tv":
            self._l1.rounded_rectangle = (
                x + s * 0.12, y + s * 0.24,
                s * 0.76, s * 0.50, s * 0.09,
            )
            # Two antenna lines above the screen.
            self._l2.points = [cx, y + s * 0.74, cx - s * 0.17, y + s * 0.88]
            self._l3.points = [cx, y + s * 0.74, cx + s * 0.17, y + s * 0.88]
        elif kind == "check":
            self._l1.points = [
                cx - s * 0.30, cy,
                cx - s * 0.08, cy - s * 0.22,
                cx + s * 0.32, cy + s * 0.22,
            ]
        elif kind == "play":
            self._tri.points = [
                cx - s * 0.20, cy + s * 0.28,
                cx - s * 0.20, cy - s * 0.28,
                cx + s * 0.30, cy,
            ]


class IconButton(Button):
    """Square/circular button whose background and icon are canvas-drawn."""

    def __init__(self, kind: str, *, icon_color=_TEXT, icon_size=dp(18),
                 variant="secondary", radius=None, **kwargs):
        size = kwargs.pop("size", (dp(44), dp(44)))
        button_radius = radius if radius is not None else min(size) / 2.0
        self._icon_color = icon_color
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("background_normal", "")
        kwargs.setdefault("background_down", "")
        kwargs.setdefault("background_disabled_normal", "")
        kwargs.setdefault("background_disabled_down", "")
        kwargs.setdefault("background_color", (0, 0, 0, 0))
        super().__init__(text="", size=size, **kwargs)
        self._variant = variant
        self._radius = button_radius

        style = _BUTTON_STYLES.get(variant, _BUTTON_STYLES["secondary"])
        with self.canvas.before:
            self._bg_color = Color(*style["bg"])
            self._bg_rect = RoundedRectangle(radius=[button_radius])

        self._icon = Icon(
            kind,
            color=icon_color,
            size=(icon_size, icon_size),
            line_width=dp(1.8),
        )
        self.add_widget(self._icon)

        self.bind(
            pos=self._paint,
            size=self._paint,
            state=self._paint,
            disabled=self._paint,
        )
        self._paint()

    def _paint(self, *_args):
        style = _BUTTON_STYLES.get(self._variant, _BUTTON_STYLES["secondary"])
        if self.disabled:
            background = style["disabled_bg"]
            icon_color = style["disabled_text"]
        elif self.state == "down":
            background = style["down"]
            icon_color = style["text"]
        else:
            background = style["bg"]
            icon_color = self._icon_color

        self._bg_color.rgba = background
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._bg_rect.radius = [self._radius]
        self._icon.set_color(icon_color)
        self._icon.pos = (
            self.x + (self.width - self._icon.width) / 2.0,
            self.y + (self.height - self._icon.height) / 2.0,
        )


# ── themed widgets ────────────────────────────────────────────────────────
class RoundedButton(Button):
    """Button with a canvas-drawn rounded background.

    Plain Kivy widgets are used on purpose: the Android build avoids KivyMD
    while still getting consistent colours and press feedback.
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
            foreground = style["selected_text"]
        elif self.selected:
            background = style["selected"]
            foreground = style["selected_text"]
        else:
            background = style["bg"]
            foreground = style["text"]

        self._bg_color.rgba = background
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._bg_rect.radius = [self._radius]
        self.color = foreground


class RowButton(RoundedButton):
    """List row with an optional accent marker when selected."""

    def __init__(self, text: str = "", *, marker: bool = True, radius=dp(13),
                 **kwargs):
        self._show_marker = marker
        kwargs.setdefault("markup", True)
        kwargs.setdefault("halign", "left")
        kwargs.setdefault("valign", "middle")
        kwargs.setdefault("shorten", True)
        kwargs.setdefault("shorten_from", "right")
        kwargs.setdefault("max_lines", 1)
        super().__init__(text=text, variant="row", radius=radius, **kwargs)
        _fit_text(self, dp(32))

        with self.canvas.before:
            self._marker_color = Color(0, 0, 0, 0)
            self._marker = RoundedRectangle(radius=[dp(2)])

        self.bind(pos=self._paint_row, size=self._paint_row,
                  selected=self._paint_row)
        self._paint_row()

    def _paint_row(self, *_args):
        if self._show_marker and self.selected:
            self._marker_color.rgba = _ACCENT
            self._marker.pos = (self.x + dp(2), self.y + dp(11))
            self._marker.size = (dp(3), max(0.0, self.height - dp(22)))
        else:
            self._marker_color.rgba = (0, 0, 0, 0)
            self._marker.size = (0, 0)


class SelectableRow(RowButton):
    """Rounded row that gains an accent outline when selected."""

    def __init__(self, **kwargs):
        kwargs.setdefault("marker", False)
        super().__init__(text="", radius=dp(14), **kwargs)

        with self.canvas.after:
            self._outline_color = Color(*_BORDER_SOFT)
            self._outline = Line(width=dp(1))

        self.bind(pos=self._paint_outline, size=self._paint_outline,
                  selected=self._paint_outline)
        self._paint_outline()

    def _paint_outline(self, *_args):
        selected = bool(self.selected)
        self._outline_color.rgba = (
            (*_ACCENT[:3], 0.88) if selected else _BORDER_SOFT
        )
        self._outline.width = dp(1.3) if selected else dp(1.0)
        self._outline.rounded_rectangle = (
            self.x + dp(0.5),
            self.y + dp(0.5),
            max(0.0, self.width - dp(1)),
            max(0.0, self.height - dp(1)),
            self._radius,
        )


class ChipButton(RoundedButton):
    """Compact pill-shaped toggle used for services and seasons."""

    def __init__(self, text: str = "", **kwargs):
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("height", dp(34))
        kwargs.setdefault("font_size", "11sp")
        super().__init__(text, variant="chip", radius=dp(10), **kwargs)
        self.bind(texture_size=self._resize)
        self._resize()

        with self.canvas.before:
            self._edge_color = Color(*_BORDER)
            self._edge = Line(width=dp(1))

        self.bind(pos=self._paint_edge, size=self._paint_edge,
                  selected=self._paint_edge)
        self._paint_edge()

    def _resize(self, *_args):
        self.width = max(dp(48), self.texture_size[0] + dp(28))

    def _paint_edge(self, *_args):
        selected = bool(self.selected)
        self._edge_color.rgba = (
            (*_ACCENT[:3], 0.65) if selected else _BORDER
        )
        self._edge.rounded_rectangle = (
            self.x + dp(0.5),
            self.y + dp(0.5),
            max(0.0, self.width - dp(1)),
            max(0.0, self.height - dp(1)),
            dp(10),
        )


class ThemedTextInput(TextInput):
    """TextInput without the default atlas background, with focus outline."""

    def __init__(self, *, flat: bool = False, **kwargs):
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
        self._flat = flat
        super().__init__(**kwargs)
        if flat:
            return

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
    """Rounded translucent surface with a one-pixel border."""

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

    def set_border(self, color) -> None:
        self._border_color.rgba = color


class SearchCard(Card):
    """Search surface whose border brightens while the field has focus."""

    def set_focused(self, focused: bool) -> None:
        self.set_border(_ACCENT if focused else _BORDER)


class StatusBanner(Label):
    """Slim tinted banner used for search/download feedback."""

    def __init__(self, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(36))
        kwargs.setdefault("font_size", "11sp")
        kwargs.setdefault("color", _GHOST_TEXT)
        kwargs.setdefault("halign", "left")
        kwargs.setdefault("valign", "middle")
        kwargs.setdefault("padding", [dp(26), dp(2), dp(14), dp(2)])
        kwargs.setdefault("max_lines", 1)
        kwargs.setdefault("shorten", True)
        kwargs.setdefault("shorten_from", "right")
        super().__init__(**kwargs)
        _fit_text(self)

        with self.canvas.before:
            self._bg_color = Color(*_STATUS_STYLES["info"][0])
            self._bg_rect = RoundedRectangle(radius=[dp(11)])
            self._dot_color = Color(*_STATUS_STYLES["info"][2])
            self._dot = Ellipse()

        self.bind(pos=self._paint, size=self._paint,
                  texture_size=self._sync_height)
        self._paint()

    def _sync_height(self, *_args):
        text_height = self.texture_size[1]
        self.height = max(dp(36), min(dp(54), text_height + dp(14)))

    def _paint(self, *_args):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        radius = dp(3.2)
        self._dot.pos = (
            self.x + dp(13) - radius,
            self.y + self.height / 2.0 - radius,
        )
        self._dot.size = (radius * 2, radius * 2)

    def set_message(self, text: str, kind: str = "info") -> None:
        background, foreground, dot = _STATUS_STYLES.get(
            kind, _STATUS_STYLES["info"]
        )
        self._bg_color.rgba = background
        self._dot_color.rgba = dot
        self.color = foreground
        self.text = text


class ThemedProgressBar(Widget):
    """Rounded two-tone progress track with a soft glowing head."""

    value = NumericProperty(0)
    max = NumericProperty(100)

    def __init__(self, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(7))
        super().__init__(**kwargs)
        self._state = "accent"

        with self.canvas:
            self._track_color = Color(*_SURFACE_HI)
            self._track = RoundedRectangle(radius=[dp(3.5)])
            self._fill_color = Color(*_ACCENT)
            self._fill = RoundedRectangle(radius=[dp(3.5)])
            self._glow_color = Color(*_ACCENT_2[:3], 0.20)
            self._glow = Ellipse()
            self._knob_color = Color(*_ACCENT_2)
            self._knob = Ellipse()

        self.bind(pos=self._paint, size=self._paint, value=self._paint,
                  max=self._paint)
        self._paint()

    def set_state(self, state: str) -> None:
        self._state = state if state in _PROGRESS_COLORS else "accent"
        self._paint()

    def _paint(self, *_args):
        self._track.pos = self.pos
        self._track.size = self.size

        fill, highlight = _PROGRESS_COLORS[self._state]
        self._fill_color.rgba = fill
        self._glow_color.rgba = (*highlight[:3], 0.20)
        self._knob_color.rgba = highlight

        maximum = self.max or 100
        try:
            ratio = float(self.value) / float(maximum)
        except (TypeError, ValueError, ZeroDivisionError):
            ratio = 0.0
        ratio = min(1.0, max(0.0, ratio))

        width = self.width * ratio
        self._fill.pos = self.pos
        self._fill.size = (width, self.height)

        if ratio <= 0.0:
            self._glow.size = (0, 0)
            self._knob.size = (0, 0)
            return

        head_x = min(self.x + self.width - dp(3), self.x + width)
        head_y = self.y + self.height / 2.0
        self._glow.pos = (head_x - dp(7), head_y - dp(7))
        self._glow.size = (dp(14), dp(14))
        self._knob.pos = (head_x - dp(3), head_y - dp(3))
        self._knob.size = (dp(6), dp(6))


class BrandMark(Widget):
    """Rounded app mark with a play glyph and a soft accent halo."""

    def __init__(self, **kwargs):
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("size", (dp(36), dp(36)))
        super().__init__(**kwargs)

        with self.canvas:
            self._halo_color = Color(*_ACCENT[:3], 0.16)
            self._halo = RoundedRectangle(radius=[dp(15)])
            self._bg_color = Color(*_ACCENT)
            self._bg = RoundedRectangle(radius=[dp(11)])
            self._edge_color = Color(1, 1, 1, 0.10)
            self._edge = Line(width=dp(1))
            self._glyph_color = Color(*_TEXT)
            self._glyph = Triangle(points=[0, 0, 0, 0, 0, 0])

        self.bind(pos=self._paint, size=self._paint)
        self._paint()

    def _paint(self, *_args):
        side = min(self.width, self.height)
        x = self.x + (self.width - side) / 2.0
        y = self.y + (self.height - side) / 2.0

        self._halo.pos = (x - dp(3), y - dp(3))
        self._halo.size = (side + dp(6), side + dp(6))
        self._bg.pos = (x, y)
        self._bg.size = (side, side)
        self._bg.radius = [side * 0.30]

        self._edge.rounded_rectangle = (
            x + dp(0.75), y + dp(0.75),
            max(0.0, side - dp(1.5)), max(0.0, side - dp(1.5)),
            side * 0.29,
        )
        self._glyph.points = [
            x + side * 0.37, y + side * 0.27,
            x + side * 0.37, y + side * 0.73,
            x + side * 0.73, y + side * 0.50,
        ]


class PillLabel(Label):
    """Tiny rounded badge used for counters."""

    def __init__(self, text: str = "", *, fg=_TEXT, bg=_ACCENT_DOWN, **kwargs):
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("size", (dp(28), dp(18)))
        kwargs.setdefault("font_size", "9sp")
        kwargs.setdefault("bold", True)
        kwargs.setdefault("color", fg)
        kwargs.setdefault("halign", "center")
        kwargs.setdefault("valign", "middle")
        super().__init__(text=text, **kwargs)

        with self.canvas.before:
            self._pill_color = Color(*bg)
            self._pill = RoundedRectangle(radius=[dp(7)])

        self.bind(pos=self._paint, size=self._paint)
        self._paint()

    def _paint(self, *_args):
        self._pill.pos = self.pos
        self._pill.size = self.size


class SectionHeader(BoxLayout):
    """Uppercase section label with an optional count badge and hairline."""

    def __init__(self, title: str, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(26))
        kwargs.setdefault("spacing", dp(8))
        super().__init__(orientation="horizontal", **kwargs)

        self._label = Label(
            text=title.upper(),
            bold=True,
            color=_MUTED,
            font_size="9.5sp",
            halign="left",
            valign="middle",
            size_hint_x=1,
        )
        self.add_widget(_fit_text(self._label))
        self._badge_holder = AnchorLayout(size_hint=(None, 1), width=0)
        self._badge = PillLabel()
        self._badge_holder.add_widget(self._badge)
        self.add_widget(self._badge_holder)

        with self.canvas.before:
            self._rule_color = Color(*_BORDER_SOFT)
            self._rule = Line(width=dp(1))
        self.bind(pos=self._paint, size=self._paint)
        self.set_count(None)

    def _paint(self, *_args):
        self._rule.points = [
            self.x, self.y + dp(0.5),
            self.x + self.width, self.y + dp(0.5),
        ]

    def set_title(self, title: str) -> None:
        self._label.text = str(title or "").upper()

    def set_count(self, count) -> None:
        if count is None:
            self._badge_holder.width = 0
            self._badge.opacity = 0
            self._badge.size = (0, 0)
            self._badge.text = ""
            return
        self._badge.text = str(count)
        self._badge.opacity = 1
        self._badge.size = (dp(28), dp(18))
        self._badge_holder.width = dp(30)


class IconTile(Widget):
    """Rounded icon holder used by empty states and dialogs."""

    def __init__(self, kind: str, *, size=dp(58), icon_size=dp(26),
                 bg=_SURFACE_HI, color=_MUTED, **kwargs):
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("size", (size, size))
        super().__init__(**kwargs)

        with self.canvas.before:
            self._bg_color = Color(*bg)
            self._bg = RoundedRectangle(radius=[size * 0.32])

        self._icon = Icon(kind, color=color, size=(icon_size, icon_size),
                          line_width=dp(1.6))
        self.add_widget(self._icon)
        self.bind(pos=self._paint, size=self._paint)
        self._paint()

    def _paint(self, *_args):
        self._bg.pos = self.pos
        self._bg.size = self.size
        self._bg.radius = [min(self.width, self.height) * 0.32]
        self._icon.pos = (
            self.x + (self.width - self._icon.width) / 2.0,
            self.y + (self.height - self._icon.height) / 2.0,
        )


class EmptyState(BoxLayout):
    """Centered icon + copy used for empty lists and the first launch."""

    def __init__(self, title: str, subtitle: str = "", icon: str = "search",
                 **kwargs):
        kwargs.setdefault("orientation", "vertical")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(160))
        kwargs.setdefault("spacing", dp(4))
        kwargs.setdefault("padding", [0, dp(24), 0, dp(8)])
        super().__init__(**kwargs)

        icon_box = AnchorLayout(size_hint_y=None, height=dp(58))
        icon_box.add_widget(IconTile(icon, size=dp(58), icon_size=dp(26)))
        self.add_widget(icon_box)

        title_label = Label(
            text=title,
            bold=True,
            color=_GHOST_TEXT,
            font_size="13sp",
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=dp(20),
        )
        self.add_widget(_fit_text(title_label))

        if subtitle:
            subtitle_label = Label(
                text=subtitle,
                color=_MUTED,
                font_size="10.5sp",
                halign="center",
                valign="middle",
                size_hint_y=None,
                height=dp(18),
            )
            self.add_widget(_fit_text(subtitle_label))


class PosterTile(Widget):
    """Tinted monogram poster placeholder (no remote images required)."""

    def __init__(self, name: str, **kwargs):
        kwargs.setdefault("size_hint", (None, None))
        super().__init__(**kwargs)
        base, highlight = _poster_colors(name)

        with self.canvas.before:
            self._base_color = Color(*base)
            self._base = RoundedRectangle(radius=[dp(12)])
            self._glow_color = Color(*highlight[:3], 0.38)
            self._glow = Ellipse()

        self._initial = Label(
            text=_poster_initials(name),
            bold=True,
            color=_TEXT,
            font_size="17sp",
            halign="center",
            valign="middle",
            size_hint=(None, None),
        )
        self.add_widget(self._initial)

        self.bind(pos=self._paint, size=self._paint)
        self._paint()

    def _paint(self, *_args):
        self._base.pos = self.pos
        self._base.size = self.size
        self._base.radius = [min(self.width, self.height) * 0.23]

        side = min(self.width, self.height)
        glow_size = side * 0.66
        self._glow.pos = (
            self.x + (self.width - glow_size) / 2.0,
            self.y + (self.height - glow_size) / 2.0,
        )
        self._glow.size = (glow_size, glow_size)

        self._initial.size = (self.width, self.height)
        self._initial.pos = self.pos
        self._initial.text_size = (self.width, self.height)

    def set_name(self, name: str) -> None:
        base, highlight = _poster_colors(name)
        self._base_color.rgba = base
        self._glow_color.rgba = (*highlight[:3], 0.38)
        self._initial.text = _poster_initials(name)


class MediaRow(SelectableRow):
    """Search result row with monogram poster, title, metadata and chevron."""

    def __init__(self, entry: dict, on_pick, **kwargs):
        self.entry = entry
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(76))
        super().__init__(**kwargs)

        name = _clean_text(entry.get("name")) or "Senza titolo"
        year = _clean_text(entry.get("year"))
        kind = _entry_kind(entry)
        meta_parts = [f"[color={_MUTED_HEX}]{escape_markup(year)}[/color]"] if year else []
        meta_parts.append(f"[color={_ACCENT_HEX}]{kind}[/color]")

        self._poster = PosterTile(name)
        self._title = Label(
            text=name,
            bold=True,
            color=_TEXT,
            font_size="14.5sp",
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            max_lines=1,
            size_hint=(None, None),
        )
        self._meta = Label(
            text="   ".join(meta_parts),
            markup=True,
            color=_MUTED,
            font_size="10.5sp",
            halign="left",
            valign="middle",
            max_lines=1,
            shorten=True,
            shorten_from="right",
            size_hint=(None, None),
        )
        self._chevron = Icon("chevron", color=_MUTED, size=(dp(15), dp(15)))

        for child in (self._poster, self._title, self._meta, self._chevron):
            self.add_widget(child)

        self.bind(pos=self._layout, size=self._layout)
        self._layout()
        self.bind(on_release=lambda *_: on_pick(entry))

    def _layout(self, *_args):
        center_y = self.y + self.height / 2.0
        row_right = self.x + self.width
        poster_side = min(dp(54), max(dp(40), self.height - dp(20)))
        self._poster.size = (poster_side, poster_side)
        self._poster.pos = (self.x + dp(11), center_y - poster_side / 2.0)

        text_x = self._poster.x + self._poster.width + dp(12)
        chevron_x = row_right - dp(18) - self._chevron.width / 2.0
        self._chevron.pos = (chevron_x, center_y - self._chevron.height / 2.0)
        text_width = max(0.0, chevron_x - dp(10) - text_x)

        self._title.pos = (text_x, center_y - dp(2))
        self._title.size = (text_width, dp(20))
        self._title.text_size = (text_width, None)

        self._meta.pos = (text_x, center_y - dp(19))
        self._meta.size = (text_width, dp(16))
        self._meta.text_size = (text_width, None)


class SeriesSummary(Card):
    """Compact header naming the series shown below the result list."""

    def __init__(self, **kwargs):
        kwargs.setdefault("orientation", "horizontal")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(68))
        kwargs.setdefault("padding", [dp(10), dp(9), dp(12), dp(9)])
        kwargs.setdefault("spacing", dp(11))
        super().__init__(bg=_SURFACE_HI, border=_BORDER, radius=dp(15),
                         **kwargs)

        self._poster = PosterTile("?")
        self._poster.size_hint = (None, None)
        self._poster.size = (dp(50), dp(50))
        self._poster.pos_hint = {"center_y": 0.5}
        self.add_widget(self._poster)

        titles = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            height=dp(40),
            spacing=dp(1),
            pos_hint={"center_y": 0.5},
        )
        self._title = Label(
            text="",
            bold=True,
            color=_TEXT,
            font_size="14sp",
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            max_lines=1,
            size_hint_y=None,
            height=dp(22),
        )
        titles.add_widget(_fit_text(self._title))

        self._meta = Label(
            text="",
            markup=True,
            color=_MUTED,
            font_size="10.5sp",
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            max_lines=1,
            size_hint_y=None,
            height=dp(16),
        )
        titles.add_widget(_fit_text(self._meta))
        self.add_widget(titles)

    def set_entry(
        self, entry: dict, season_count: int = 0,
        labels: dict | None = None,
    ) -> None:
        labels = labels or {}
        name = _clean_text(entry.get("name")) or "Senza titolo"
        year = _clean_text(entry.get("year"))
        parts = []
        if year:
            parts.append(f"[color={_MUTED_HEX}]{escape_markup(year)}[/color]")
        entity = labels.get("entity") or (
            "Serie" if _entry_is_series(entry) else "Film"
        )
        parts.append(f"[color={_ACCENT_HEX}]{escape_markup(entity)}[/color]")
        if season_count:
            singular = labels.get("season") or "Stagione"
            plural = labels.get("seasons") or "Stagioni"
            noun = singular if season_count == 1 else plural
            parts.append(
                f"[color={_MUTED_HEX}]{season_count} {noun.lower()}[/color]"
            )

        self._title.text = name
        self._meta.text = "   ".join(parts)
        self._poster.set_name(name)


class NumberBadge(Widget):
    """Small rounded index tile used by episode rows."""

    def __init__(self, text: str, **kwargs):
        kwargs.setdefault("size_hint", (None, None))
        super().__init__(**kwargs)
        with self.canvas.before:
            self._bg_color = Color(*_SURFACE_HI)
            self._bg = RoundedRectangle(radius=[dp(10)])
        self._label = Label(
            text=text,
            bold=True,
            color=_GHOST_TEXT,
            font_size="12sp",
            halign="center",
            valign="middle",
            size_hint=(None, None),
        )
        self.add_widget(self._label)
        self.bind(pos=self._paint, size=self._paint)
        self._paint()

    def set_selected(self, selected: bool) -> None:
        self._bg_color.rgba = _ACCENT if selected else _SURFACE_HI
        self._label.color = _TEXT if selected else _GHOST_TEXT

    def _paint(self, *_args):
        self._bg.pos = self.pos
        self._bg.size = self.size
        self._label.pos = self.pos
        self._label.size = self.size
        self._label.text_size = (self.width, self.height)


class EpisodeRow(SelectableRow):
    def __init__(
        self, season: int, episode: dict, on_pick, noun: str = "Episodio",
        **kwargs,
    ):
        self.season = season
        self.index = int(episode.get("index") or 0)
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(56))
        super().__init__(**kwargs)

        name = _clean_text(episode.get("name")) or f"{noun} {self.index}"
        self._badge = NumberBadge(f"{self.index:02d}")
        self._name = Label(
            text=name,
            color=_TEXT,
            font_size="13sp",
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            max_lines=1,
            size_hint=(None, None),
        )
        self.add_widget(self._badge)
        self.add_widget(self._name)

        self.bind(pos=self._layout, size=self._layout, selected=self._sync_badge)
        self._layout()
        self.bind(on_release=lambda *_: on_pick(season, episode))

    def _layout(self, *_args):
        center_y = self.y + self.height / 2.0
        side = min(dp(34), max(dp(28), self.height - dp(18)))
        self._badge.size = (side, side)
        self._badge.pos = (self.x + dp(11), center_y - side / 2.0)

        text_x = self._badge.x + self._badge.width + dp(12)
        text_width = max(0.0, self.x + self.width - dp(14) - text_x)
        self._name.pos = (text_x, center_y - dp(10))
        self._name.size = (text_width, dp(20))
        self._name.text_size = (text_width, None)

    def _sync_badge(self, *_args):
        self._badge.set_selected(bool(self.selected))


class DestinationPopup(Popup):
    """Themed dialog for the export folder."""

    def __init__(self, root_widget, **kwargs):
        kwargs.setdefault("title", "")
        super().__init__(
            size_hint=(None, None),
            width=min(dp(420), Window.width * 0.90),
            height=dp(272),
            auto_dismiss=True,
            separator_height=0,
            background_color=(0, 0, 0, 0),
            **kwargs,
        )
        self._root = root_widget

        card = Card(
            orientation="vertical",
            bg=_SURFACE_SOLID,
            radius=dp(20),
            padding=[dp(18), dp(16), dp(18), dp(16)],
            spacing=dp(10),
        )

        header = BoxLayout(size_hint_y=None, height=dp(32), spacing=dp(8))
        header.add_widget(Icon("folder", color=_ACCENT, size=(dp(20), dp(20))))
        title = Label(
            text="Cartella di salvataggio",
            bold=True,
            color=_TEXT,
            font_size="15sp",
            halign="left",
            valign="middle",
        )
        header.add_widget(_fit_text(title))
        close_button = IconButton(
            "close", variant="ghost", size=(dp(32), dp(32)),
            icon_size=dp(14), radius=dp(10),
        )
        close_button.bind(on_release=lambda *_: self.dismiss())
        header.add_widget(close_button)
        card.add_widget(header)

        self.path_label = Label(
            text=_destination_hint(),
            color=_GHOST_TEXT,
            font_size="12sp",
            halign="left",
            valign="top",
            size_hint_y=1,
        )
        card.add_widget(_fit_text(self.path_label))

        note = Label(
            text="I video completati vengono esportati in questa cartella.",
            color=_MUTED,
            font_size="10.5sp",
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(30),
        )
        card.add_widget(_fit_text(note))

        choose = RoundedButton(
            text="Scegli cartella",
            variant="primary",
            font_size="13sp",
            bold=True,
            size_hint_y=None,
            height=dp(44),
        )
        choose.bind(on_release=self._choose)
        card.add_widget(choose)

        actions = BoxLayout(size_hint_y=None, height=dp(38), spacing=dp(8))
        reset = RoundedButton(
            text="Predefinita",
            variant="ghost",
            font_size="12sp",
            disabled=not _can_pick_directory(),
        )
        reset.bind(on_release=self._reset)
        actions.add_widget(reset)
        close = RoundedButton(
            text="Chiudi",
            variant="secondary",
            font_size="12sp",
        )
        close.bind(on_release=lambda *_: self.dismiss())
        actions.add_widget(close)
        card.add_widget(actions)

        if not _can_pick_directory():
            choose.disabled = True
            hint = Label(
                text="Selettore disponibile solo su Android.",
                color=_MUTED,
                font_size="10sp",
                halign="left",
                valign="middle",
                size_hint_y=None,
                height=dp(18),
            )
            card.add_widget(_fit_text(hint))

        self.content = card

    def _choose(self, *_args):
        self.dismiss()
        self._root.choose_destination()

    def _reset(self, *_args):
        self._root.reset_destination()
        self.path_label.text = _destination_hint()


class SettingTextField(BoxLayout):
    """Labelled text input for one configuration value."""

    def __init__(self, label: str, value: object, *,
                 secret: bool = False, hint_text: str = "", **kwargs):
        kwargs.setdefault("orientation", "vertical")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(66))
        kwargs.setdefault("spacing", dp(4))
        super().__init__(**kwargs)

        caption = Label(
            text=label,
            color=_MUTED,
            font_size="10.5sp",
            bold=True,
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(16),
        )
        self.add_widget(_fit_text(caption))
        self.input = ThemedTextInput(
            text=str(value if value is not None else ""),
            multiline=False,
            write_tab=False,
            password=secret,
            hint_text=hint_text,
            font_size="13sp",
            size_hint_y=None,
            height=dp(44),
            padding=[dp(12), dp(10)],
        )
        if secret:
            row = BoxLayout(
                orientation="horizontal",
                size_hint_y=None,
                height=dp(44),
                spacing=dp(6),
            )
            self.input.size_hint_x = 1
            row.add_widget(self.input)
            self._reveal = RoundedButton(
                text="Mostra",
                variant="ghost",
                font_size="10sp",
                size_hint=(None, None),
                size=(dp(68), dp(44)),
                radius=dp(10),
            )
            self._reveal.bind(on_release=self._toggle_secret)
            row.add_widget(self._reveal)
            self.add_widget(row)
        else:
            self.add_widget(self.input)

    def _toggle_secret(self, *_args) -> None:
        self.input.password = not self.input.password
        self._reveal.text = "Mostra" if self.input.password else "Nascondi"

    @property
    def value(self) -> str:
        return self.input.text


class SettingBoolField(BoxLayout):
    """Label + Sì/No toggle for a boolean configuration value."""

    def __init__(self, label: str, value: bool = False, **kwargs):
        kwargs.setdefault("orientation", "horizontal")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(48))
        kwargs.setdefault("spacing", dp(10))
        super().__init__(**kwargs)
        self.value = bool(value)

        self._label = Label(
            text=label,
            color=_GHOST_TEXT,
            font_size="12.5sp",
            halign="left",
            valign="middle",
        )
        self.add_widget(_fit_text(self._label))
        self._toggle = ChipButton(text="Sì" if self.value else "No")
        self._toggle.selected = self.value
        self._toggle.bind(on_release=self._on_toggle)
        self.add_widget(self._toggle)

    def _on_toggle(self, *_args):
        self.value = not self.value
        self._toggle.text = "Sì" if self.value else "No"
        self._toggle.selected = self.value


class SettingsPopup(Popup):
    """Edit the common Conf options or any Conf/*.json file as raw JSON."""

    def __init__(self, root_widget, **kwargs):
        kwargs.setdefault("title", "")
        super().__init__(
            size_hint=(None, None),
            width=min(dp(480), Window.width * 0.94),
            height=min(dp(680), max(dp(420), Window.height * 0.92)),
            auto_dismiss=True,
            separator_height=0,
            background_color=(0, 0, 0, 0),
            **kwargs,
        )
        self._root = root_widget
        self._tabs = (
            *settings.SETTINGS_TABS,
            {"id": "json", "label": "JSON", "fields": ()},
        )
        self._tab_ids = {tab["id"] for tab in self._tabs}
        self._active_tab = self._tabs[0]["id"]
        self._field_widgets: list[tuple[dict, object]] = []
        self._raw_input: ThemedTextInput | None = None
        self._raw_file = settings.CONF_FILE_NAMES[0]
        self._raw_chips: list[ChipButton] = []
        # Keep unsaved edits while switching tabs/files; "Ricarica" discards
        # the draft and rereads the JSON from disk.
        self._drafts: dict[str, dict[tuple[str, str], Any]] = {}
        self._raw_drafts: dict[str, str] = {}
        self._diag_result: dict | None = None
        self._diag_running = False
        self._diag_token = 0
        self._diag_button: RoundedButton | None = None
        self._diag_label: Label | None = None
        self._zl_summary_label: Label | None = None

        card = Card(
            orientation="vertical",
            bg=_SURFACE_SOLID,
            radius=dp(20),
            padding=[dp(16), dp(14), dp(16), dp(14)],
            spacing=dp(8),
        )

        header = BoxLayout(size_hint_y=None, height=dp(32), spacing=dp(8))
        header.add_widget(
            Icon("settings", color=_ACCENT, size=(dp(20), dp(20)))
        )
        title = Label(
            text="Impostazioni",
            bold=True,
            color=_TEXT,
            font_size="15sp",
            halign="left",
            valign="middle",
        )
        header.add_widget(_fit_text(title))
        close_button = IconButton(
            "close", variant="ghost", size=(dp(32), dp(32)),
            icon_size=dp(14), radius=dp(10),
        )
        close_button.bind(on_release=lambda *_: self.dismiss())
        header.add_widget(close_button)
        card.add_widget(header)

        tabs_scroll = ScrollView(
            size_hint_y=None,
            height=dp(34),
            do_scroll_y=False,
            do_scroll_x=True,
            bar_width=0,
        )
        self.tab_row = BoxLayout(
            orientation="horizontal",
            size_hint=(None, None),
            height=dp(34),
            spacing=dp(7),
        )
        self.tab_row.bind(minimum_width=self.tab_row.setter("width"))
        for tab in self._tabs:
            chip = ChipButton(text=tab["label"])
            chip.tab_id = tab["id"]
            chip.bind(
                on_release=lambda btn: self._select_tab(btn.tab_id)
            )
            self.tab_row.add_widget(chip)
        tabs_scroll.add_widget(self.tab_row)
        card.add_widget(tabs_scroll)

        self.body = BoxLayout(
            orientation="vertical",
            size_hint_y=1,
            spacing=dp(6),
        )
        card.add_widget(self.body)

        self.message = Label(
            text="",
            color=_MUTED,
            font_size="10.5sp",
            halign="left",
            valign="middle",
            max_lines=2,
            shorten=True,
            shorten_from="right",
            size_hint_y=None,
            height=dp(34),
        )
        card.add_widget(_fit_text(self.message))

        actions = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(8))
        close = RoundedButton(
            text="Chiudi",
            variant="secondary",
            font_size="12sp",
        )
        close.bind(on_release=lambda *_: self.dismiss())
        actions.add_widget(close)
        self.reload_button = RoundedButton(
            text="Ricarica",
            variant="secondary",
            font_size="12sp",
        )
        self.reload_button.bind(on_release=self._reload_current)
        actions.add_widget(self.reload_button)
        self.save_button = RoundedButton(
            text="Salva",
            variant="primary",
            font_size="12sp",
            bold=True,
        )
        self.save_button.bind(on_release=lambda *_: self._save())
        actions.add_widget(self.save_button)
        card.add_widget(actions)

        self.content = card
        self._select_tab(self._active_tab, capture=False)

    # ── drafts / navigation ──────────────────────────────────────────────
    def _capture_draft(self) -> None:
        if self._active_tab == "json":
            if self._raw_input is not None:
                self._raw_drafts[self._raw_file] = self._raw_input.text
        elif self._field_widgets:
            self._drafts[self._active_tab] = {
                (field["file"], field["path"]): widget.value
                for field, widget in self._field_widgets
            }

    def _blur_inputs(self) -> None:
        if self._raw_input is not None:
            self._raw_input.focus = False
        for _field, widget in self._field_widgets:
            text_input = getattr(widget, "input", None)
            if text_input is not None:
                text_input.focus = False

    def _select_tab(self, tab_id: str, *, capture: bool = True) -> None:
        if tab_id not in self._tab_ids:
            return
        if capture:
            self._capture_draft()
            self._blur_inputs()
        self._active_tab = tab_id
        for chip in self.tab_row.children:
            chip.selected = getattr(chip, "tab_id", None) == tab_id

        self._field_widgets = []
        self._raw_input = None
        self._raw_chips = []
        self._diag_button = None
        self._diag_label = None
        self._zl_summary_label = None
        self._clear_message()
        self.body.clear_widgets()

        if tab_id == "json":
            self._build_json_editor()
        else:
            self._build_fields(tab_id)

    def _build_fields(self, tab_id: str) -> None:
        try:
            values = settings.read_tab_values(tab_id)
        except Exception as exc:
            self._show_message(f"{exc} (usa la sezione JSON per correggere il file).", "error")
            return

        tab = settings.tab_by_id(tab_id)
        draft = self._drafts.get(tab_id)
        scroll = ScrollView(
            size_hint_y=1,
            bar_width=dp(2),
            bar_color=(1, 1, 1, 0.14),
            bar_inactive_color=(0, 0, 0, 0),
        )
        fields_box = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(10),
            padding=[0, dp(2), dp(8), dp(6)],
        )
        fields_box.bind(minimum_height=fields_box.setter("height"))
        if tab_id == "zlibrary":
            fields_box.add_widget(self._build_zlibrary_card())
        for field in tab["fields"]:
            key = (field["file"], field["path"])
            if draft is not None and key in draft:
                value = draft[key]
            else:
                value = values.get(key, field.get("default"))
            if field.get("kind") == "bool":
                widget = SettingBoolField(
                    field["label"], settings.bool_value(value)
                )
            else:
                widget = SettingTextField(
                    field["label"],
                    value,
                    secret=bool(field.get("secret")),
                    hint_text=str(field.get("hint_text") or ""),
                )
            self._field_widgets.append((field, widget))
            fields_box.add_widget(widget)
        scroll.add_widget(fields_box)
        self.body.add_widget(scroll)

    # ── Z-Library diagnostics ────────────────────────────────────────────
    _ZL_STATUS_LABELS = {
        "healthy": "OK",
        "challenged": "challenge",
        "diamwall_blocked": "bloccato",
        "redirect_loop": "loop",
        "http_error": "errore HTTP",
        "network_error": "rete",
        "invalid_domain": "non valido",
    }

    def _update_zl_summary(self) -> None:
        label = self._zl_summary_label
        if label is None:
            return
        try:
            info = settings.zlibrary_summary()
        except Exception as exc:
            label.text = f"Stato Z-Library non disponibile: {exc}"
            return
        domain = info.get("configured_domain") or "automatico"
        proxy = info.get("proxy") or "nessuno"
        account = "configurato" if info.get("has_credentials") else "anonimo"
        tls_info = info.get("tls") if isinstance(info.get("tls"), dict) else {}
        tls_count = int(tls_info.get("certificates") or 0)
        if tls_info.get("readable") and tls_count > 0:
            tls_status = f"TLS: {tls_count} certificati CA"
        else:
            tls_status = "TLS: bundle CA non disponibile"
        label.text = (
            f"Mirror configurato: {domain}\n"
            f"Proxy: {proxy} · Account: {account}\n"
            f"{tls_status}"
        )

    def _build_zlibrary_card(self) -> Card:
        card = Card(
            orientation="vertical",
            bg=_SURFACE_HI,
            border=_BORDER_SOFT,
            radius=dp(12),
            padding=[dp(10), dp(8), dp(10), dp(8)],
            spacing=dp(6),
            size_hint_y=None,
            height=dp(180),
        )
        summary = Label(
            text="",
            color=_GHOST_TEXT,
            font_size="10.5sp",
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(48),
        )
        card.add_widget(_fit_text(summary))
        self._zl_summary_label = summary
        self._update_zl_summary()

        self._diag_button = RoundedButton(
            text="Verifica connessione Z-Library",
            variant="secondary",
            font_size="11sp",
            bold=True,
            size_hint_y=None,
            height=dp(36),
        )
        self._diag_button.bind(on_release=lambda *_: self._test_zlibrary())
        self._diag_button.disabled = self._diag_running
        card.add_widget(self._diag_button)

        result = Label(
            text="",
            color=_MUTED,
            font_size="10sp",
            halign="left",
            valign="top",
            size_hint_y=1,
            max_lines=4,
            shorten=True,
            shorten_from="right",
        )
        card.add_widget(_fit_text(result))
        self._diag_label = result
        self._render_zl_result()
        return card

    def _render_zl_result(self) -> None:
        label = self._diag_label
        if label is None:
            return
        if self._diag_running:
            label.text = "Verifica in corso…"
            label.color = _MUTED
            return
        state = self._diag_result
        if not state:
            label.text = "Premi il pulsante per verificare i mirror Z-Library."
            label.color = _MUTED
            return
        error = str(state.get("error") or "")
        result = state.get("result")
        if error or not isinstance(result, dict):
            label.text = _truncate(
                f"Verifica non riuscita: {error or 'risposta non valida'}", 220
            )
            label.color = _ERROR
            return

        working = str(result.get("working_domain") or "")
        configured = str(result.get("configured_domain") or "")
        mirrors = result.get("mirrors") or []
        counts: dict[str, int] = {}
        for item in mirrors:
            if not isinstance(item, dict):
                continue
            status = str(item.get("status") or "")
            counts[status] = counts.get(status, 0) + 1
        summary = ", ".join(
            f"{count} {self._ZL_STATUS_LABELS.get(status, status)}"
            for status, count in counts.items()
        )

        if working and configured and configured != working:
            configured_status = next(
                (
                    str(item.get("status") or "")
                    for item in mirrors
                    if isinstance(item, dict) and item.get("domain") == configured
                ),
                "",
            )
            reason = self._ZL_STATUS_LABELS.get(
                configured_status, configured_status or "non disponibile"
            )
            label.text = (
                f"Funzionante: {working}\n"
                f"Configurato {configured} ({reason}): verrà usato il fallback."
            )
            label.color = _WARNING
        elif working:
            label.text = f"Connessione riuscita: {working}\nMirror verificati: {summary}"
            label.color = _SUCCESS
        else:
            label.text = (
                f"Nessun mirror Z-Library raggiungibile ({summary or 'nessuna risposta'}).\n"
                "Controlla la connessione o imposta un proxy."
            )
            label.color = _ERROR

    def _test_zlibrary(self, *_args) -> None:
        if self._diag_running:
            return
        self._diag_running = True
        self._diag_token += 1
        token = self._diag_token
        self._diag_result = None
        if self._diag_button is not None:
            self._diag_button.disabled = True
        self._render_zl_result()

        def worker() -> None:
            try:
                result = settings.check_zlibrary()
                error = ""
            except Exception as exc:
                result = None
                error = str(exc)
            Clock.schedule_once(
                lambda *_: self._on_zl_result(token, result, error), 0
            )

        threading.Thread(
            target=worker, name="zlibrary-check", daemon=True
        ).start()

    def _on_zl_result(
        self, token: int, result: dict | None, error: str
    ) -> None:
        if token != self._diag_token:
            return
        self._diag_running = False
        self._diag_result = {"result": result, "error": error}
        if self._diag_button is not None:
            self._diag_button.disabled = False
        self._render_zl_result()

    def _build_json_editor(self) -> None:
        files_scroll = ScrollView(
            size_hint_y=None,
            height=dp(34),
            do_scroll_y=False,
            do_scroll_x=True,
            bar_width=0,
        )
        files_row = BoxLayout(
            orientation="horizontal",
            size_hint=(None, None),
            height=dp(34),
            spacing=dp(7),
        )
        files_row.bind(minimum_width=files_row.setter("width"))
        for name in settings.CONF_FILE_NAMES:
            chip = ChipButton(text=name)
            chip.file_name = name
            chip.bind(
                on_release=lambda btn: self._load_raw(btn.file_name)
            )
            self._raw_chips.append(chip)
            files_row.add_widget(chip)
        files_scroll.add_widget(files_row)
        self.body.add_widget(files_scroll)

        text = self._raw_drafts.get(self._raw_file)
        if text is None:
            try:
                text = settings.get_raw(self._raw_file)
            except Exception as exc:
                text = ""
                self._show_message(str(exc), "error")
        self._raw_input = ThemedTextInput(
            text=text,
            multiline=True,
            write_tab=False,
            font_size="12sp",
            size_hint_y=1,
            padding=[dp(10), dp(8)],
        )
        self.body.add_widget(self._raw_input)
        self._sync_raw_chips()

    def _load_raw(self, file_name: str) -> None:
        if self._raw_input is None:
            return
        self._raw_drafts[self._raw_file] = self._raw_input.text
        draft = self._raw_drafts.get(file_name)
        if draft is None:
            try:
                draft = settings.get_raw(file_name)
            except Exception as exc:
                self._show_message(str(exc), "error")
                return
        self._raw_file = file_name
        self._raw_input.text = draft
        self._clear_message()
        self._sync_raw_chips()

    def _sync_raw_chips(self) -> None:
        for chip in self._raw_chips:
            chip.selected = chip.file_name == self._raw_file

    def _reload_current(self, *_args) -> None:
        self._blur_inputs()
        self._clear_message()
        if self._active_tab == "json":
            self._raw_drafts.pop(self._raw_file, None)
            if self._raw_input is None:
                return
            try:
                self._raw_input.text = settings.get_raw(self._raw_file)
            except Exception as exc:
                self._show_message(str(exc), "error")
                return
            self._sync_raw_chips()
            self._show_message("File ricaricato dal disco.", "info")
            return
        self._drafts.pop(self._active_tab, None)
        self._select_tab(self._active_tab, capture=False)
        self._show_message("Valori ricaricati dal disco.", "info")

    def _save(self, *_args) -> None:
        self._clear_message()
        try:
            if self._active_tab == "json":
                if self._raw_input is None:
                    return
                settings.save_raw(self._raw_file, self._raw_input.text)
                self._raw_drafts.pop(self._raw_file, None)
            else:
                if not self._field_widgets:
                    self._show_message(
                        "Nessun dato da salvare: controlla il file.", "error"
                    )
                    return
                values = {
                    (field["file"], field["path"]): widget.value
                    for field, widget in self._field_widgets
                }
                settings.save_tab_values(self._active_tab, values)
                self._drafts.pop(self._active_tab, None)
        except Exception as exc:
            self._show_message(str(exc), "error")
            return
        self._blur_inputs()
        self._diag_result = None
        if self._active_tab == "zlibrary":
            self._update_zl_summary()
        self._render_zl_result()
        self._show_message("Impostazioni salvate.", "success")

    def _clear_message(self) -> None:
        if hasattr(self, "message"):
            self.message.text = ""
            self.message.color = _MUTED

    def _show_message(self, text: object, kind: str = "info") -> None:
        color = {
            "success": _SUCCESS,
            "error": _ERROR,
            "warning": _WARNING,
        }.get(kind, _MUTED)
        self.message.text = _truncate(text, 240)
        self.message.color = color


class MobileRoot(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(
            orientation="vertical",
            padding=[dp(12), dp(10), dp(12), dp(10)],
            spacing=dp(8),
            **kwargs,
        )

        self.service_ids: dict[str, str] = {}
        self.service_meta: dict[str, dict] = {}
        self.service = "streamingcommunity"
        self.entry: dict | None = None
        self.selection: tuple[int, int] | None = None
        self.seasons: dict[int, list[dict]] = {}
        self.download_id: str | None = None
        self._busy = False
        self._wakelock = WakeLock()
        self._notification = DownloadNotification()
        self._result_buttons: list[MediaRow] = []
        self._episode_buttons: list[EpisodeRow] = []
        self._service_buttons: list[ChipButton] = []
        self._season_chips: list[ChipButton] = []
        self._destination_popup: DestinationPopup | None = None
        self._settings_popup: SettingsPopup | None = None

        self._build_backdrop()
        self._build_header()
        self._build_search()
        self._build_status()
        self._build_main()
        self._build_download_bar()

        hint = _ffmpeg_hint()
        self._set_status(
            hint, "warning" if hint.startswith("Attenzione") else "info"
        )
        self._sync_download_button()
        self._set_progress("Pronto", percent="0%")

        Clock.schedule_interval(self._poll_download, 0.5)

    # ── layout ────────────────────────────────────────────────────────────
    def _build_backdrop(self):
        with self.canvas.before:
            self._backdrop_color = Color(1, 1, 1, 1)
            self._backdrop = Rectangle(texture=_backdrop_texture())
        self.bind(pos=self._paint_backdrop, size=self._paint_backdrop)
        self._paint_backdrop()

    def _paint_backdrop(self, *_args):
        self._backdrop.pos = self.pos
        self._backdrop.size = self.size

    def _build_header(self):
        header = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(10))

        brand = BrandMark(pos_hint={"center_y": 0.5})
        brand.size_hint_y = None
        brand.size = (dp(38), dp(38))
        header.add_widget(brand)

        titles = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            height=dp(40),
            pos_hint={"center_y": 0.5},
            spacing=dp(0),
        )
        title = Label(
            text=(
                "[b]Streaming[/b]"
                f"[color={_ACCENT_HEX}][b]Community[/b][/color]"
            ),
            markup=True,
            color=_TEXT,
            font_size="17sp",
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            max_lines=1,
            size_hint_y=None,
            height=dp(24),
        )
        titles.add_widget(_fit_text(title))
        subtitle = Label(
            text="DOWNLOADER & STREAMER",
            color=_MUTED,
            font_size="8.5sp",
            bold=True,
            halign="left",
            valign="middle",
            max_lines=1,
            size_hint_y=None,
            height=dp(14),
        )
        titles.add_widget(_fit_text(subtitle))
        header.add_widget(titles)

        self.destination_button = IconButton(
            "folder",
            variant="secondary",
            icon_color=_GHOST_TEXT,
            size=(dp(38), dp(38)),
            icon_size=dp(18),
            pos_hint={"center_y": 0.5},
        )
        self.destination_button.bind(on_release=lambda *_: self.open_destination())
        header.add_widget(self.destination_button)

        self.settings_button = IconButton(
            "settings",
            variant="secondary",
            icon_color=_GHOST_TEXT,
            size=(dp(38), dp(38)),
            icon_size=dp(18),
            pos_hint={"center_y": 0.5},
        )
        self.settings_button.bind(on_release=lambda *_: self.open_settings())
        header.add_widget(self.settings_button)

        self.add_widget(header)

    def _build_search(self):
        card = SearchCard(
            orientation="vertical",
            size_hint_y=None,
            height=dp(108),
            padding=[dp(12), dp(10), dp(12), dp(10)],
            spacing=dp(8),
        )
        self.search_card = card

        service_scroll = ScrollView(
            size_hint_y=None,
            height=dp(34),
            do_scroll_y=False,
            do_scroll_x=True,
            bar_width=0,
        )
        services = BoxLayout(
            orientation="horizontal",
            size_hint=(None, None),
            height=dp(34),
            spacing=dp(7),
        )
        services.bind(minimum_width=services.setter("width"))

        services_info = api.list_services()
        service_ids = {item["id"] for item in services_info}
        if services_info and self.service not in service_ids:
            self.service = services_info[0]["id"]

        for service in services_info:
            self.service_ids[service["label"]] = service["id"]
            self.service_meta[service["id"]] = service
            chip = ChipButton(text=service["label"])
            chip.service_id = service["id"]
            chip.bind(on_release=lambda btn: self._select_service(btn.service_id))
            chip.selected = service["id"] == self.service
            self._service_buttons.append(chip)
            services.add_widget(chip)

        if not self._service_buttons:
            self.service_ids["StreamingCommunity"] = "streamingcommunity"
            self.service_meta["streamingcommunity"] = {
                "id": "streamingcommunity",
                "label": "StreamingCommunity",
                "category": "Film_Serie",
                "flow": "episode",
                "supports_seasons": True,
                "entity": "Serie",
                "film": "Film",
                "season": "Stagione",
                "seasons": "Stagioni",
                "episode": "Episodio",
                "episodes": "Episodi",
                "prefix": "S",
            }
            chip = ChipButton(text="StreamingCommunity", selected=True)
            chip.service_id = "streamingcommunity"
            chip.bind(on_release=lambda btn: self._select_service(btn.service_id))
            self._service_buttons.append(chip)
            services.add_widget(chip)

        service_scroll.add_widget(services)
        card.add_widget(service_scroll)

        row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        self.query_input = ThemedTextInput(
            flat=True,
            hint_text="Cerca un titolo…",
            multiline=False,
            write_tab=False,
            font_size="14sp",
            padding=[dp(6), dp(12), dp(6), dp(12)],
        )
        self.query_input.bind(on_text_validate=lambda *_: self.search())
        self.query_input.bind(
            focus=lambda _input, focused: card.set_focused(bool(focused))
        )
        row.add_widget(self.query_input)

        self.search_button = IconButton(
            "search",
            variant="primary",
            icon_color=_TEXT,
            size=(dp(44), dp(44)),
            icon_size=dp(19),
        )
        self.search_button.bind(on_release=lambda *_: self.search())
        row.add_widget(self.search_button)
        card.add_widget(row)

        self.add_widget(card)

    def _build_status(self):
        self.status = StatusBanner()
        self.add_widget(self.status)

    def _build_main(self):
        self._scroll = ScrollView(
            size_hint=(1, 1),
            bar_width=dp(2),
            bar_color=(1, 1, 1, 0.14),
            bar_inactive_color=(0, 0, 0, 0),
            scroll_type=["bars", "content"],
        )
        self._content = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(8),
            padding=[0, dp(2), 0, dp(10)],
        )
        self._content.bind(minimum_height=self._content.setter("height"))

        self.results_heading = SectionHeader("Risultati")
        self._content.add_widget(self.results_heading)

        self.results_grid = GridLayout(
            cols=1, spacing=dp(7), size_hint_y=None
        )
        self.results_grid.bind(
            minimum_height=self.results_grid.setter("height")
        )
        self.results_grid.add_widget(
            EmptyState(
                "Cerca un titolo",
                "Film, serie, anime, manga e libri.",
                icon="search",
            )
        )
        self._content.add_widget(self.results_grid)

        # Series-only sections are added to the scroll content on demand.
        self.details_box = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(8),
        )
        self.details_box.bind(
            minimum_height=self.details_box.setter("height")
        )
        self.details_summary = SeriesSummary()
        self.details_box.add_widget(self.details_summary)
        self.seasons_heading = SectionHeader("Stagioni")
        self.details_box.add_widget(self.seasons_heading)

        season_scroll = ScrollView(
            size_hint_y=None,
            height=dp(34),
            do_scroll_y=False,
            do_scroll_x=True,
            bar_width=0,
        )
        self.season_row = BoxLayout(
            orientation="horizontal",
            size_hint=(None, None),
            height=dp(34),
            spacing=dp(7),
        )
        self.season_row.bind(minimum_width=self.season_row.setter("width"))
        season_scroll.add_widget(self.season_row)
        self.details_box.add_widget(season_scroll)

        self.episodes_box = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(8),
        )
        self.episodes_box.bind(
            minimum_height=self.episodes_box.setter("height")
        )
        self.episodes_heading = SectionHeader("Episodi")
        self.episodes_box.add_widget(self.episodes_heading)
        self.episodes_grid = GridLayout(
            cols=1, spacing=dp(7), size_hint_y=None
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
            height=dp(107),
            padding=[dp(12), dp(10), dp(12), dp(10)],
            spacing=dp(8),
        )

        info_row = BoxLayout(size_hint_y=None, height=dp(16), spacing=dp(8))
        self.progress_label = Label(
            text="Pronto",
            font_size="10.5sp",
            color=_MUTED,
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            max_lines=1,
        )
        info_row.add_widget(_fit_text(self.progress_label))

        self.progress_percent = Label(
            text="0%",
            font_size="12sp",
            bold=True,
            color=_ACCENT,
            halign="right",
            valign="middle",
            size_hint_x=None,
            width=dp(56),
        )
        info_row.add_widget(_fit_text(self.progress_percent))
        card.add_widget(info_row)

        self.progress = ThemedProgressBar(max=100, value=0)
        card.add_widget(self.progress)

        row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))
        self.download_button = RoundedButton(
            text="Scarica",
            variant="primary",
            font_size="15sp",
            bold=True,
            disabled=True,
        )
        self.download_button.bind(on_release=lambda *_: self.start_download())
        row.add_widget(self.download_button)

        self.cancel_button = IconButton(
            "close",
            variant="ghost",
            icon_color=_GHOST_TEXT,
            size=(dp(46), dp(46)),
            icon_size=dp(16),
            radius=dp(13),
            disabled=True,
        )
        self.cancel_button.bind(on_release=lambda *_: self.cancel_download())
        row.add_widget(self.cancel_button)
        card.add_widget(row)

        self.add_widget(card)

    # ── helpers ───────────────────────────────────────────────────────────
    def _service_id(self) -> str:
        return self.service

    def _labels(self) -> dict:
        """Per-service nouns (Stagioni/Volumi, Episodi/Capitoli, ...)."""
        info = self.service_meta.get(self.service) or {}
        # Books have empty season/episode nouns, so test ``entity`` instead.
        if info.get("entity"):
            return info
        return {
            "entity": "Serie",
            "film": "Film",
            "season": "Stagione",
            "seasons": "Stagioni",
            "episode": "Episodio",
            "episodes": "Episodi",
            "prefix": "S",
        }

    def _episode_marker(self, labels: dict) -> str:
        return "C" if labels.get("prefix") == "V" else "E"

    def _select_service(self, service_id: str) -> None:
        if self._busy:
            return
        changed = service_id != self.service
        self.service = service_id
        for chip in self._service_buttons:
            chip.selected = getattr(chip, "service_id", None) == service_id
        if changed:
            self.entry = None
            self.results_grid.clear_widgets()
            self._result_buttons = []
            self.results_heading.set_count(None)
            self.results_grid.add_widget(
                EmptyState(
                    "Cerca un titolo",
                    "Film, serie, anime, manga e libri.",
                    icon="search",
                )
            )
            self._clear_details()
            info = self.service_meta.get(service_id) or {}
            label = info.get("label", service_id)
            if info.get("requires_login"):
                self._set_status(
                    f"{label}: richiede un account configurato in "
                    "Conf/login.json.",
                    "warning",
                )
            else:
                self._set_status(f"Servizio: {label}")

    def _set_status(self, message: object, kind: str = "info"):
        self.status.set_message(_truncate(message, 220), kind)

    def _set_progress(self, message: object, kind: str = "info",
                      percent: str | None = None):
        self.progress_label.text = _truncate(message, 90)
        color = {
            "info": _MUTED,
            "success": _SUCCESS,
            "error": _ERROR,
            "warning": _WARNING,
        }.get(kind, _MUTED)
        self.progress_label.color = color
        if percent is not None:
            self.progress_percent.text = percent
            self.progress_percent.color = (
                _SUCCESS if kind == "success" else
                _ERROR if kind == "error" else _ACCENT
            )

    def _set_busy(self, busy: bool):
        self._busy = busy
        self.search_button.disabled = busy
        for chip in self._service_buttons:
            chip.disabled = busy
        for chip in self._season_chips:
            chip.disabled = busy
        for row in self._episode_buttons:
            row.disabled = busy
        for row in self._result_buttons:
            row.disabled = busy
        self.cancel_button.disabled = not (busy and self.download_id)
        self._sync_download_button()

    def _sync_download_button(self):
        labels = self._labels()
        if self.entry is None:
            text = "Scarica"
            enabled = False
        elif not _entry_is_series(self.entry):
            noun = labels.get("film") or "Film"
            text = f"Scarica {noun.lower()}"
            enabled = True
        elif self.selection is not None:
            season, episode = self.selection
            prefix = labels.get("prefix") or "S"
            marker = self._episode_marker(labels)
            text = f"Scarica {prefix}{season}{marker}{episode:02d}"
            enabled = True
        else:
            noun = labels.get("episode") or "Episodio"
            text = f"Scegli un {noun.lower()}"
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
        labels = self._labels()
        self.selection = None
        self.seasons.clear()
        self.season_row.clear_widgets()
        self._season_chips = []
        self.episodes_grid.clear_widgets()
        self.seasons_heading.set_title(labels.get("seasons") or "Stagioni")
        self.episodes_heading.set_title(labels.get("episodes") or "Episodi")
        self.episodes_heading.set_count(None)
        self._episode_buttons = []
        self._detach_series_sections()
        self._sync_download_button()

    def _scroll_to_details(self):
        """Put the season selector at the top of the viewport.

        ``ScrollView.scroll_to`` only guarantees minimal visibility, which for
        a short details box leaves the episodes below the fold.  Aligning the
        box explicitly shows the season chips and the first episodes.
        """
        if self.details_box.parent is None:
            return
        travel = self._content.height - self._scroll.height
        if travel <= 0:
            return
        details_top = self.details_box.y + self.details_box.height
        target = (details_top - self._scroll.height) / travel
        target = min(1.0, max(0.0, target))
        Animation(scroll_y=target, d=0.25, t="out_quad").start(self._scroll)

    def _reveal(self, widget: Widget, delay: float = 0.0) -> None:
        widget.opacity = 0
        Clock.schedule_once(
            lambda *_: Animation(opacity=1, d=0.18, t="out_quad").start(widget),
            delay,
        )

    def _animate_progress(self, value: float) -> None:
        Animation.cancel_all(self.progress, "value")
        Animation(value=value, d=0.35, t="out_quad").start(self.progress)

    # ── destination ───────────────────────────────────────────────────────
    def open_destination(self):
        if (
            self._destination_popup is not None
            and self._destination_popup.parent is not None
        ):
            self._destination_popup.dismiss()
        if (
            self._settings_popup is not None
            and self._settings_popup.parent is not None
        ):
            self._settings_popup.dismiss()
        self._destination_popup = DestinationPopup(self)
        self._destination_popup.open()

    def open_settings(self):
        if (
            self._destination_popup is not None
            and self._destination_popup.parent is not None
        ):
            self._destination_popup.dismiss()
        if (
            self._settings_popup is not None
            and self._settings_popup.parent is not None
        ):
            self._settings_popup.dismiss()
        self._settings_popup = SettingsPopup(self)
        self._settings_popup.open()

    def _refresh_destination(self):
        if self._destination_popup is not None:
            self._destination_popup.path_label.text = _destination_hint()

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
            self.results_heading.set_count(None)
            self.results_grid.add_widget(
                EmptyState(
                    "Nessun risultato",
                    "Prova con un altro titolo o cambia servizio.",
                    icon="search",
                )
            )
            self._set_status("Nessun risultato.")
            self._scroll.scroll_y = 1
            return

        self.results_heading.set_count(len(entries))
        for index, entry in enumerate(entries):
            button = MediaRow(entry, self._on_entry)
            self._result_buttons.append(button)
            self.results_grid.add_widget(button)
            self._reveal(button, min(index * 0.025, 0.22))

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

        labels = self._labels()
        if not _entry_is_series(entry):
            self._sync_download_button()
            noun = labels.get("film") or "Film"
            self._set_status(
                f"{noun} selezionato: {entry.get('name')}"
            )
            return

        noun = (labels.get("seasons") or "Stagioni").lower()
        self._set_status(f"Carico {noun} di {entry.get('name')}…")
        service = self._service_id()
        self._run_bg(
            lambda: api.get_details(service, entry),
            self._render_series,
            lambda exc: self._set_status(
                f"Dettagli non disponibili: {exc}", "error"
            ),
        )

    def _render_series(self, details: dict):
        labels = self._labels()
        seasons = details.get("seasons") or []
        if not seasons:
            noun = (labels.get("seasons") or "Stagioni").lower()
            self._set_status(f"Nessun {noun} trovato.", "error")
            return

        self.details_summary.set_entry(
            self.entry or {}, len(seasons), labels
        )
        self.seasons_heading.set_title(
            labels.get("seasons") or "Stagioni"
        )

        self.seasons.clear()
        self.season_row.clear_widgets()
        self._season_chips = []
        prefix = labels.get("prefix") or "S"
        for season in seasons:
            number = season.get("number")
            self.seasons[number] = season.get("episodes") or []
            chip = ChipButton(text=f"{prefix}{number}")
            chip.season_number = number
            chip.bind(
                on_release=lambda btn: self._select_season(
                    btn.season_number
                )
            )
            self._season_chips.append(chip)
            self.season_row.add_widget(chip)

        self._attach_series_sections()
        self._select_season(seasons[0].get("number"))
        singular = labels.get("season") or "Stagione"
        plural = labels.get("seasons") or "Stagioni"
        noun = singular if len(seasons) == 1 else plural
        unit = labels.get("episode") or "Episodio"
        self._set_status(
            f"{len(seasons)} {noun.lower()} · scegli un {unit.lower()}"
        )
        Clock.schedule_once(lambda *_: self._scroll_to_details(), 0.15)

    def _select_season(self, number, *, announce: bool = True):
        if self._busy:
            return
        for chip in self._season_chips:
            chip.selected = getattr(chip, "season_number", None) == number
        self._render_episodes(number)
        if announce:
            labels = self._labels()
            episodes = self.seasons.get(number, [])
            singular = labels.get("season") or "Stagione"
            plural = labels.get("seasons") or "Stagioni"
            noun = singular if len(self._season_chips) == 1 else plural
            unit = labels.get("episode") or "Episodio"
            units = labels.get("episodes") or "Episodi"
            count = len(episodes)
            unit = unit if count == 1 else units
            self._set_status(
                f"{noun} {number} · {count} {unit.lower()}"
            )
            Clock.schedule_once(lambda *_: self._scroll_to_details(), 0.1)

    def _render_episodes(self, season_number):
        labels = self._labels()
        self.episodes_grid.clear_widgets()
        self._episode_buttons = []
        self.selection = None
        self._sync_download_button()

        episodes = self.seasons.get(season_number, [])
        prefix = labels.get("prefix") or "S"
        heading = labels.get("episodes") or "Episodi"
        self.episodes_heading.set_title(f"{heading}  ·  {prefix}{season_number}")
        self.episodes_heading.set_count(len(episodes))
        noun = labels.get("episode") or "Episodio"
        for index, episode in enumerate(episodes):
            button = EpisodeRow(
                season_number, episode, self._on_episode, noun=noun
            )
            self._episode_buttons.append(button)
            self.episodes_grid.add_widget(button)
            self._reveal(button, min(index * 0.018, 0.18))

        if not episodes:
            self.episodes_grid.add_widget(
                EmptyState(
                    f"Nessun {noun.lower()}",
                    f"Non ci sono {noun.lower()} disponibili qui.",
                    icon="tv",
                )
            )
            self._set_status(
                f"Nessun {noun.lower()} per questa selezione."
            )

    def _on_episode(self, season: int, episode: dict):
        if self._busy:
            return
        labels = self._labels()
        index = int(episode.get("index") or 0)
        self.selection = (season, index)
        for button in self._episode_buttons:
            button.selected = (
                button.season == season and button.index == index
            )
        self._sync_download_button()
        name = _clean_text(episode.get("name"))
        suffix = f" · {name}" if name else ""
        prefix = labels.get("prefix") or "S"
        marker = self._episode_marker(labels)
        self._set_status(
            f"Selezionato {prefix}{season}{marker}{index:02d}{suffix}"
        )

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
        Animation.cancel_all(self.progress, "value")
        self.progress.value = 0
        self.progress.set_state("accent")
        self._set_progress("Avvio download…", percent="0%")
        self._set_status("Download in corso…")
        self._set_busy(True)
        self._wakelock.acquire()
        self._notification.start(
            _clean_text(entry.get("name")) or "Download",
            lambda: api.download_state(download_id),
        )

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
                # Bind the message now: ``exc`` is deleted when the except
                # block ends, before the Clock runs this callback.
                message = str(exc)
                Clock.schedule_once(
                    lambda *_, msg=message: self._download_finished(
                        {"success": False, "error": msg}
                    ),
                    0,
                )
                return
            finally:
                # Release from the worker thread: if the screen turned off,
                # ``_download_finished`` waits for the Clock to resume, and
                # holding the partial wake lock until then would waste battery.
                self._wakelock.release()
                self._notification.stop()

            Clock.schedule_once(
                lambda *_: self._download_finished(result), 0
            )

        threading.Thread(target=worker, daemon=True).start()

    def _download_finished(self, result: dict):
        self._wakelock.release()
        self._notification.stop()
        # Stop polling immediately: the tracker has the final state already
        # and would otherwise overwrite the message below every 0.5s.
        self.download_id = None
        self._set_busy(False)

        if result.get("success"):
            self._animate_progress(100)
            self.progress.set_state("success")
            path = result.get("path")
            if result.get("export_cancelled"):
                self._set_progress("Esportazione annullata", "warning")
                self._set_status(
                    "Esportazione annullata: il file resta nella memoria privata.",
                    "warning",
                )
            elif (
                os.environ.get("ANDROID_ARGUMENT")
                and not result.get("exported")
            ):
                self._set_progress("Completato (memoria privata)",
                                   percent="100%")
                self._set_status(
                    "File salvato nella memoria privata: esportazione in "
                    f"{_destination_hint()} non riuscita",
                    "error",
                )
            else:
                self._set_progress("Completato", "success", percent="100%")
                self._set_status(f"Salvato in {path}", "success")
        elif (result.get("error") or "") == "cancelled":
            self.progress.set_state("error")
            self._set_progress("Download annullato", "warning")
            self._set_status("Download annullato.")
        else:
            error = result.get("error") or "errore"
            self.progress.set_state("error")
            self._set_progress("Download fallito", "error")
            self._set_status(f"Download fallito: {error}", "error")

        self._sync_download_button()

    def download_active(self) -> bool:
        return bool(self._busy and self.download_id)

    def dismiss_popup(self) -> bool:
        """Close an open popup; True if one was closed."""
        for popup in (self._settings_popup, self._destination_popup):
            if popup is not None and popup.parent is not None:
                popup.dismiss()
                return True
        return False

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
        self._animate_progress(value)

        raw_status = str(state.get("status") or "")
        status = _DOWNLOAD_STATUS_LABELS.get(raw_status, raw_status)
        percentage = f"{value:.1f}%".replace(".", ",")
        parts = [
            status,
            str(state.get("speed") or ""),
            str(state.get("size") or ""),
        ]
        self._set_progress(
            " · ".join(part for part in parts if part),
            percent=percentage,
        )


class StreamingCommunityMobileApp(App):
    title = "StreamingCommunity"

    def build(self):
        Window.clearcolor = _BG
        Window.softinput_mode = "below_target"
        _style_android_system_bars()
        _request_storage_permission()
        _request_notification_permission()
        self.root_widget = MobileRoot()
        Window.bind(on_keyboard=self._on_keyboard)
        return self.root_widget

    def _on_keyboard(self, _window, key, *_args):
        # 27 is Android back (button or gesture) and Esc on desktop.  On
        # Android Kivy's default handler sends the app to the background; the
        # trap in the module header keeps SDL from finishing the activity
        # before Python gets the event.
        if key != 27:
            return False
        root = getattr(self, "root_widget", None)
        if root is None:
            return False
        if root.dismiss_popup():
            return True
        if root.download_active():
            # Behave like Home: the app goes to the background and the
            # download keeps running under the foreground service.  Never
            # fall through to finish() here: that would kill the process and
            # the download thread with it.
            self._move_task_to_back()
            return True
        if os.environ.get("ANDROID_ARGUMENT"):
            # No download in progress and nothing to dismiss: leave the app
            # (the default desktop behaviour, closing the window, is kept).
            return self._finish_app()
        return False

    @staticmethod
    def _move_task_to_back() -> bool:
        if not os.environ.get("ANDROID_ARGUMENT"):
            return False
        try:
            from jnius import autoclass  # type: ignore[import-not-found]

            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            return bool(activity.moveTaskToBack(True))
        except Exception:
            return False

    @staticmethod
    def _finish_app() -> bool:
        try:
            from jnius import autoclass  # type: ignore[import-not-found]

            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            try:
                activity.finishAndRemoveTask()
            except Exception:
                activity.finish()
            return True
        except Exception:
            return False

    def on_pause(self):
        # Keep the Python process alive when the screen turns off or the app
        # goes to the background.  Without this, Kivy's Android window calls
        # ``finishAndRemoveTask()`` and the download thread is killed.  The
        # partial wake lock (held only while downloading) keeps the CPU awake.
        return True

    def on_resume(self):
        root = getattr(self, "root_widget", None)
        if root is not None:
            root._poll_download(0)

    def on_stop(self):
        root = getattr(self, "root_widget", None)
        if root is not None:
            root._wakelock.release()
            root._notification.stop()


def main():
    StreamingCommunityMobileApp().run()


if __name__ == "__main__":
    main()
