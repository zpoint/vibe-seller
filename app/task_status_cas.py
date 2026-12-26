"""Compare-and-set task status writes.

Two coroutines that each READ a task's status, check the transition
in Python and WRITE the new one lose an update when they interleave:
both read ``pending``, both commit, and the later write wins whatever
it says. Observed: deleting a schedule failed its in-flight planner
(``pending`` → ``failed``) while the launcher's slot callback moved
the same row ``pending`` → ``designing``; ``designing`` landed last
and the deleted schedule's planner kept planning, holding an agent
slot (tests/workflow/test_wf_review_fix_b.py,
``TestDeleteScheduleStopsThePlanner``).

:func:`transition_if` makes the check and the write ONE statement —
``UPDATE … WHERE id = :id AND status IN (:from)`` — so whichever
writer lands second sees the status the first one wrote and either
applies its own legal transition from it or reports that it did not.

:func:`save_agent_plan` is the same rule for an agent session's plan
save (ExitPlanMode): a :func:`transition_if` from
:data:`~app.task_states.AGENT_PLAN_SOURCES`, so a late ExitPlanMode — a
schedule's planner calling it again after its plan was handed over, a
call in flight when the task was stopped — cannot reopen a task another
path already ended.
"""

from collections.abc import Iterable
from datetime import UTC, datetime
import json
import logging

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.task import Task
from app.task_states import (
    AGENT_PLAN_SOURCES,
    TaskStatus,
    assert_transition,
    can_transition,
)

logger = logging.getLogger(__name__)


async def transition_if(
    db: AsyncSession,
    task_id: str,
    from_statuses: Iterable[str],
    to_status: str,
    *,
    where: Iterable = (),
    **values,
) -> bool:
    """Move *task_id* to *to_status* only while its status is one of
    *from_statuses*; commit, and say whether the row moved.

    Every ``from → to`` pair must be a legal transition — asked for an
    illegal one, this raises instead of writing it. *where* adds
    conditions to the same statement (e.g. the row's
    ``wait_condition`` as the caller read it). *values* are further
    columns set in the same statement; ``updated_at`` is stamped unless
    given.
    """
    sources = [TaskStatus(s) for s in from_statuses]
    for source in sources:
        assert_transition(source, to_status)
    values.setdefault('updated_at', datetime.now(UTC).isoformat())
    result = await db.execute(
        update(Task)
        .where(Task.id == task_id, Task.status.in_(sources), *where)
        .values(status=to_status, **values)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return result.rowcount == 1


#: Every status a task can be FAILED from — what an abort may stop.
FAILABLE = frozenset(
    s for s in TaskStatus if can_transition(s, TaskStatus.FAILED)
)


def has_plan_text(plan: object) -> bool:
    """Whether *plan* is a plan someone could review: non-blank text."""
    return isinstance(plan, str) and bool(plan.strip())


async def save_agent_plan(
    db: AsyncSession,
    task_id: str,
    plan_text: str,
    *,
    waits_for_approval: bool,
    session_id: str | None = None,
) -> str | None:
    """Save an agent session's plan — only while the task is in
    :data:`~app.task_states.AGENT_PLAN_SOURCES`; commit, and return the
    task's status after the save (None: nothing was saved).

    ``planned`` means a person has a plan to review, so only a plan that
    *waits_for_approval* moves the task there. One accepted without a
    person (:func:`app.plan_states.plan_auto_accepted`) keeps the status:
    the hand-over or execution that follows makes the next move. A
    passing ``planned`` was read as the outcome — ``wait_task`` returned
    for a schedule's planner whose proposal had not landed yet.

    The status check and the write are ONE statement, so a hand-off or a
    stop that lands first always wins. The plan is appended to
    ``plan_history`` as the next version.

    A blank plan is never saved (False, nothing written): it would be
    put up for review with nothing to review, and approving it would
    leave nothing to run (``app/ai/empty_plan.py``).
    """
    if not has_plan_text(plan_text):
        logger.warning('Task %s: a blank plan was not saved', task_id[:8])
        return None
    task = await db.get(Task, task_id)
    if task is None:
        return None
    try:
        history = json.loads(task.plan_history or '[]')
    except (json.JSONDecodeError, TypeError):
        logger.warning('Malformed plan_history for task %s, resetting', task_id)
        history = []
    history.append({
        'version': len(history) + 1,
        'content': plan_text,
        'created_at': datetime.now(UTC).isoformat(),
    })
    values = {
        'plan': plan_text,
        'plan_history': json.dumps(history, ensure_ascii=False),
    }
    if session_id:
        values['session_id'] = session_id
    # A session that plans is live. If on_start has not moved the task
    # out of PENDING/QUEUED yet, take the legal step to DESIGNING first —
    # the same backstop the stream applies to its first message
    # (``app.ai.task_status_reconcile``). A finished task is untouched.
    await transition_if(
        db,
        task_id,
        (TaskStatus.PENDING, TaskStatus.QUEUED),
        TaskStatus.DESIGNING,
    )
    if waits_for_approval:
        moved = await transition_if(
            db, task_id, AGENT_PLAN_SOURCES, TaskStatus.PLANNED, **values
        )
        return TaskStatus.PLANNED if moved else None
    values['updated_at'] = datetime.now(UTC).isoformat()
    result = await db.execute(
        update(Task)
        .where(Task.id == task_id, Task.status.in_(AGENT_PLAN_SOURCES))
        .values(**values)
        .returning(Task.status)
        .execution_options(synchronize_session=False)
    )
    status = result.scalar_one_or_none()
    await db.commit()
    return status
