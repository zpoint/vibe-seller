"""A late ExitPlanMode never reopens a task that already finished.

A review schedule's planner (``is_plan_only``) hands its plan to the
schedule once: ``record_plan_proposal`` makes it the proposal and ends
the task COMPLETED, and the hook answers ``deny`` ("your work is done").
An agent may call ExitPlanMode again after that deny — the e2e mock CLI
does it every run, reading any deny as "revise the plan". The plan save
used to write ``status=planned`` unconditionally, so the second call
reopened the COMPLETED planner (an illegal completed → planned move),
overwrote its plan, and ``record_plan_proposal`` then failed it with "A
newer planning run replaced this one." — while the schedule kept the
proposal the same planner had just made. The owner saw a failed planner
in the planning history of a plan that was waiting for approval.

The same unconditional write let a stopped task (FAILED) come back as
PLANNED when its ExitPlanMode was already in flight.

These tests drive the real ``AgentSession`` hook path against a real
database; only the CLI's stdin (the control responses) is recorded.
"""

import asyncio
import json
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
import app.database as db_module
from app.models.base import Base
from app.models.schedule import Schedule
from app.models.task import Task
import app.schedule_plan_review as plan_review

pytestmark = pytest.mark.unit

PLAN = '## Plan\n1. Check every widget-006 listing.'
REVISED = PLAN + '\n\n(revised based on feedback)'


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


async def _task(maker, status: str, **fields) -> str:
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


def _session(task_id: str, *, auto: bool) -> AgentSession:
    """The real session; only its replies to the CLI are recorded."""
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


async def _row(maker, model, row_id):
    async with maker() as db:
        return await db.get(model, row_id)


class TestPlannerHandsItsPlanOverOnce:
    async def test_exit_plan_mode_after_the_hand_off_changes_nothing(
        self, maker
    ):
        schedule_id, task_id = await _planner(maker)
        # A planner's ExitPlanMode is accepted without a human (its
        # "approval" is only the hand-off) — plan_auto_accepted.
        session = _session(task_id, auto=True)

        await session._handle_exit_plan_mode_can_use_tool('r1', {'plan': PLAN})

        sched = await _row(maker, Schedule, schedule_id)
        assert sched.plan_status == 'pending_approval'
        assert sched.proposed_plan == PLAN
        assert sched.plan_version == 1
        assert sched.current_planning_task_id is None
        task = await _row(maker, Task, task_id)
        assert task.status == 'completed'

        # The agent reads the hand-off deny as "revise" and calls
        # ExitPlanMode again, as the e2e mock CLI does.
        await session._handle_exit_plan_mode_can_use_tool(
            'r2', {'plan': REVISED}
        )

        task = await _row(maker, Task, task_id)
        assert task.status == 'completed'
        assert task.error is None
        assert task.error_category is None
        assert task.plan == PLAN
        assert len(json.loads(task.plan_history)) == 1
        sched = await _row(maker, Schedule, schedule_id)
        assert sched.plan_status == 'pending_approval'
        assert sched.proposed_plan == PLAN
        assert sched.plan_version == 1
        # Both calls are refused: the planner never executes.
        assert [(r, b) for r, b, _ in session._sent] == [
            ('r1', 'deny'),
            ('r2', 'deny'),
        ]

    async def test_the_planner_is_never_planned(self, maker, monkeypatch):
        """``planned`` asks a person to review. A planner's plan asks
        nobody until the hand-over makes it the schedule's proposal, so
        no reader may see the task ``planned`` with the schedule still
        ``planning`` (``wait_task`` returned in that window)."""
        schedule_id, task_id = await _planner(maker)
        session = _session(task_id, auto=True)
        seen: list[tuple[str, str]] = []
        approve = session._approve_plan_request

        async def _observe(*args):
            task = await _row(maker, Task, task_id)
            sched = await _row(maker, Schedule, schedule_id)
            seen.append((task.status, sched.plan_status))
            await approve(*args)

        monkeypatch.setattr(session, '_approve_plan_request', _observe)

        await session._handle_exit_plan_mode_can_use_tool('r1', {'plan': PLAN})

        assert seen == [('designing', 'planning')]
        sched = await _row(maker, Schedule, schedule_id)
        assert sched.proposed_plan == PLAN


class TestFinishedTaskIsNotReopened:
    @pytest.mark.parametrize('status', ['completed', 'failed'])
    @pytest.mark.parametrize('auto', [True, False], ids=['auto', 'review'])
    async def test_late_exit_plan_mode_is_refused(self, maker, status, auto):
        # e.g. the user stopped the task while its ExitPlanMode was
        # already on its way from the CLI.
        task_id = await _task(maker, status, error='Stopped by user')
        session = _session(task_id, auto=auto)

        call = asyncio.create_task(
            session._handle_exit_plan_mode_can_use_tool('r1', {'plan': PLAN})
        )
        try:
            await asyncio.wait_for(asyncio.shield(call), 2)
        except TimeoutError:
            pass  # parked for a human: the assertions below say why
        finally:
            call.cancel()

        task = await _row(maker, Task, task_id)
        assert task.status == status
        assert task.plan is None
        assert task.plan_history is None
        assert session._sent == [
            ('r1', 'deny', 'This task is no longer planning; stop here.')
        ]
        assert not session.plan_saved_event.is_set()


class TestPlanningTaskStillSavesItsPlan:
    """A live session's plan still lands: from designing, from running
    (a re-plan), and from a status on_start has not moved yet."""

    async def test_first_plan_waits_for_review(self, maker):
        task_id = await _task(maker, 'designing')
        session = _session(task_id, auto=False)

        call = asyncio.create_task(
            session._handle_exit_plan_mode_can_use_tool('r1', {'plan': PLAN})
        )
        await asyncio.wait_for(session.plan_saved_event.wait(), 2)
        task = await _row(maker, Task, task_id)
        assert task.status == 'planned'
        assert task.plan == PLAN
        assert session._sent == []  # parked for the user's decision
        call.cancel()

    async def test_a_plan_accepted_at_once_goes_straight_to_running(
        self, maker
    ):
        task_id = await _task(maker, 'designing')
        session = _session(task_id, auto=True)

        await session._handle_exit_plan_mode_can_use_tool('r1', {'plan': PLAN})

        task = await _row(maker, Task, task_id)
        assert task.status == 'running'
        assert task.plan == PLAN
        assert task.started_at
        assert [(r, b) for r, b, _ in session._sent] == [('r1', 'allow')]

    async def test_replan_during_execution_runs_at_once(self, maker):
        # Approved earlier (``started_at``): a re-plan in the same
        # session is accepted without another Confirm.
        task_id = await _task(
            maker, 'running', started_at='2026-01-01T00:00:00+00:00'
        )
        session = _session(task_id, auto=True)

        await session._handle_exit_plan_mode_can_use_tool(
            'r1', {'plan': REVISED}
        )

        task = await _row(maker, Task, task_id)
        assert task.status == 'running'
        assert task.plan == REVISED
        assert [(r, b) for r, b, _ in session._sent] == [('r1', 'allow')]

    @pytest.mark.parametrize('status', ['pending', 'queued'])
    async def test_plan_before_on_start_moved_the_status(self, maker, status):
        """The session planned before on_start moved the task: the save
        takes the legal steps (→ designing → planned), never a skip."""
        task_id = await _task(maker, status)
        session = _session(task_id, auto=False)

        call = asyncio.create_task(
            session._handle_exit_plan_mode_can_use_tool('r1', {'plan': PLAN})
        )
        await asyncio.wait_for(session.plan_saved_event.wait(), 2)
        task = await _row(maker, Task, task_id)
        assert task.status == 'planned'
        assert task.plan == PLAN
        call.cancel()
