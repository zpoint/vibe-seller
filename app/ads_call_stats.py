"""How many ads calls agents made in the last 24 hours (in memory).

Process-local: a restart starts the window over. Read by the heartbeat.
"""

from __future__ import annotations

import time

_CALL_TIMES: list = []


def note_api_call() -> None:
    """Record one /call invocation (24h sliding window, in-memory)."""
    now = time.time()
    _CALL_TIMES.append(now)
    cutoff = now - 86400
    _CALL_TIMES[:] = [t for t in _CALL_TIMES if t >= cutoff]


def api_calls_last_24h() -> int:
    cutoff = time.time() - 86400
    _CALL_TIMES[:] = [t for t in _CALL_TIMES if t >= cutoff]
    return len(_CALL_TIMES)
