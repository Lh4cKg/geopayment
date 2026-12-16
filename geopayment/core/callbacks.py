"""Duplicate-callback protection and constant-time helpers."""

from __future__ import annotations

import hmac
import threading
import time
import typing as t

from geopayment.core.exceptions import DuplicateCallbackError

__all__ = [
    "CallbackStore",
    "InMemoryCallbackStore",
    "constant_time_equals",
    "ensure_new",
]


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def ensure_new(store: "CallbackStore | None", event_id: str) -> None:
    """Record ``event_id``; raise :class:`DuplicateCallbackError` if it was
    already processed. ``store=None`` disables the check."""
    if store is not None and not store.add_if_new(event_id):
        raise DuplicateCallbackError(f"callback {event_id} already processed")


class CallbackStore(t.Protocol):
    def add_if_new(self, key: str) -> bool:
        """Atomically record ``key``. Return ``False`` if already seen."""


class InMemoryCallbackStore:
    """Process-local store (tests / single worker). Multi-process
    deployments must supply a shared implementation (DB, Redis ``SET NX``)."""

    def __init__(self, ttl: float = 86400.0) -> None:
        self._ttl = ttl
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def add_if_new(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            self._seen = {k: v for k, v in self._seen.items() if now - v < self._ttl}
            if key in self._seen:
                return False
            self._seen[key] = now
            return True
