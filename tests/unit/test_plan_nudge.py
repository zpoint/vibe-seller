"""A planning turn that ends without a plan is nudged once.

A plan-mode turn that ends with no ExitPlanMode call has produced a plan
draft, and the run is failed for it. Like every check it is refused once
naming what is unmet: the first such turn gets one message asking for
the plan, in the same session; a second one closes the session as
before (and ``_settle_missing_plan`` fails the run).

Driven through the real ``AgentSession._handle_event``; only the stdin
pipe is faked.
"""

from unittest.mock import patch

import pytest

from app.ai.claude_backend import AgentSession
from app.ai.claude_backend_turns import PLAN_NUDGE

pytestmark = pytest.mark.unit


class _Pipe:
    """What reached the CLI's stdin, and when it was closed."""

    def __init__(self, alive: bool = True):
        self.alive = alive
        self.sent: list[dict] = []
        self.closed: list[str] = []

    async def send(self, msg, *, label='stdin'):
        if not self.alive:
            return False
        self.sent.append(msg)
        return True

    async def close(self, reason, emit=True):
        self.closed.append(reason)

    def user_texts(self) -> list[str]:
        return [
            m['message']['content'] for m in self.sent if m['type'] == 'user'
        ]


def _planning_session() -> AgentSession:
    session = AgentSession(
        task_id='plan-nudge-task', prompt='p', mode='plan_then_execute'
    )
    assert session._executing is False
    return session


async def _end_turn(session, pipe, *, text='Here is my plan…', error=False):
    async def _emit(role, content):
        pass

    event = {'type': 'result', 'result': text}
    if error:
        event['is_error'] = True
    with (
        patch.object(session, '_send_stdin', pipe.send),
        patch.object(session, '_close_stdin', pipe.close),
        patch.object(session, '_emit_message', _emit),
    ):
        await session._handle_event(event)


async def test_the_first_planless_turn_is_asked_for_its_plan():
    session, pipe = _planning_session(), _Pipe()
    await _end_turn(session, pipe)
    assert pipe.user_texts() == [PLAN_NUDGE]
    assert pipe.closed == []


async def test_a_second_planless_turn_closes_the_session():
    session, pipe = _planning_session(), _Pipe()
    await _end_turn(session, pipe)
    await _end_turn(session, pipe, text='Still only a draft')
    assert pipe.user_texts() == [PLAN_NUDGE]
    assert pipe.closed == ['plan_skip']


async def test_a_plan_submitted_after_the_nudge_is_not_closed():
    session, pipe = _planning_session(), _Pipe()
    await _end_turn(session, pipe)
    # ExitPlanMode saved the plan (the hook sets this).
    session._plan_saved = True
    await _end_turn(session, pipe, text='Plan submitted')
    assert pipe.user_texts() == [PLAN_NUDGE]
    assert pipe.closed == []


async def test_an_error_result_is_not_a_missing_plan():
    session, pipe = _planning_session(), _Pipe()
    await _end_turn(session, pipe, text='API Error: 500', error=True)
    assert pipe.user_texts() == []
    assert pipe.closed == ['plan_skip']


async def test_a_nudge_that_cannot_be_delivered_closes_as_before():
    session, pipe = _planning_session(), _Pipe(alive=False)
    await _end_turn(session, pipe)
    assert pipe.closed == ['plan_skip']


async def test_an_executing_turn_is_never_nudged():
    session = AgentSession(task_id='exec-task', prompt='p', mode='execute')
    pipe = _Pipe()
    await _end_turn(session, pipe, text='Done')
    assert pipe.user_texts() == []
