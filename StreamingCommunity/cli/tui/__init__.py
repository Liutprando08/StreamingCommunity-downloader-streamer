# Textual TUI for OSTE.
#
# The app is imported lazily so headless clients (the Android shell imports the
# provider registry from ``cli.tui.providers``) do not need Textual installed.

from __future__ import annotations

__all__ = ["OsteApp", "run"]


def __getattr__(name: str):
    if name in __all__:
        from .app import OsteApp, run

        return {"OsteApp": OsteApp, "run": run}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
