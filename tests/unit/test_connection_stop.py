"""A dead model endpoint ends the run instead of riding out the backoff.

Observed: a task whose model endpoint never answered (connection
refused) stayed "running" while the CLI retried ten times with
exponential backoff — on the pinned CLI (2.1.x) the delays run
~0.5s, 1s, 2s, 4.5s, 9s, 19s, …, summing to ~10 minutes — and then
failed anyway. An endpoint that cannot be reached does not recover
by waiting through a backoff designed for a reachable-but-busy
service. Like the credential-rejection stop, the run ends once the
signal is conclusive: ``CONNECTION_FAILURES_BEFORE_STOP``
consecutive ``api_retry`` events with NO HTTP status — the request
never got an answer (refused / DNS / unreachable; the CLI reports
``error: "unknown"``, ``error_status: null`` — captured live against
both a refused and an unresolvable endpoint).

A retry whose endpoint ANSWERED (429/5xx) keeps the CLI's normal
retry policy and resets the streak, and so does any assistant event
(a completed request).
"""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.ai.claude_backend import AgentSession
import app.ai.claude_backend_stream as stream_mod

pytestmark = pytest.mark.unit


def _retry(error: str, status: int | None) -> dict:
    return {
        'type': 'system',
        'subtype': 'api_retry',
        'attempt': 1,
        'max_retries': 10,
        'retry_delay_ms': 600,
        'error_status': status,
        'error': error,
        'session_id': 's',
    }


def _assistant() -> dict:
    return {
        'type': 'assistant',
        'message': {'content': [{'type': 'text', 'text': 'ok'}]},
    }


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setattr(stream_mod, 'meter_event', AsyncMock())
    s = AgentSession(
        task_id='task-conn', prompt='hi', mode='auto', profile_id='test-profile'
    )
    s.stop = AsyncMock()
    s._emit_message = AsyncMock()
    return s


async def test_streak_stops_the_run(session):
    from app.ai.claude_backend_stream import CONNECTION_FAILURES_BEFORE_STOP

    for _ in range(CONNECTION_FAILURES_BEFORE_STOP - 1):
        await session._handle_event(_retry('unknown', None))
    session.stop.assert_not_awaited()
    assert session._fatal_error is None

    await session._handle_event(_retry('unknown', None))
    await asyncio.sleep(0)

    session.stop.assert_awaited_once()
    assert session._is_error_result is True
    assert session._error_category == 'connection_failed'
    assert 'test-profile' in session._fatal_error

    # Later retries do not stop it twice.
    await session._handle_event(_retry('unknown', None))
    await asyncio.sleep(0)
    session.stop.assert_awaited_once()


async def test_an_answered_retry_resets_the_streak(session):
    from app.ai.claude_backend_stream import CONNECTION_FAILURES_BEFORE_STOP

    for _ in range(CONNECTION_FAILURES_BEFORE_STOP - 1):
        await session._handle_event(_retry('unknown', None))
    # The endpoint answered: the CLI's own retry policy stands and the
    # connection streak is over.
    await session._handle_event(_retry('server_error', 502))
    session.stop.assert_not_awaited()

    for _ in range(CONNECTION_FAILURES_BEFORE_STOP - 1):
        await session._handle_event(_retry('unknown', None))
    session.stop.assert_not_awaited()
    assert session._fatal_error is None


async def test_a_completed_request_resets_the_streak(session):
    from app.ai.claude_backend_stream import CONNECTION_FAILURES_BEFORE_STOP

    for _ in range(CONNECTION_FAILURES_BEFORE_STOP - 1):
        await session._handle_event(_retry('unknown', None))
    # An assistant message is a completed request: reachable again.
    await session._handle_event(_assistant())
    session.stop.assert_not_awaited()

    for _ in range(CONNECTION_FAILURES_BEFORE_STOP - 1):
        await session._handle_event(_retry('unknown', None))
    session.stop.assert_not_awaited()
    assert session._fatal_error is None


async def test_answered_errors_never_trigger_the_stop(session):
    # 429s and 5xx carry an HTTP status: the endpoint answered, so the
    # CLI's normal retry policy applies — however many pile up.
    for _ in range(12):
        await session._handle_event(_retry('rate_limit', 429))
    for _ in range(12):
        await session._handle_event(_retry('server_error', 502))
    session.stop.assert_not_awaited()
    assert session._fatal_error is None
    assert session._error_category == 'rate_limit'


async def test_auth_rejections_still_stop_on_their_own_counter(session):
    # The two counters are independent: a connection streak does not
    # consume the auth strikes, and vice versa.
    await session._handle_event(_retry('authentication_failed', 401))
    await session._handle_event(_retry('unknown', None))
    await session._handle_event(_retry('authentication_failed', 401))
    await asyncio.sleep(0)
    session.stop.assert_awaited_once()
    assert session._error_category == 'auth_failed'
    assert session._fatal_error is not None
    assert 'credentials' in session._fatal_error
