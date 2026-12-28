"""A parent task and its sub-tasks: waiting on them, and waking the
parent's agent once they have all ended.

THE CONTRACT: a parent's final answer is always written by its own
agent, never assembled by the server. See ``wake_if_children_done``.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
import json

from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.events.bus import event_bus
from app.models.task import Task
from app.subtask_results import children_snapshot
from app.task_states import TaskStatus, assert_transition

_TERMINAL = {TaskStatus.COMPLETED, TaskStatus.FAILED}

# Statuses of a parent's own run in which its end still decides what
# the sub-tasks mean for it (wait, summarise or complete).
_ACTIVE = (TaskStatus.RUNNING, TaskStatus.DESIGNING)


def _parsed_condition(raw: str | None) -> dict:
    try:
        cond = json.loads(raw or '{}')
    except (json.JSONDecodeError, TypeError):
        return {}
    return cond if isinstance(cond, dict) else {}


def _has_unfinished_child(task_id: str):
    """SQL predicate: a sub-task of *task_id* has not ended yet."""
    child = aliased(Task)
    return exists(
        select(child.id).where(
            child.parent_task_id == task_id,
            child.status.notin_(_TERMINAL),
        )
    )


async def _children(db: AsyncSession, task_id: str) -> list[Task]:
    """The sub-task rows as they are now, oldest first."""
    rows = await db.execute(
        select(Task)
        .where(Task.parent_task_id == task_id)
        .order_by(Task.created_at, Task.id)
        # A row this session has already read must not stay as it was.
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


async def complete_run(
    task: 'Task',
    task_id: str,
    db: AsyncSession,
    *,
    before_commit: Callable[[], Awaitable[None]] | None = None,
) -> None:
    """THE writer of ``completed`` for a run that succeeded — or, for a
    parent with sub-tasks it does not yet account for, of the wait.

    THE CONTRACT: a task never completes past a sub-task. Deciding and
    writing are separate steps, and a sub-task can be added, restart or
    end between them; its own side then sees a parent still busy and
    does nothing. So the completion opens its write transaction first
    and re-reads the sub-task rows inside it, where none can change
    until the commit; if they moved, decide again. One added after the
    commit finds a completed parent and reopens it.

    *before_commit* runs once this run is known to complete, before the
    status is visible; it must not write the database.
    """
    while True:
        accepted = await maybe_wait_for_children(task, task_id, db)
        if accepted is None:
            return
        if before_commit:
            await before_commit()
        # A write that changes nothing anyone reads: it takes SQLite's
        # write lock, and re-checks that the run is still this one's.
        held = await db.execute(
            update(Task)
            .where(Task.id == task_id, Task.status.in_(_ACTIVE))
            .values(status=Task.status)
            .execution_options(synchronize_session=False)
        )
        if held.rowcount != 1:
            await db.commit()
            return
        if children_snapshot(await _children(db, task_id)) == accepted:
            break
        await db.commit()

    assert_transition(task.status, TaskStatus.COMPLETED)
    task.wait_condition = None
    task.status = TaskStatus.COMPLETED
    task.completed_at = datetime.now(UTC).isoformat()
    task.updated_at = datetime.now(UTC).isoformat()
    await db.commit()
    await event_bus.emit(
        'task_update',
        {'task_id': task_id, 'status': TaskStatus.COMPLETED},
    )


async def maybe_wait_for_children(
    task: 'Task',
    task_id: str,
    db: AsyncSession,
) -> str | None:
    """Decide, against the current sub-task rows, what the end of this
    run means for a parent task (status RUNNING/DESIGNING).

    * A sub-task has not ended yet: move to WAITING (children); the
      last sub-task to end wakes the parent.
    * Every sub-task has ended and their outcomes have NOT been handed
      to this parent's agent: queue the summary turn (WAITING → QUEUED
      with the children wake condition).
    * Every sub-task has ended and the agent was already handed these
      exact outcomes (this run is the summary turn, or a follow-up on
      a parent that already summarised them): the run may complete.
    * No sub-tasks at all: the run may complete.

    Returns None when the run must not complete, else the fingerprint
    of the sub-task rows that allowed it (:func:`complete_run`).

    Each transition is ONE conditional UPDATE whose WHERE clause reads
    the sub-task rows, and every loop re-reads fresh DB state: a
    sub-task ending while the run is finishing either makes the wait
    update match (the child is still unfinished) or the summary check
    (it ended with an outcome the agent was not handed). There is no
    separate "ended while busy" flag a second writer has to set, so no
    ordering between the child's end and this decision can lose it.
    """
    while True:
        # 1. A sub-task is still unfinished → wait for it. The child
        #    state is part of the UPDATE, so if the last child ends
        #    just before this statement it matches nothing and the
        #    decision falls through to the check below.
        moved = await db.execute(
            update(Task)
            .where(
                Task.id == task_id,
                Task.status.in_(_ACTIVE),
                _has_unfinished_child(task_id),
            )
            .values(
                status=TaskStatus.WAITING,
                wait_condition=json.dumps({'strategy': 'children'}),
                updated_at=datetime.now(UTC).isoformat(),
            )
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        if moved.rowcount == 1:
            await event_bus.emit(
                'task_update',
                {'task_id': task_id, 'status': TaskStatus.WAITING},
            )
            return None

        status, seen = (
            await db.execute(
                select(Task.status, Task.children_snapshot).where(
                    Task.id == task_id
                )
            )
        ).one_or_none() or (None, None)
        if status not in _ACTIVE:
            # Stopped, or another writer owns the row now.
            return None

        kids = await _children(db, task_id)
        if not kids:
            return children_snapshot(kids)
        if any(k.status not in _TERMINAL for k in kids):
            continue  # a sub-task appeared or restarted meanwhile

        current = children_snapshot(kids)
        delivered = _parsed_condition(task.wait_condition).get(
            'children_delivered'
        )
        if current in (seen, delivered):
            if current != seen:
                # This run handed the agent these outcomes; remember
                # them so a later follow-up does not summarise again.
                # The caller's completion commit persists it.
                task.children_snapshot = current
            return current

        # 2. Every sub-task ended and the agent has not seen these
        #    outcomes: queue the summary turn, but do not hand it to
        #    the queue here — this run's own launcher still holds the
        #    task, and a second launch now would run beside it. It is
        #    handed over the moment nothing holds it.
        assert_transition(status, TaskStatus.WAITING)
        assert_transition(TaskStatus.WAITING, TaskStatus.QUEUED)
        queued = await db.execute(
            update(Task)
            .where(
                Task.id == task_id,
                Task.status.in_(_ACTIVE),
                ~_has_unfinished_child(task_id),
            )
            .values(
                status=TaskStatus.QUEUED,
                wait_condition=json.dumps(children_wake_condition()),
                updated_at=datetime.now(UTC).isoformat(),
            )
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        if queued.rowcount != 1:
            continue  # the row or a sub-task moved; decide again

        await event_bus.emit(
            'task_update',
            {'task_id': task_id, 'status': TaskStatus.QUEUED},
        )
        # Imported here: the reconciler's queue module imports this one.
        from app.scheduler.queue_reconciler import (  # noqa: PLC0415
            adopt_once_released,
        )

        handoff = asyncio.create_task(
            adopt_once_released(task_id, task.store_id)
        )
        _HANDOFFS.add(handoff)
        handoff.add_done_callback(_HANDOFFS.discard)
        return None


# Hand-offs in flight (a bare create_task may be garbage-collected).
_HANDOFFS: set[asyncio.Task] = set()


def children_wake_condition() -> dict:
    """The ``wait_condition`` of a parent woken to summarise its
    sub-tasks. ``woken_at`` routes the dispatcher to the woken-task
    executor; ``woken_by`` tells that executor to hand the agent its
    sub-tasks' results."""
    return {
        'strategy': 'children',
        'reason': 'waiting for its sub-tasks to finish',
        'woken_by': 'children',
        'woken_at': datetime.now(UTC).isoformat(),
    }


async def check_parent_completion(
    task: 'Task',
    db: AsyncSession,
) -> None:
    """A sub-task ended: let its parent know (``wake_if_children_done``)."""
    if task.parent_task_id:
        parent = await db.get(Task, task.parent_task_id)
        await wake_if_children_done(parent, db)


async def wake_if_children_done(parent, db: AsyncSession) -> None:
    """Once every sub-task of *parent* has ended, its agent writes the
    answer from their results.

    THE CONTRACT: a parent's final answer is always written by its own
    agent, never assembled by the server. A parent WAITING on its
    children is woken (``wake_for_children``) with every sub-task's
    outcome. A parent still busy with a run needs nothing here: that
    run's end decides from the sub-task rows themselves
    (``maybe_wait_for_children`` compares their outcomes with what the
    agent was handed), so whichever of the child's end and the parent's
    run end commits second still sees the whole picture.

    Called after each child's run AND by the waiting checker
    (``app/scheduler/waiting.py``), so a child ended by a path that
    skipped the first cannot strand it.
    """
    if not parent:
        return
    result = await db.execute(
        select(Task).where(Task.parent_task_id == parent.id)
    )
    siblings = list(result.scalars().all())
    if not siblings or not all(k.status in _TERMINAL for k in siblings):
        return
    # Fresh read: the caller holds the parent row from an earlier read.
    status, wait_condition = (
        await db.execute(
            select(Task.status, Task.wait_condition).where(Task.id == parent.id)
        )
    ).one_or_none() or (None, None)
    if status != TaskStatus.WAITING:
        return
    if _parsed_condition(wait_condition).get('strategy') != 'children':
        return
    # Imported here: the waiting checker imports this module.
    from app.scheduler.waiting import wake_for_children  # noqa: PLC0415

    await wake_for_children(parent)


async def remember_children_summary(
    db: AsyncSession,
    task: 'Task',
) -> None:
    """A parent already COMPLETED is past its summary: before a user
    turn reopens it (follow-up or retry), record its sub-tasks'
    outcomes as delivered when no snapshot was stored.

    A parent completed before ``children_snapshot`` existed carries
    NULL; the reopened run's end would read that as outcomes its agent
    was never handed and answer with a second summary turn instead of
    its own. Only a COMPLETED parent with every sub-task terminal is
    stamped — a task still waiting on a sub-task keeps NULL so the
    summary it is owed runs.
    """
    if task.status != TaskStatus.COMPLETED or task.children_snapshot:
        return
    kids = list(
        (await db.execute(select(Task).where(Task.parent_task_id == task.id)))
        .scalars()
        .all()
    )
    if not kids or any(k.status not in _TERMINAL for k in kids):
        return
    task.children_snapshot = children_snapshot(kids)


async def reopen_parent_if_child_active(
    task: 'Task',
    db: AsyncSession,
) -> None:
    """If a child leaves terminal state, revert parent to WAITING.

    When a completed/failed child gets a follow-up message and
    re-enters RUNNING, the parent (which auto-completed) must
    go back to WAITING until the child finishes again.

    The parent's current status is read from the database, not the
    session's copy of it: a request that creates a child has already
    loaded the parent (``validate_parent_task``), and with
    ``expire_on_commit=False`` that instance stays cached after the
    child's commit — showing the parent as it was when the request
    began, a parent that has completed since included.
    """
    if not task.parent_task_id:
        return
    parent = await db.get(Task, task.parent_task_id, populate_existing=True)
    if not parent or parent.status != TaskStatus.COMPLETED:
        return
    # Only revert if parent was auto-completed by children strategy
    # (indicated by parent having children at all)
    result = await db.execute(
        select(Task)
        .where(Task.parent_task_id == task.parent_task_id)
        .execution_options(populate_existing=True)
    )
    kids = list(result.scalars().all())
    if not kids:
        return
    # At least one child is non-terminal → revert parent
    if any(k.status not in _TERMINAL for k in kids):
        assert_transition(parent.status, TaskStatus.WAITING)
        parent.status = TaskStatus.WAITING
        parent.wait_condition = json.dumps({'strategy': 'children'})
        parent.completed_at = None
        parent.updated_at = datetime.now(UTC).isoformat()
        await db.commit()
        await event_bus.emit(
            'task_update',
            {'task_id': parent.id, 'status': TaskStatus.WAITING},
        )
