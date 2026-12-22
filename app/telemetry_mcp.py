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
import time

from app import telemetry
from app.telemetry_events import McpClientName, TelemetryEvent
from app.telemetry_rollup import Rollup
from app.telemetry_via import CHAT_BOT, current_via

logger = logging.getLogger(__name__)

FLUSH_INTERVAL_S = 3600
_FLUSH_INTERVAL_ENV = 'VIBE_MCP_USAGE_FLUSH_S'

# Wall-clock timestamps of tool calls in the last 24h — the same
# shape as ``app.ads_call_stats.api_calls_last_24h`` (process-local; a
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
def _new_tool_entry() -> dict:
    return {
        'calls': 0,
        'duration_ms_sum': 0,
        'duration_ms_max': 0,
        'sessions': set(),
    }


_tool_usage: Rollup[tuple, dict] = Rollup(_new_tool_entry)
_session_usage: Rollup[tuple[str, str], int] = Rollup(int)


def send_mcp_session_started(
    *, client_name: str | None, protocol_version: str
) -> None:
    if current_via() == CHAT_BOT:
        return  # our own chat bot's plumbing, not MCP use
    key = (McpClientName.bucket(client_name), protocol_version)
    _session_usage.add(key, lambda sessions: sessions + 1)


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
    if current_via() == CHAT_BOT:
        return  # our own chat bot's plumbing, not MCP use
    record_mcp_call()
    duration = max(0, int(duration_ms))
    key = (
        tool,
        outcome,
        error_category,
        error_detail,
        telemetry.user_hash(user_id),
    )

    def _count(entry: dict) -> dict:
        entry['calls'] += 1
        entry['duration_ms_sum'] += duration
        if duration > entry['duration_ms_max']:
            entry['duration_ms_max'] = duration
        if session_id:
            # The anonymous session grouping (``router._session_id_for``):
            # a random uuid the endpoint issued, or a digest — never the
            # token or anything the caller supplied.
            entry['sessions'].add(session_id)
        return entry

    _tool_usage.add(key, _count)


def flush_mcp_usage() -> None:
    """Send the accumulated counters as one event per key."""
    tool_usage, window_s = _tool_usage.drain()
    session_usage, session_window_s = _session_usage.drain()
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
                'window_s': session_window_s,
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
