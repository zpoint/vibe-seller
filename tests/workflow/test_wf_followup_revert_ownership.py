"""A follow-up launch's revert may only undo row writes carrying ITS
OWN identity.

Observed live (e2e-mock-cli, test_stop_mid_turn_then_continue): the
client stopped a task mid-launch and continued it within ~50ms. The
stopped launch's ``spawn_followup_agent`` revert ran AFTER the
continue's router had re-queued the row (QUEUED) — its guard
(``status in (QUEUED, RUNNING, DESIGNING)``) matched a state that
launch never wrote, so it clobbered the continue's QUEUED back to the
pre-stop terminal state. The continue's own compare-and-set then
failed, the launch returned False without a single log line, and the
user's message was lost — the task sat terminal with nothing running.

Ownership is now a LAUNCH TOKEN: the router commits the QUEUED with
the token in its ``wait_condition``; the spawn's on_start only takes
over a QUEUED row carrying the same token; the failure revert only
undoes writes carrying it. These tests pin all three directions:

* a stop → continue: the continue survives (the original race);
* a launch that dies before on_start with no stop and no newer
  message: its own QUEUED reverts (no phantom waiting task);
* a stop while the launch had not started: the stop's FAILED stands.
"""

import asyncio
from datetime import UTC, datetime
import json
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models.task import Task
from app.models.user import User
import app.task_runner_followup as followup_mod
from app.task_states import TaskStatus

pytestmark = pytest.mark.workflow


class _ScriptedManager:
    """The launch contract, scripted per call.

    Each ``run`` call pops its behaviour: ``(reached, release,
    outcome, call_on_start)``. It optionally performs the spawn's
    ``on_start`` (the compare-and-set), signals it reached the gate,
    parks until the test releases it, then reports the outcome — the
    ordering ``_launch`` guarantees (on_start runs before the launch
    resolves). ``is_launching`` reports whether a behaviour is
    currently parked (a newer launch in flight).
    """

    def __init__(self, behaviours):
        self._behaviours = list(behaviours)
        self._parked = 0

    async def run(self, task_id, prompt, *, on_start=None, **kwargs):
        reached, release, outcome, call_on_start = self._behaviours.pop(0)
        if call_on_start and on_start is not None:
            if not await on_start():
                return False
        reached.set()
        self._parked += 1
        try:
            await release.wait()
        finally:
            self._parked -= 1
        return outcome

    def is_launching(self, task_id) -> bool:
        return self._parked > 0

    def is_running(self, task_id) -> bool:
        return False

    async def reject_plan(self, task_id, **kwargs):
        return False


async def _noop_finalize(*_a, **_k):
    return None


async def _make_task(override_async_session) -> str:
    """A terminal, resumable task — the state after a first turn."""
    task_id = 'revert-race-task-1'
    now = datetime.now(UTC).isoformat()
    async with override_async_session() as db:
        owner = (await db.execute(select(User).limit(1))).scalars().first()
        db.add(
            Task(
                id=task_id,
                title='Drafted report',
                status=TaskStatus.COMPLETED.value,
                session_id='sess-draft',
                result='turn one done',
                created_by=owner.id,
                created_at=now,
                updated_at=now,
            )
        )
        await db.commit()
    return task_id


def _queue_write(token: str) -> str:
    """The router's QUEUED commit for one launch, token included."""
    return json.dumps({
        'woken_by': 'user',
        'woken_at': datetime.now(UTC).isoformat(),
        'trigger_data': 'go on',
        'launch_token': token,
    })


async def _set_row(override_async_session, task_id, **fields):
    async with override_async_session() as db:
        row = await db.get(Task, task_id)
        for key, value in fields.items():
            setattr(row, key, value)
        await db.commit()


async def _row(override_async_session, task_id) -> Task:
    async with override_async_session() as db:
        return await db.get(Task, task_id)


def _spawn(task_id, token, *, revert_status=TaskStatus.COMPLETED):
    return followup_mod.spawn_followup_agent(
        task_id,
        None,
        prompt='go on',
        system_extra='',
        mode='auto',
        profile_id='default',
        auto_approve_plan=False,
        revert_status=revert_status,
        resume=True,
        start_as=TaskStatus.RUNNING,
        launch_token=token,
    )


async def test_a_stopped_launchs_revert_spares_a_newer_continue(
    admin_user, override_async_session
):
    """The original race: stop mid-launch, continue within the window."""
    task_id = await _make_task(override_async_session)

    a_reached, a_release = asyncio.Event(), asyncio.Event()
    b_reached, b_release = asyncio.Event(), asyncio.Event()
    b_release.set()  # B's launch runs through: it is not the one gated
    manager = _ScriptedManager([
        # Launch A (the stopped turn): on_start moves the row, then it
        # parks — the stop arrives while it is preparing — and it
        # resolves as "stopped before its agent started".
        (a_reached, a_release, False, True),
        # Launch B (the continue): starts only after A fully unwound
        # (run() serialises launches per task). True = it spawned.
        (b_reached, b_release, True, True),
    ])

    with (
        patch.object(followup_mod, 'agent_manager', manager),
        patch.object(followup_mod, 'finalize_followup_session', _noop_finalize),
    ):
        # The slow message's router shape: QUEUED (token A), spawn A.
        await _set_row(
            override_async_session,
            task_id,
            status=TaskStatus.QUEUED.value,
            wait_condition=_queue_write('token-a'),
        )
        spawn_a = asyncio.create_task(_spawn(task_id, 'token-a'))
        await asyncio.wait_for(a_reached.wait(), timeout=5)
        assert (await _row(override_async_session, task_id)).status == (
            TaskStatus.RUNNING.value
        )

        # The stop fails the row…
        await _set_row(
            override_async_session,
            task_id,
            status=TaskStatus.FAILED.value,
            error='stopped by user',
        )
        # …and the user continues: the router re-queues with token B.
        await _set_row(
            override_async_session,
            task_id,
            status=TaskStatus.QUEUED.value,
            wait_condition=_queue_write('token-b'),
        )

        # A unwinds: "stopped before its agent started". Its revert
        # must NOT touch the QUEUED token B carries.
        a_release.set()
        started_a = await asyncio.wait_for(spawn_a, timeout=5)
        assert not started_a
        assert (await _row(override_async_session, task_id)).status == (
            TaskStatus.QUEUED.value
        ), 'the stopped launch reverted a row state it never wrote'

        # The continue launches: its compare-and-set finds the row
        # QUEUED with ITS token and moves it — the message survives.
        # (The spawn returns None on success; b_reached proves the
        # launch got past its compare-and-set, and the row proves it
        # moved.)
        await _spawn(task_id, 'token-b')
        assert b_reached.is_set(), 'the continue was lost to the revert'
        assert (await _row(override_async_session, task_id)).status == (
            TaskStatus.RUNNING.value
        )


async def test_a_launch_that_dies_before_on_start_reverts_its_queue(
    admin_user, override_async_session
):
    """No stop, no newer message: the launch's own QUEUED is undone —
    the UI must not show a task waiting for an agent that gave up."""
    task_id = await _make_task(override_async_session)
    reached, release = asyncio.Event(), asyncio.Event()
    manager = _ScriptedManager([
        # The launch never reaches on_start (no slot granted, a
        # refused spawn) and resolves as not-started.
        (reached, release, False, False),
    ])

    with (
        patch.object(followup_mod, 'agent_manager', manager),
        patch.object(followup_mod, 'finalize_followup_session', _noop_finalize),
    ):
        await _set_row(
            override_async_session,
            task_id,
            status=TaskStatus.QUEUED.value,
            wait_condition=_queue_write('token-a'),
        )
        release.set()
        started = await _spawn(task_id, 'token-a')
        assert not started

    row = await _row(override_async_session, task_id)
    assert row.status == TaskStatus.COMPLETED.value
    assert row.wait_condition is None


async def test_a_stop_while_the_launch_had_not_started_stands(
    admin_user, override_async_session
):
    """The stop's FAILED is another writer's write: the revert leaves
    it — the row must not flip back to the pre-stop terminal state."""
    task_id = await _make_task(override_async_session)
    reached, release = asyncio.Event(), asyncio.Event()
    manager = _ScriptedManager([
        (reached, release, False, False),
    ])

    with (
        patch.object(followup_mod, 'agent_manager', manager),
        patch.object(followup_mod, 'finalize_followup_session', _noop_finalize),
    ):
        await _set_row(
            override_async_session,
            task_id,
            status=TaskStatus.QUEUED.value,
            wait_condition=_queue_write('token-a'),
        )
        # The launch parks before on_start; the stop fails the row.
        spawn = asyncio.create_task(_spawn(task_id, 'token-a'))
        await asyncio.wait_for(reached.wait(), timeout=5)
        await _set_row(
            override_async_session,
            task_id,
            status=TaskStatus.FAILED.value,
            error='stopped by user',
        )
        release.set()
        started = await asyncio.wait_for(spawn, timeout=5)
        assert not started

    row = await _row(override_async_session, task_id)
    assert row.status == TaskStatus.FAILED.value
    assert row.error == 'stopped by user'


async def test_plan_feedback_launch_that_dies_reverts_designing(
    admin_user, override_async_session
):
    """The plan-feedback path's DESIGNING is written by the router on
    the launch's behalf: a launch that dies before starting puts the
    row back to PLANNED — the feedback UI must not sit on a task that
    is never going to plan. (This is the tokenless-caller twin of the
    QUEUED case: the token cannot ride in wait_condition here, so the
    revert keys on the row still showing the router's write with
    nothing live for the task.)"""
    task_id = 'revert-race-task-1'
    now = datetime.now(UTC).isoformat()
    async with override_async_session() as db:
        owner = (await db.execute(select(User).limit(1))).scalars().first()
        db.add(
            Task(
                id=task_id,
                title='Planned change',
                status=TaskStatus.PLANNED.value,
                plan='## The plan\n1. Step',
                created_by=owner.id,
                created_at=now,
                updated_at=now,
            )
        )
        await db.commit()

    reached, release = asyncio.Event(), asyncio.Event()
    manager = _ScriptedManager([
        # The launch dies before it starts (no slot granted, a refused
        # spawn) — on_start never runs.
        (reached, release, False, False),
    ])

    with (
        patch.object(followup_mod, 'agent_manager', manager),
        patch.object(followup_mod, 'finalize_followup_session', _noop_finalize),
    ):
        # The plan-feedback router's write: PLANNED → DESIGNING.
        await _set_row(
            override_async_session, task_id, status=TaskStatus.DESIGNING.value
        )
        release.set()
        started = await followup_mod.spawn_followup_agent(
            task_id,
            None,
            prompt='change step two',
            system_extra='',
            mode='plan_then_execute',
            profile_id='default',
            auto_approve_plan=False,
            revert_status=TaskStatus.PLANNED,
            resume=False,
            revert_from=TaskStatus.DESIGNING,
        )
        assert not started

    assert (await _row(override_async_session, task_id)).status == (
        TaskStatus.PLANNED.value
    )
