"""Accumulate repeated telemetry per key; report each key once per window.

The backend half of the rule the frontend applies in
``frontend/src/lib/eventAggregator.ts``: nothing is dropped, ``calls``
says how many occurrences an event stands for and ``window_s`` how long
they were collected.
"""

from collections.abc import Callable
import threading
import time
from typing import Generic, TypeVar

K = TypeVar('K')
V = TypeVar('V')


class Rollup(Generic[K, V]):
    """Thread-safe per-key accumulator, emptied by ``drain``."""

    def __init__(self, new_entry: Callable[[], V]) -> None:
        self._new_entry = new_entry
        self._entries: dict[K, V] = {}
        self._lock = threading.Lock()
        self._window_started_at = time.monotonic()

    def add(self, key: K, merge: Callable[[V], V]) -> None:
        """Replace the key's entry with ``merge(entry)``."""
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                entry = self._new_entry()
            self._entries[key] = merge(entry)

    def drain(self) -> tuple[dict[K, V], int]:
        """Take the entries since the last drain, and the seconds they
        span."""
        now = time.monotonic()
        with self._lock:
            entries, self._entries = self._entries, {}
            window_s = max(0, int(now - self._window_started_at))
            self._window_started_at = now
        return entries, window_s
