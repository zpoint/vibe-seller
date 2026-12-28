"""MCP usage counters accumulate per key and flush as one event per
key."""

import asyncio

from fastapi.testclient import TestClient
import pytest

from app import main, telemetry, telemetry_mcp
from app.ai.claude_backend_manager import agent_manager

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _clean_usage(monkeypatch):
    monkeypatch.setattr(telemetry, 'send', lambda event, props=None: None)
    telemetry_mcp.flush_mcp_usage()


@pytest.fixture
def app_under_test(monkeypatch):
    """The app for one test that starts and stops its lifespan
    in-process.

    Shutting the app down stops every agent and closes
    ``agent_manager``'s process-wide slot limiter for good — a
    server-exit action: every later test in this process that takes an
    agent slot would wait on a limiter that never grants again. Stub
    that step; these tests are about the rest of the shutdown.
    """

    async def no_agents() -> None:
        return None

    monkeypatch.setattr(main, 'stop_agents_for_shutdown', no_agents)
    return main.app


def _events(monkeypatch):
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        telemetry,
        'send',
        lambda event, props=None: events.append((event, dict(props or {}))),
    )
    telemetry_mcp.flush_mcp_usage()
    events.clear()
    return events


def _call(tool, outcome, error_category, duration_ms, user_id, **extra):
    telemetry_mcp.send_mcp_tool_called(
        tool=tool,
        outcome=outcome,
        error_category=error_category,
        duration_ms=duration_ms,
        user_id=user_id,
        **extra,
    )


def test_n_calls_over_k_keys_flush_as_k_events_summing_to_n(monkeypatch):
    events = _events(monkeypatch)
    before = telemetry_mcp.mcp_calls_last_24h()
    for _ in range(10):
        _call('wait_task', 'ok', None, 10, 'u1', session_id='s1')
    for _ in range(5):
        _call(
            'list_tasks',
            'error',
            'tool_error',
            30,
            'u1',
            session_id='s1',
        )
    for _ in range(3):
        _call('wait_task', 'ok', None, 7, 'u2', session_id='s1')
    telemetry_mcp.flush_mcp_usage()

    calls = [p for e, p in events if e == 'mcp_tool_called']
    assert len(calls) == 3
    assert sum(p['calls'] for p in calls) == 18
    # u1 and u2 are separate user hashes: two wait_task/ok keys.
    wait_ok = [
        p for p in calls if p['tool'] == 'wait_task' and p['outcome'] == 'ok'
    ]
    assert sorted(p['calls'] for p in wait_ok) == [3, 10]
    ten = next(p for p in wait_ok if p['calls'] == 10)
    assert ten['duration_ms_sum'] == 100
    assert ten['duration_ms_max'] == 10
    assert ten['via'] == 'mcp'
    assert 'error_detail' not in ten
    assert 'duration_ms' not in ten
    assert 'session_id' not in ten
    assert isinstance(ten['window_s'], int)

    failed = next(p for p in calls if p.get('error_category') == 'tool_error')
    assert failed['calls'] == 5
    assert failed['duration_ms_sum'] == 150
    assert failed['duration_ms_max'] == 30
    assert telemetry_mcp.mcp_calls_last_24h() == before + 18


def test_error_detail_and_duration_aggregation(monkeypatch):
    events = _events(monkeypatch)
    for duration in (10, 50, 20, -5):
        _call(
            'wait_task',
            'error',
            'invalid_params',
            duration,
            'u1',
            error_detail='unknown_arg:other',
            session_id='s1',
        )
    telemetry_mcp.flush_mcp_usage()
    [props] = [p for e, p in events if e == 'mcp_tool_called']
    assert props['error_detail'] == 'unknown_arg:other'
    assert props['calls'] == 4
    assert props['duration_ms_sum'] == 80
    assert props['duration_ms_max'] == 50


def test_sessions_are_counted_distinct_per_key(monkeypatch):
    events = _events(monkeypatch)
    for session_id in ('a', 'a', 'b', 'c', 'b'):
        _call('list_stores', 'ok', None, 5, 'u1', session_id=session_id)
    _call('list_stores', 'ok', None, 5, 'u1', session_id=None)
    telemetry_mcp.flush_mcp_usage()
    [props] = [p for e, p in events if e == 'mcp_tool_called']
    assert props['calls'] == 6
    assert props['sessions'] == 3


def test_flush_resets_counters(monkeypatch):
    events = _events(monkeypatch)
    _call('list_stores', 'ok', None, 5, 'u1', session_id='a')
    telemetry_mcp.flush_mcp_usage()
    _call('list_stores', 'ok', None, 5, 'u1', session_id='a')
    telemetry_mcp.flush_mcp_usage()
    calls = [p for e, p in events if e == 'mcp_tool_called']
    assert [p['calls'] for p in calls] == [1, 1]


def test_empty_flush_sends_nothing(monkeypatch):
    events = _events(monkeypatch)
    telemetry_mcp.flush_mcp_usage()
    assert events == []


def test_session_started_rolls_up_by_client_and_protocol(monkeypatch):
    events = _events(monkeypatch)
    for _ in range(2):
        telemetry_mcp.send_mcp_session_started(
            client_name='claude-code', protocol_version='2025-06-18'
        )
    telemetry_mcp.send_mcp_session_started(
        client_name='claude-code', protocol_version='2025-03-26'
    )
    telemetry_mcp.send_mcp_session_started(
        client_name='other-client', protocol_version='2025-06-18'
    )
    telemetry_mcp.flush_mcp_usage()
    sessions = [p for e, p in events if e == 'mcp_session_started']
    assert len(sessions) == 3
    assert sum(p['sessions'] for p in sessions) == 4
    by_key = {
        (p['client_name'], p['protocol_version']): p['sessions']
        for p in sessions
    }
    assert by_key == {
        ('claude-code', '2025-06-18'): 2,
        ('claude-code', '2025-03-26'): 1,
        ('other-client', '2025-06-18'): 1,
    }
    assert all(isinstance(p['window_s'], int) for p in sessions)


def test_flush_interval_default_and_env_override(monkeypatch):
    monkeypatch.delenv('VIBE_MCP_USAGE_FLUSH_S', raising=False)
    assert telemetry_mcp.flush_interval_s() == 3600.0
    monkeypatch.setenv('VIBE_MCP_USAGE_FLUSH_S', '120')
    assert telemetry_mcp.flush_interval_s() == 120.0
    monkeypatch.setenv('VIBE_MCP_USAGE_FLUSH_S', 'nope')
    assert telemetry_mcp.flush_interval_s() == 3600.0
    monkeypatch.setenv('VIBE_MCP_USAGE_FLUSH_S', '0')
    assert telemetry_mcp.flush_interval_s() == 3600.0


async def test_usage_flush_loop_flushes_each_interval(monkeypatch):
    sleeps: list[float] = []
    flushed: list[int] = []

    async def fake_sleep(delay):
        sleeps.append(delay)
        if len(sleeps) == 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(telemetry_mcp.asyncio, 'sleep', fake_sleep)
    monkeypatch.setattr(
        telemetry_mcp, 'flush_mcp_usage', lambda: flushed.append(1)
    )
    monkeypatch.setenv('VIBE_MCP_USAGE_FLUSH_S', '120')
    with pytest.raises(asyncio.CancelledError):
        await telemetry_mcp.usage_flush_loop()
    assert sleeps == [120.0, 120.0, 120.0]
    assert len(flushed) == 2


def test_lifespan_shutdown_flushes_counted_usage(monkeypatch, app_under_test):
    events = _events(monkeypatch)
    with TestClient(app_under_test):
        telemetry_mcp.send_mcp_tool_called(
            tool='list_tasks',
            outcome='ok',
            error_category=None,
            duration_ms=5,
            user_id='u1',
            session_id='s1',
        )
        telemetry_mcp.send_mcp_session_started(
            client_name='claude-code', protocol_version='2025-06-18'
        )
    calls = [p for e, p in events if e == 'mcp_tool_called']
    assert len(calls) == 1
    assert calls[0]['tool'] == 'list_tasks'
    assert calls[0]['calls'] == 1
    assert calls[0]['sessions'] == 1
    sessions = [p for e, p in events if e == 'mcp_session_started']
    assert len(sessions) == 1
    assert sessions[0]['sessions'] == 1

    # The shutdown must leave the shared agent limiter open for the rest
    # of this process: a later test taking an agent slot (test_wf_chat_
    # limits) would wait forever on a limiter closed by a server-exit
    # action.
    async def takes_a_slot() -> bool:
        try:
            await asyncio.wait_for(agent_manager._slots.acquire(), 0.2)
        except TimeoutError:
            return False
        agent_manager._slots.release()
        return True

    assert asyncio.run(takes_a_slot()), 'the agent slot limiter was closed'
