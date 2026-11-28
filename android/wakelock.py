"""Optional Android wake lock so long downloads are not suspended.

No-op on desktop or when pyjnius is unavailable.
"""

from __future__ import annotations


class WakeLock:
    def __init__(self, tag: str = "streamingcommunity:download"):
        self.tag = tag
        self._lock = None

    def acquire(self) -> bool:
        if self._lock is not None:
            return True
        try:
            from jnius import autoclass  # type: ignore[import-not-found]

            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            context = activity.getApplicationContext()
            context_class = autoclass("android.content.Context")
            power_manager = autoclass("android.os.PowerManager")
            power = context.getSystemService(context_class.POWER_SERVICE)
            # PowerManager.PARTIAL_WAKE_LOCK
            self._lock = power.newWakeLock(
                power_manager.PARTIAL_WAKE_LOCK, self.tag
            )
            self._lock.setReferenceCounted(False)
            self._lock.acquire()
            return True
        except Exception:
            self._lock = None
            return False

    def release(self) -> None:
        lock, self._lock = self._lock, None
        if lock is None:
            return
        try:
            if lock.isHeld():
                lock.release()
        except Exception:
            pass
