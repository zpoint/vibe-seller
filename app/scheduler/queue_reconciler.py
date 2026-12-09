"""Periodic reconciler for orphaned waiting-to-start tasks.

A task row that says it is waiting to start — QUEUED, or a scheduled
task still PENDING/PLANNED — is a promise that something in this
process will start it: a queue lane, a launcher coroutine, or a run
waiting on the agent-slot limiter (``app.task_owners`` lists them).
Any path that writes the row but never hands the task to one of those
holders leaves an orphan, and nothing ever starts it: freed agent
slots go to newer tasks, because the orphan is not waiting for one.
Only a restart recovered it — ``TaskQueueScheduler._recover_from_db``
re-queues every such row at boot.

Observed: a daily scheduled task sat ``queued`` for hours while
newer tasks took every slot that freed up, and started the instant
the server was restarted. One entry path is proven: waking a WAITING
task with no store (a message to a waiting task, the waiting
checker) wrote QUEUED but only submitted store tasks
to the queue. Fixing each entry path one at a time is how this class
keeps coming back, so this job closes it at the other end: every
minute it does for each orphan what a restart does for all of them,
and nothing else.

Scope, deliberately narrow:

- **QUEUED** — always a promise to run.
- **PENDING / PLANNED with a schedule** — a scheduled fire never parks
  a task for a person. An unscheduled PENDING task may be parked on
  purpose (``defer_start``: the client uploads attachments, then calls
  ``/start``), and an unscheduled PLANNED task waits for the user to
  press Run; neither is touched. A PENDING plan-only planner IS
  adopted (nothing parks a planner before it starts; the plan reaper
  leaves PENDING planners to this job), but a PLANNED one never is: it
  holds a written plan that only the plan reaper may turn into a
  proposal — re-queued, it would be EXECUTED.
- A row changed in the last ``_GRACE`` is skipped: every launch path
  writes the row first and hands the task over a moment later.
- A task with a live agent session is skipped — it is running.
"""

import asyncio
from datetime import UTC, datetime, timedelta
import logging

from sqlalchemy import and_, or_, select

from app import ads_notes_contract, task_owners
from app.ai.claude_backend_manager import agent_manager
from app.database import async_session
from app.knowledge_contract import L2_SCOPE
from app.models.task import Task
from app.scheduler.task_queue import task_queue_scheduler
from app.task_states import TaskStatus
from app.telemetry_via import unattributed

logger = logging.getLogger(__name__)

# How long a row must have been unchanged before it can be an orphan.
# Launch paths commit the status and then submit within the same
# request, so a minute is far past any legitimate hand-over.
_GRACE = timedelta(seconds=60)


def _has_live_session(task_id: str) -> bool:
    session = agent_manager.get_session(task_id)
    return bool(session is not None and session.running)


async def reconcile_orphaned_tasks() -> int:
    """Re-queue waiting-to-start tasks that nothing will start.

    Returns how many tasks were re-queued.
    """
    if not task_queue_scheduler.is_running:
        return 0
    cutoff_iso = (datetime.now(UTC) - _GRACE).isoformat()
    async with async_session() as db:
        rows = (
            await db.execute(
                select(Task.id, Task.store_id, Task.status)
                .where(
                    or_(
                        Task.status == TaskStatus.QUEUED,
                        and_(
                            Task.status.in_([
                                TaskStatus.PENDING,
                                TaskStatus.PLANNED,
                            ]),
                            Task.schedule_id.is_not(None),
                            Task.is_plan_only.is_not(True),
                        ),
                        and_(
                            Task.status == TaskStatus.PENDING,
                            Task.is_plan_only.is_(True),
                        ),
                    ),
                    Task.updated_at < cutoff_iso,
                )
                .order_by(Task.created_at)
            )
        ).all()

    adopted = 0
    async with async_session() as db:
        l2_tidy_id = await ads_notes_contract.tidy_task_id(db, L2_SCOPE)
    for task_id, store_id, status in rows:
        if task_id == l2_tidy_id:
            # The global tidy half of a retraction pair: PENDING is
            # deliberate — it must not run until the night's store
            # tasks are over (it reads every store's notes; a store
            # that still owes its pass would have its stale notes
            # promoted into knowledge/). The wait is owned HERE, not
            # in some in-memory waiter, so it survives a restart:
            # apply the rule, and adopt only when the wait is over.
            if not await _l2_tidy_wait_is_over(task_id):
                continue
        if task_owners.is_held(task_id) or _has_live_session(task_id):
            continue
        if await task_queue_scheduler.adopt_orphan(task_id, store_id):
            adopted += 1
            logger.warning(
                'Orphaned %s task %s had nothing to start it — re-queued '
                '(store=%s)',
                status,
                task_id,
                store_id,
            )
    return adopted


#: How long the global tidy half may wait for the night's store runs
#: before starting anyway — a store task parked on a user question
#: must not hold the night hostage; past the wait the tidy starts with
#: the same risk the nightly tidy always had. Measured from the row's
#: creation, so the deadline survives a restart.
L2_TIDY_WAIT_S = 6 * 3600


async def _l2_tidy_wait_is_over(task_id: str) -> bool:
    """The global tidy half's wait rule, restart-stable.

    True when every per-store task of its night (its batch) is
    terminal, or when the wait's deadline — the row's creation plus
    ``L2_TIDY_WAIT_S`` — has passed. A row without a batch has no
    store runs to wait for.
    """
    async with async_session() as db:
        row = await db.get(Task, task_id)
        if row is None:
            return False
        if row.batch_id is None:
            return True
        try:
            created = (
                datetime.fromisoformat(row.created_at)
                if row.created_at
                else None
            )
        except ValueError:
            created = None
        if created is not None and datetime.now(UTC) - created > timedelta(
            seconds=L2_TIDY_WAIT_S
        ):
            return True
        statuses = (
            (
                await db.execute(
                    select(Task.status).where(
                        Task.batch_id == row.batch_id,
                        Task.store_id.isnot(None),
                    )
                )
            )
            .scalars()
            .all()
        )
    return all(s in (TaskStatus.COMPLETED, TaskStatus.FAILED) for s in statuses)


async def adopt_once_released(
    task_id: str, store_id: str | None, timeout_s: float = 120.0
) -> bool:
    """Hand a QUEUED task to its lane the moment nothing holds it.

    For a run that queues its OWN next turn (a parent whose sub-tasks
    ended during its run): submitting from inside the run would launch
    the next turn beside it, so this waits for the run's holders to let
    go — the same check the periodic pass makes, without its grace and
    interval. Gives up quietly at *timeout_s*; the periodic pass is the
    backstop. Returns True when it handed the task over.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        async with async_session() as db:
            status = await db.scalar(
                select(Task.status).where(Task.id == task_id)
            )
        if status != TaskStatus.QUEUED:
            return False  # stopped, or something else started it
        if not (
            task_owners.is_held(task_id) or _has_live_session(task_id)
        ) and await task_queue_scheduler.adopt_orphan(task_id, store_id):
            logger.info('Queued turn of %s handed to its lane', task_id)
            return True
        await asyncio.sleep(0.5)
    return False


def register_queue_reconciler(scheduler) -> None:
    """Run the reconciler every minute, like the stall reaper.

    An orphan is back in its lane within ~2 min (``_GRACE`` + one
    interval) instead of waiting for a server restart.
    """
    scheduler.add_job(
        unattributed(reconcile_orphaned_tasks),
        'interval',
        minutes=1,
        id='queue_reconciler',
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    logger.info('Queue-reconciler job registered (every 1 min)')
