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

:func:`save_plan_if_planning` is the same rule for an agent's plan save
(ExitPlanMode): it never lands on a finished task, so a late
ExitPlanMode — e.g. a schedule's planner calling it again after its plan
was handed over — cannot reopen a task another path already ended.
"""

from collections.abc import Iterable
from datetime import UTC, datetime
import json
import logging

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.task import Task
from app.task_states import TaskStatus, assert_transition, can_transition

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

#: A finished task: an agent's plan save never lands on one. Only an
#: explicit user action (retry, follow-up) reopens a finished task, and
#: it moves the status itself BEFORE it starts the new session — so an
#: ExitPlanMode that finds the task here is a late call from a session
#: whose task already ended: a schedule's planner whose plan was handed
#: to the schedule (COMPLETED), or a task that was stopped or replaced
#: (FAILED).
FINISHED = frozenset({TaskStatus.COMPLETED, TaskStatus.FAILED})


async def save_plan_if_planning(
    db: AsyncSession,
    task_id: str,
    plan_text: str,
    *,
    session_id: str | None = None,
) -> bool:
    """Save an agent's plan and move the task to ``planned`` — unless the
    task is :data:`FINISHED`; commit, and say whether it landed.

    The status check and the write are ONE statement, so a hand-off or a
    stop that lands first always wins. The plan is appended to
    ``plan_history`` as the next version.
    """
    task = await db.get(Task, task_id)
    if task is None or task.status in FINISHED:
        return False
    try:
        history = json.loads(task.plan_history or '[]')
    except (json.JSONDecodeError, TypeError):
        logger.warning('Malformed plan_history for task %s, resetting', task_id)
        history = []
    now = datetime.now(UTC).isoformat()
    history.append({
        'version': len(history) + 1,
        'content': plan_text,
        'created_at': now,
    })
    values = {
        'plan': plan_text,
        'plan_history': json.dumps(history, ensure_ascii=False),
        'status': TaskStatus.PLANNED,
        'updated_at': now,
    }
    if session_id:
        values['session_id'] = session_id
    result = await db.execute(
        update(Task)
        .where(Task.id == task_id, Task.status.not_in(FINISHED))
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return result.rowcount == 1
