"""Each turn's result message carries the deliverable recorded in it.

``set_task_result`` keeps only the latest deliverable in
``task.result``; the transcript is the only place an earlier turn's
report survives. The CLI's own result text merely repeats the agent's
closing words, so a turn whose report was recorded (often from a file)
kept a short summary in its transcript, and the report itself was lost
the moment the next turn recorded its own.
"""

from unittest.mock import AsyncMock, patch

import pytest

from app.ai.base import AIAgentBackend
from app.ai.claude_backend import AgentSession

pytestmark = pytest.mark.unit

REPORT = '## Report\n\n| store | profit |\n|---|---|\n| a | 100 |'


def _session() -> AgentSession:
    return AgentSession(task_id='t-1', prompt='p', mode='execute')


async def _end_turn(session: AgentSession, text: str) -> list[tuple]:
    emitted: list[tuple[str, str]] = []

    async def _emit(role, content):
        emitted.append((role, content))

    with patch.object(session, '_emit_message', _emit):
        await session._handle_event({'type': 'result', 'result': text})
    return [e for e in emitted if e[0] == 'result']


async def test_the_recorded_report_is_the_turns_result():
    session = _session()
    session.note_recorded_result(REPORT)
    assert await _end_turn(session, 'Done, see the report.') == [
        ('result', REPORT)
    ]


async def test_a_turn_that_recorded_nothing_keeps_the_cli_text():
    session = _session()
    assert await _end_turn(session, 'Plain answer.') == [
        ('result', 'Plain answer.')
    ]


async def test_a_recorded_report_belongs_to_one_turn_only():
    session = _session()
    session.note_recorded_result(REPORT)
    await _end_turn(session, 'Done.')
    with patch.object(session, '_send_stdin', AsyncMock(return_value=True)):
        assert await session.send_user_message('And the fees?')
    assert await _end_turn(session, 'Fees are 20.') == [
        ('result', 'Fees are 20.')
    ]


async def test_a_follow_up_drops_a_report_its_turn_never_showed():
    """Recorded, then the turn ended without a card (a credential
    error): the next turn must not show that report as its own."""
    session = _session()
    session.note_recorded_result(REPORT)
    with patch.object(session, '_send_stdin', AsyncMock(return_value=True)):
        await session.send_user_message('Try again')
    assert await _end_turn(session, 'Retried.') == [('result', 'Retried.')]


def test_the_backend_hands_the_report_to_the_live_session():
    session = _session()

    class _Backend(AIAgentBackend):
        run = stop = submit_answer = send_message = None
        approve_plan = reject_plan = is_running = None

        def get_session(self, task_id):
            return session if task_id == 't-1' else None

    backend = _Backend.__new__(_Backend)
    backend.note_recorded_result('t-1', REPORT)
    backend.note_recorded_result('gone', 'ignored')  # no session: no-op
    assert session._recorded_result == REPORT
