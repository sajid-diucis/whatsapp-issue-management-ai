"""Lightweight in-memory login rate limiter (single-process).

A per-key sliding window that rejects a burst of failed login attempts for a
short window. Suitable for the dev dashboard; a multi-instance deployment
should move this to Redis or a database-backed store.
"""

import time
import threading

_attempts: dict[str, list[float]] = {}
_lock = threading.Lock()

MAX_ATTEMPTS = 10
WINDOW_SECONDS = 900  # 15 minutes


def login_allowed(key: str) -> bool:
    """Return True when ``key`` (e.g. IP) may try to log in."""
    now = time.monotonic()
    with _lock:
        recent = [t for t in _attempts.get(key, []) if now - t < WINDOW_SECONDS]
        _attempts[key] = recent
        return len(recent) < MAX_ATTEMPTS


def record_failed_login(key: str) -> None:
    """Record a failed login attempt for ``key``."""
    now = time.monotonic()
    with _lock:
        recent = [t for t in _attempts.get(key, []) if now - t < WINDOW_SECONDS]
        recent.append(now)
        _attempts[key] = recent


def reset_failed_logins(key: str) -> None:
    """Clear recorded failures for ``key`` (e.g. after a successful login)."""
    with _lock:
        _attempts.pop(key, None)