"""ExitPlanMode with no plan text is refused, never saved for review.

Claude Code hands the plan to the permission request as
``input['plan']`` (read from the session's plan file). When the agent
wrote none, the request carries no plan — e.g. only the deprecated
``allowedPrompts``. The hook used to save that empty text as the plan:
the task waited for approval of nothing, and a schedule's planner
proposed an empty plan that could be approved and then never fire.

One round, shared with the turn-end nudge: the first empty call is
refused naming what is missing; after that a planning session is told
to stop, its turn ends with no plan and the run fails as a plan never
delivered; an executing session keeps its approved plan.

Drives the real ``AgentSession`` hook against a real database; only
the control responses to the CLI are recorded.
"""

import asyncio
from unittest.mock import patch
import uuid

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.ai.claude_backend import AgentSession
import app.ai.claude_backend_hooks as hooks
import app.ai.claude_backend_stream as stream
from app.ai.empty_plan import (
    EMPTY_PLAN_FINAL,
    EMPTY_PLAN_REFUSAL,
    EMPTY_REPLAN_KEPT,
)
import app.database as db_module
from app.models.base import Base
from app.models.schedule import Schedule
from app.models.task import Task
import app.schedule_plan_review as plan_review
from app.task_status_cas import save_agent_plan

pytestmark = pytest.mark.unit

PLAN = '## Plan\n1. Check every widget-006 listing.'
NO_PLAN = {'allowedPrompts': [{'tool': 'Bash', 'prompt': 'run checks'}]}


@pytest_asyncio.fixture
async def maker(monkeypatch):
    engine = create_async_engine(
        'sqlite+aiosqlite://',
        connect_args={'check_same_thread': False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    for module in (db_module, hooks, stream, plan_review):
        monkeypatch.setattr(module, 'async_session', factory)
    yield factory
    await engine.dispose()


async def _task(maker, status: str = 'designing', **fields) -> str:
    task_id = str(uuid.uuid4())
    async with maker() as db:
        db.add(
            Task(
                id=task_id,
                title='Review me',
                status=status,
                plan_mode=True,
                created_by='u',
                **fields,
            )
        )
        await db.commit()
    return task_id


async def _planner(maker) -> tuple[str, str]:
    """A review schedule whose current planner is designing."""
    schedule_id, task_id = str(uuid.uuid4()), str(uuid.uuid4())
    async with maker() as db:
        db.add(
            Schedule(
                id=schedule_id,
                title='Weekly listing check',
                schedule_type='weekly',
                schedule_time='01:00',
                plan_mode=True,
                plan_status='planning',
                current_planning_task_id=task_id,
                created_by='u',
                timezone='UTC',
            )
        )
        db.add(
            Task(
                id=task_id,
                title='Plan: Weekly listing check',
                status='designing',
                plan_mode=True,
                is_plan_only=True,
                schedule_id=schedule_id,
                created_by='u',
            )
        )
        await db.commit()
    return schedule_id, task_id


def _session(task_id: str, *, auto: bool) -> AgentSession:
    session = AgentSession(
        task_id=task_id,
        prompt='test',
        mode='plan_then_execute',
        auto_approve_plan=auto,
    )
    sent: list[tuple[str, str, str]] = []

    async def _record(request_id: str, behavior: str, **kwargs):
        sent.append((request_id, behavior, str(kwargs.get('message') or '')))

    session._send_control_response = _record
    session._sent = sent  # type: ignore[attr-defined]
    return session


async def _exit_plan(session, request_id: str, tool_input: dict):
    """One ExitPlanMode call; a refusal answers at once (no review)."""
    await asyncio.wait_for(
        session._handle_exit_plan_mode_can_use_tool(request_id, tool_input),
        2,
    )


async def _row(maker, model, row_id):
    async with maker() as db:
        return await db.get(model, row_id)


@pytest.mark.parametrize(
    'tool_input',
    [NO_PLAN, {}, {'plan': ''}, {'plan': '  \n\t'}],
    ids=['allowed-prompts-only', 'no-input', 'empty', 'whitespace'],
)
async def test_a_plan_with_no_text_is_refused_not_saved(maker, tool_input):
    task_id = await _task(maker)
    session = _session(task_id, auto=False)

    await _exit_plan(session, 'r1', tool_input)

    task = await _row(maker, Task, task_id)
    assert task.status == 'designing'
    assert task.plan is None
    assert task.plan_history is None
    assert not session.plan_saved_event.is_set()
    assert session._sent == [('r1', 'deny', EMPTY_PLAN_REFUSAL)]


async def test_the_plan_sent_after_the_refusal_waits_for_review(maker):
    task_id = await _task(maker)
    session = _session(task_id, auto=False)

    await _exit_plan(session, 'r1', NO_PLAN)
    call = asyncio.create_task(
        session._handle_exit_plan_mode_can_use_tool('r2', {'plan': PLAN})
    )
    await asyncio.wait_for(session.plan_saved_event.wait(), 2)

    task = await _row(maker, Task, task_id)
    assert task.status == 'planned'
    assert task.plan == PLAN
    # Only the refusal was answered; the plan waits for the user.
    assert session._sent == [('r1', 'deny', EMPTY_PLAN_REFUSAL)]
    call.cancel()


async def test_a_second_empty_plan_ends_planning_without_a_plan(maker):
    task_id = await _task(maker)
    session = _session(task_id, auto=False)

    await _exit_plan(session, 'r1', NO_PLAN)
    await _exit_plan(session, 'r2', NO_PLAN)

    assert [m for _, _, m in session._sent] == [
        EMPTY_PLAN_REFUSAL,
        EMPTY_PLAN_FINAL,
    ]
    task = await _row(maker, Task, task_id)
    assert task.plan is None
    assert task.status == 'designing'

    # The turn then ends with no plan: the round is spent, so it is not
    # nudged again — the session closes and the run is settled as a
    # plan never delivered.
    closed: list[str] = []

    async def _close(reason, emit=True):
        closed.append(reason)

    async def _quiet(*_a, **_k):
        return True

    with (
        patch.object(session, '_send_stdin', _quiet),
        patch.object(session, '_close_stdin', _close),
        patch.object(session, '_emit_message', _quiet),
    ):
        await session._handle_event({'type': 'result', 'result': 'Stopped.'})
    assert closed == ['plan_skip']


async def test_after_the_turn_end_nudge_an_empty_plan_is_final(maker):
    """The nudge and the refusal are the same single round."""
    task_id = await _task(maker)
    session = _session(task_id, auto=False)
    session._plan_nudged = True  # a planless turn was already nudged

    await _exit_plan(session, 'r1', NO_PLAN)

    assert session._sent == [('r1', 'deny', EMPTY_PLAN_FINAL)]


async def test_an_empty_replan_keeps_the_approved_plan(maker):
    task_id = await _task(
        maker,
        'running',
        plan=PLAN,
        started_at='2026-01-01T00:00:00+00:00',
    )
    session = _session(task_id, auto=True)
    session._executing = True

    await _exit_plan(session, 'r1', NO_PLAN)
    await _exit_plan(session, 'r2', {'plan': ' '})

    assert [(b, m) for _, b, m in session._sent] == [
        ('deny', EMPTY_PLAN_REFUSAL),
        ('deny', EMPTY_REPLAN_KEPT),
    ]
    task = await _row(maker, Task, task_id)
    assert task.status == 'running'
    assert task.plan == PLAN


async def test_a_schedule_planner_proposes_no_empty_plan(maker):
    schedule_id, task_id = await _planner(maker)
    # A planner's ExitPlanMode needs no human (plan_auto_accepted).
    session = _session(task_id, auto=True)

    await _exit_plan(session, 'r1', NO_PLAN)

    sched = await _row(maker, Schedule, schedule_id)
    assert sched.plan_status == 'planning'
    assert sched.proposed_plan is None
    assert sched.current_planning_task_id == task_id
    task = await _row(maker, Task, task_id)
    assert task.status == 'designing'
    assert task.plan is None
    assert session._sent == [('r1', 'deny', EMPTY_PLAN_REFUSAL)]

    # Its real plan is then proposed exactly as before.
    with patch.object(session, 'stop', _noop_stop):
        await _exit_plan(session, 'r2', {'plan': PLAN})
    sched = await _row(maker, Schedule, schedule_id)
    assert sched.plan_status == 'pending_approval'
    assert sched.proposed_plan == PLAN
    assert sched.plan_version == 1


async def _noop_stop(*_a, **_k):
    return None


@pytest.mark.parametrize('blank', ['', '   \n'])
async def test_save_agent_plan_never_stores_a_blank_plan(maker, blank):
    task_id = await _task(maker)
    async with maker() as db:
        saved = await save_agent_plan(
            db, task_id, blank, waits_for_approval=True
        )
        assert saved is None
    task = await _row(maker, Task, task_id)
    assert task.status == 'designing'
    assert task.plan is None
    assert task.plan_history is None
