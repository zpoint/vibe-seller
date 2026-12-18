"""Telemetry for the hosted MCP endpoint (``/api/mcp``).

Anonymous + privacy-safe, see ``app.telemetry``. A tool call reports
only its NAME (a fixed enum), the outcome, a bounded error category
and a duration — never arguments, task text, ids or the token.
Counters accumulate per key and ``flush_mcp_usage`` sends one event
per key.
"""

import asyncio
import logging
import os
import threading
import time

from app import telemetry
from app.telemetry_events import McpClientName, TelemetryEvent

logger = logging.getLogger(__name__)

FLUSH_INTERVAL_S = 3600
_FLUSH_INTERVAL_ENV = 'VIBE_MCP_USAGE_FLUSH_S'

# Wall-clock timestamps of tool calls in the last 24h — the same
# shape as ``app.ads_client.api_calls_last_24h`` (process-local; a
# restart starts the window over).
_CALL_TIMES: list[float] = []


def record_mcp_call() -> None:
    _CALL_TIMES.append(time.time())


def mcp_calls_last_24h() -> int:
    cutoff = time.time() - 86400
    _CALL_TIMES[:] = [t for t in _CALL_TIMES if t >= cutoff]
    return len(_CALL_TIMES)


# Counters since the last flush. Tool calls are keyed by
# (tool, outcome, error_category, error_detail, user_hash); each entry
# holds calls, duration_ms_sum, duration_ms_max and the distinct
# session ids seen. Sessions are keyed by
# (client_name bucket, protocol_version) and hold a count.
_tool_usage: dict[tuple, dict] = {}
_session_usage: dict[tuple[str, str], int] = {}
_usage_lock = threading.Lock()
_window_started_at = time.monotonic()


def send_mcp_session_started(
    *, client_name: str | None, protocol_version: str
) -> None:
    key = (McpClientName.bucket(client_name), protocol_version)
    with _usage_lock:
        _session_usage[key] = _session_usage.get(key, 0) + 1


def send_mcp_tool_called(
    *,
    tool: str,
    outcome: str,
    error_category: str | None,
    duration_ms: int,
    user_id: str | None,
    error_detail: str | None = None,
    session_id: str | None = None,
) -> None:
    record_mcp_call()
    duration = max(0, int(duration_ms))
    key = (
        tool,
        outcome,
        error_category,
        error_detail,
        telemetry.user_hash(user_id),
    )
    with _usage_lock:
        entry = _tool_usage.get(key)
        if entry is None:
            entry = {
                'calls': 0,
                'duration_ms_sum': 0,
                'duration_ms_max': 0,
                'sessions': set(),
            }
            _tool_usage[key] = entry
        entry['calls'] += 1
        entry['duration_ms_sum'] += duration
        if duration > entry['duration_ms_max']:
            entry['duration_ms_max'] = duration
        if session_id:
            # The anonymous session grouping (``router._session_id_for``):
            # a random uuid the endpoint issued, or a digest — never the
            # token or anything the caller supplied.
            entry['sessions'].add(session_id)


def _swap_usage() -> tuple[dict, dict, int]:
    """Take the counters accumulated since the last flush."""
    global _tool_usage, _session_usage, _window_started_at
    now = time.monotonic()
    with _usage_lock:
        tool_usage, _tool_usage = _tool_usage, {}
        session_usage, _session_usage = _session_usage, {}
        window_s = max(0, int(now - _window_started_at))
        _window_started_at = now
    return tool_usage, session_usage, window_s


def flush_mcp_usage() -> None:
    """Send the accumulated counters as one event per key."""
    tool_usage, session_usage, window_s = _swap_usage()
    for key, entry in tool_usage.items():
        tool, outcome, error_category, error_detail, user_hash = key
        props = {
            'tool': tool,
            'outcome': outcome,
            'user_hash': user_hash,
            'via': 'mcp',
            'calls': entry['calls'],
            'sessions': len(entry['sessions']),
            'duration_ms_sum': entry['duration_ms_sum'],
            'duration_ms_max': entry['duration_ms_max'],
            'window_s': window_s,
        }
        if error_category:
            props['error_category'] = error_category
        if error_detail:
            props['error_detail'] = error_detail
        telemetry.send(TelemetryEvent.MCP_TOOL_CALLED, props)
    for (client_name, protocol_version), sessions in session_usage.items():
        telemetry.send(
            TelemetryEvent.MCP_SESSION_STARTED,
            {
                'client_name': client_name,
                'protocol_version': protocol_version,
                'sessions': sessions,
                'window_s': window_s,
            },
        )


def flush_interval_s() -> float:
    raw = os.environ.get(_FLUSH_INTERVAL_ENV, '').strip()
    if not raw:
        return float(FLUSH_INTERVAL_S)
    try:
        value = float(raw)
    except ValueError:
        return float(FLUSH_INTERVAL_S)
    return value if value > 0 else float(FLUSH_INTERVAL_S)


async def usage_flush_loop() -> None:
    while True:
        await asyncio.sleep(flush_interval_s())
        try:
            flush_mcp_usage()
        except Exception:
            logger.exception('MCP usage flush failed')


__all__ = [
    'FLUSH_INTERVAL_S',
    'flush_interval_s',
    'flush_mcp_usage',
    'mcp_calls_last_24h',
    'send_mcp_session_started',
    'send_mcp_tool_called',
    'usage_flush_loop',
]
