"""Solver for Z-Library's HTML download challenge.

The ``/dl/<token>`` endpoint answers an anonymous request with an HTTP 503
page whose inline script performs a small proof of work: find the first
integer ``i`` such that the SHA-1 digest of ``token + str(i)`` has two chosen
byte values at an index derived from the token.  The script then stores
``c_token`` and ``c_time`` cookies and reloads the page.  This module mirrors
that computation with the standard library; no JavaScript runtime is needed.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time

from .errors import Cancelled, ChallengeFailed
from .http_util import is_challenge_page

__all__ = ["parse_challenge", "solve_challenge", "solve_challenge_response"]

_CHALLENGE_TOKEN_RE = re.compile(
    r"['\"]([0-9A-Fa-f]{40})['\"]\s*,\s*['\"]c_token="
)
# (s[n1]===0xb0)&&(s[n1+0x1]===0xb)
_TARGET_BYTES_RE = re.compile(
    r"s\[n1\]\s*===\s*(0x[0-9a-fA-F]+)\s*\)\s*&&\s*"
    r"\(s\[n1(?:\+0x1|\+1)\]\s*===\s*(0x[0-9a-fA-F]+)"
)

_DEFAULT_TARGET_0 = 0xB0
_DEFAULT_TARGET_1 = 0x0B
_MAX_ITERATIONS = 5_000_000


def parse_challenge(html: str) -> tuple[str, int, int, int]:
    """Return ``(token, index, target0, target1)`` from a challenge page."""
    if not is_challenge_page(html):
        raise ChallengeFailed("zlibrary: response is not a download challenge page")
    match = _CHALLENGE_TOKEN_RE.search(html)
    if not match:
        # ``is_challenge_page`` uses the shared regex; keep this defensive in
        # case the script layout changes slightly.
        from .http_util import CHALLENGE_RE

        match = CHALLENGE_RE.search(html)
    if not match:
        raise ChallengeFailed("zlibrary: challenge token was not found")
    token = match.group(1)
    if not re.fullmatch(r"[0-9A-Fa-f]{40}", token):
        raise ChallengeFailed("zlibrary: challenge token is malformed")
    index = int(token[0], 16)
    targets = _TARGET_BYTES_RE.search(html)
    if targets:
        target0 = int(targets.group(1), 16)
        target1 = int(targets.group(2), 16)
    else:
        target0 = _DEFAULT_TARGET_0
        target1 = _DEFAULT_TARGET_1
    if index + 1 >= 20:
        raise ChallengeFailed("zlibrary: challenge token index is out of range")
    return token, index, target0, target1


def solve_challenge(
    html: str,
    *,
    cancel_event: threading.Event | None = None,
    max_iterations: int = _MAX_ITERATIONS,
) -> dict[str, str]:
    """Solve the inline proof of work and return the cookies to send."""
    token, index, target0, target1 = parse_challenge(html)
    started = time.monotonic()
    prefix = token.encode("ascii")
    value = 0
    while value < max_iterations:
        if cancel_event is not None and value % 50_000 == 0 and cancel_event.is_set():
            raise Cancelled("operation cancelled: the caller cancelled the operation")
        digest = hashlib.sha1(prefix + str(value).encode("ascii")).digest()
        if digest[index] == target0 and digest[index + 1] == target1:
            elapsed = time.monotonic() - started
            return {
                "c_token": token + str(value),
                "c_time": f"{elapsed:.6f}",
            }
        value += 1
    raise ChallengeFailed(
        "zlibrary: download challenge could not be solved within the attempt limit"
    )


def solve_challenge_response(
    body: bytes,
    *,
    cancel_event: threading.Event | None = None,
) -> dict[str, str] | None:
    """Solve *body* when it is a challenge page, otherwise return ``None``."""
    text = body.decode("utf-8", errors="replace")
    if not is_challenge_page(text):
        return None
    return solve_challenge(text, cancel_event=cancel_event)
