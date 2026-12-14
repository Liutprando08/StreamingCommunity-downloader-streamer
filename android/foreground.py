"""Foreground-service notification so Android keeps downloading in background.

Starts ``org.sc.download.DownloadService`` (see java/), which shows an ongoing
notification and makes Android treat the app as a foreground-service process.
No-op on desktop or when pyjnius / the Java class is unavailable.
"""

from __future__ import annotations

import os
import threading
from typing import Any, Callable

_SERVICE_CLASS = "org.sc.download.DownloadService"
_UPDATE_INTERVAL = 2.0


def _service_and_context() -> tuple[Any, Any]:
    from jnius import autoclass  # type: ignore[import-not-found]

    activity = autoclass("org.kivy.android.PythonActivity").mActivity
    return autoclass(_SERVICE_CLASS), activity.getApplicationContext()


def _notification_text(state: dict[str, Any]) -> tuple[str, int]:
    try:
        pct = float(state.get("progress") or 0)
    except (TypeError, ValueError):
        pct = 0.0
    pct = max(0.0, min(100.0, pct))
    parts = [f"{pct:.0f}%".replace(".", ",")]
    for key in ("speed", "size"):
        value = str(state.get(key) or "").strip()
        if value:
            parts.append(value)
    return " · ".join(parts), int(pct)


class DownloadNotification:
    def __init__(self) -> None:
        self._active = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(
        self,
        title: str,
        state_getter: Callable[[], dict[str, Any] | None] | None = None,
    ) -> bool:
        if self._active or not os.environ.get("ANDROID_ARGUMENT"):
            return self._active
        try:
            service, context = _service_and_context()
            service.start(context, title, "Avvio…")
        except Exception:
            self._active = False
            return False

        self._active = True
        stop_event = threading.Event()
        self._stop_event = stop_event
        if state_getter is not None:
            # The Kivy Clock is paused in the background, so progress is
            # pushed to the notification from a plain thread.
            self._thread = threading.Thread(
                target=self._run,
                args=(state_getter, stop_event),
                name="download-notification",
                daemon=True,
            )
            self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        if not self._active:
            return
        self._active = False
        try:
            service, context = _service_and_context()
            service.stop(context)
        except Exception:
            pass

    def _run(
        self,
        state_getter: Callable[[], dict[str, Any] | None],
        stop_event: threading.Event,
    ) -> None:
        while not stop_event.wait(_UPDATE_INTERVAL):
            try:
                state = state_getter()
                if not state:
                    continue
                text, progress = _notification_text(state)
                service, context = _service_and_context()
                service.update(context, text, progress)
            except Exception:
                pass
