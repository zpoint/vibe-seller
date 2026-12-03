"""A parent task and its sub-tasks: waiting on them, and waking the
parent's agent once they have all ended.

THE CONTRACT: a parent's final answer is always written by its own
agent, never assembled by the server. See ``wake_if_children_done``.
"""

import asyncio
from datetime import UTC, datetime
import json

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.bus import event_bus
from app.models.task import Task
from app.task_states import TaskStatus, assert_transition

_TERMINAL = {TaskStatus.COMPLETED, TaskStatus.FAILED}


async def maybe_wait_for_children(
    task: 'Task',
    task_id: str,
    db: AsyncSession,
) -> bool:
    """If task has pending children, transition to WAITING.

    Returns True if the task was moved to WAITING (caller should
    ``return`` instead of completing).  Returns False if there
    are no children or all children are already terminal.
    """
    result = await db.execute(
        select(Task).where(Task.parent_task_id == task_id)
    )
    kids = list(result.scalars().all())
    if not kids:
        return False

    pending = [k for k in kids if k.status not in _TERMINAL]
    if pending:
        task.wait_condition = json.dumps({'strategy': 'children'})
        assert_transition(task.status, TaskStatus.WAITING)
        task.status = TaskStatus.WAITING
        task.updated_at = datetime.now(UTC).isoformat()
        await db.commit()
        await event_bus.emit(
            'task_update',
            {'task_id': task_id, 'status': TaskStatus.WAITING},
        )
        return True
    if not task.children_unreported:
        return False
    # Every sub-task ended while this run was still going, so the agent
    # never saw their results. Queue the summary turn, but do not hand
    # it to the queue here: this run's own launcher still holds the
    # task, and a second launch now would run beside it. It is handed
    # over the moment nothing holds it.
    assert_transition(task.status, TaskStatus.WAITING)
    assert_transition(TaskStatus.WAITING, TaskStatus.QUEUED)
    task.wait_condition = json.dumps(children_wake_condition())
    task.children_unreported = False
    task.status = TaskStatus.QUEUED
    task.updated_at = datetime.now(UTC).isoformat()
    await db.commit()
    await event_bus.emit(
        'task_update',
        {'task_id': task_id, 'status': TaskStatus.QUEUED},
    )
    # Imported here: the reconciler's queue module imports this one.
    from app.scheduler.queue_reconciler import (  # noqa: PLC0415
        adopt_once_released,
    )

    handoff = asyncio.create_task(adopt_once_released(task_id, task.store_id))
    _HANDOFFS.add(handoff)
    handoff.add_done_callback(_HANDOFFS.discard)
    return True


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


# A parent in one of these is busy (or about to be): a sub-task ending
# now is recorded for the end of that run instead of waking it.
_PARENT_BUSY = {
    TaskStatus.PENDING,
    TaskStatus.QUEUED,
    TaskStatus.DESIGNING,
    TaskStatus.PLANNED,
    TaskStatus.RUNNING,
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
    outcome. A parent still busy with a run is flagged
    (``children_unreported``), and that run's end queues the summary
    turn (``maybe_wait_for_children``). Called after each child's run
    AND by the waiting checker (``app/scheduler/waiting.py``), so a
    child ended by a path that skipped the first cannot strand it.
    """
    if not parent:
        return
    result = await db.execute(
        select(Task).where(Task.parent_task_id == parent.id)
    )
    siblings = list(result.scalars().all())
    if not siblings or not all(k.status in _TERMINAL for k in siblings):
        return
    try:
        cond = json.loads(parent.wait_condition or '{}')
    except (json.JSONDecodeError, TypeError):
        cond = {}
    if not isinstance(cond, dict):
        cond = {}
    if parent.status == TaskStatus.WAITING:
        if cond.get('strategy') == 'children':
            # Imported here: the waiting checker imports this module.
            from app.scheduler.waiting import (  # noqa: PLC0415
                wake_for_children,
            )

            await wake_for_children(parent)
        return
    if parent.status == TaskStatus.QUEUED and cond.get('woken_by') == (
        'children'
    ):
        return  # its summary turn is already on the way
    if parent.status in _PARENT_BUSY:
        await db.execute(
            update(Task)
            .where(Task.id == parent.id, Task.status.in_(_PARENT_BUSY))
            .values(children_unreported=True)
            .execution_options(synchronize_session=False)
        )
        await db.commit()


async def reopen_parent_if_child_active(
    task: 'Task',
    db: AsyncSession,
) -> None:
    """If a child leaves terminal state, revert parent to WAITING.

    When a completed/failed child gets a follow-up message and
    re-enters RUNNING, the parent (which auto-completed) must
    go back to WAITING until the child finishes again.
    """
    if not task.parent_task_id:
        return
    parent = await db.get(Task, task.parent_task_id)
    if not parent or parent.status != TaskStatus.COMPLETED:
        return
    # Only revert if parent was auto-completed by children strategy
    # (indicated by parent having children at all)
    result = await db.execute(
        select(Task).where(Task.parent_task_id == task.parent_task_id)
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
