"""Follow-up agent spawn helper (off the request path).

Extracted from ``routers/tasks_conversation.py`` (which owns the HTTP
handlers and the fresh-session context-rot guard) so the router stays
within the module line cap. Sibling of ``task_runner_auto`` /
``task_runner_exec`` — this is the lifecycle piece for user-initiated
follow-up turns.
"""

import asyncio
from datetime import UTC, datetime
import json
import logging
from uuid import uuid4

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.claude_backend_manager import agent_manager
from app.ai.turn_hold_budget import reset_ledger
from app.database import async_session
from app.events.bus import event_bus
from app.models.store import Store
from app.models.task import Task
from app.task_children import (
    remember_children_summary,
    reopen_parent_if_child_active,
)
from app.task_runner_auto import finalize_followup_session
from app.task_states import TaskStatus
from app.task_status_cas import assert_transition, transition_if

logger = logging.getLogger(__name__)


async def requeue_for_followup(
    db: AsyncSession, task: Task, content: str
) -> str:
    """Requeue a terminal task for one follow-up turn; returns the
    launch token naming THIS message's spawn.

    The token rides in the row's ``wait_condition``: the spawn's
    on_start only takes over the QUEUED row carrying it, and its
    failure revert only undoes writes carrying it — so a launch
    stopped mid-flight cannot clobber the QUEUED a newer message
    writes, and a newer message cannot inherit a stopped launch's
    revert. Emits the task_update and reopens the parent, exactly as
    the router's inline block always did.
    """
    launch_token = uuid4().hex
    # A parent that was already completed is past its summary; a row
    # from before the snapshot column has NULL, which its reopened
    # run's end would otherwise read as unreported sub-tasks.
    await remember_children_summary(db, task)
    assert_transition(task.status, TaskStatus.QUEUED)
    task.status = TaskStatus.QUEUED
    task.wait_condition = json.dumps({
        'woken_by': 'user',
        'woken_at': datetime.now(UTC).isoformat(),
        'trigger_data': content,
        'launch_token': launch_token,
    })
    task.updated_at = datetime.now(UTC).isoformat()
    await db.commit()
    await event_bus.emit(
        'task_update', {'task_id': task.id, 'status': task.status}
    )
    # If this child was resumed, revert parent to WAITING
    await reopen_parent_if_child_active(task, db)
    return launch_token


async def spawn_followup_agent(
    task_id: str,
    store: Store | None,
    *,
    prompt: str,
    system_extra: str,
    mode: str,
    profile_id: str,
    auto_approve_plan: bool,
    revert_status: TaskStatus,
    revert_error: str | None = None,
    revert_error_category: str | None = None,
    resume: bool = True,
    start_as: TaskStatus | None = None,
    launch_token: str | None = None,
    revert_from: TaskStatus | None = None,
):
    """Run agent_manager.run() off the request path.

    The HTTP handler can't await the run because acquiring the
    agent-concurrency semaphore can take seconds-to-minutes under
    load (catalog-sync fanout, parallel e2e workers). Awaiting it
    inline blocks the response past the client's read timeout.

    With ``start_as``, the task waits QUEUED for its agent slot and
    moves to ``start_as`` only once it has one (compare-and-set: a stop
    that landed meanwhile wins), dropping the queued-message wake the
    router left for a restart.

    ``launch_token`` is the identity of THIS launch's row writes. The
    router commits the QUEUED (with the token in its ``wait_condition``)
    on this launch's behalf; ``on_start`` only takes over a QUEUED row
    carrying the same token, and the failure revert only undoes writes
    carrying it. A newer message's requeue (a different token) and a
    stop's FAILED are other writers' and always stand.

    ``revert_from`` is for the callers whose router writes the row
    state directly (the plan-feedback path's DESIGNING): the state
    written on this launch's behalf, undone by the revert only while
    the row still shows it and nothing is live for the task. Callers
    whose router writes nothing on the launch's behalf (the
    non-terminal follow-up) pass neither — there is nothing to undo.

    On success, schedules ``finalize_followup_session`` so the
    session still transitions out of RUNNING/DESIGNING when it
    ends. On failure (started=False or exception), reverts the row
    back to its prior terminal state via a fresh DB session so the
    UI doesn't get stuck mid-transition.
    """
    # A new turn — the turn hold's budget starts over here and
    # nowhere else. See reset_ledger.
    reset_ledger(task_id)
    started = False

    async def _on_start() -> bool:
        extra = (
            {'started_at': datetime.now(UTC).isoformat()}
            if start_as == TaskStatus.RUNNING
            else {}
        )
        # Only the QUEUED the router wrote FOR THIS LAUNCH. The token
        # rides in the row's wait_condition; a newer message's requeue
        # carries a different one and is not ours to take over (the
        # check is part of the same UPDATE, so it is atomic).
        where = ()
        if launch_token is not None:
            where = (
                func.json_extract(Task.wait_condition, '$.launch_token')
                == launch_token,
            )
        async with async_session() as db:
            moved = await transition_if(
                db,
                task_id,
                (TaskStatus.QUEUED,),
                start_as,
                wait_condition=None,
                where=where,
                **extra,
            )
        if moved:
            await event_bus.emit(
                'task_update', {'task_id': task_id, 'status': start_as}
            )
        return moved

    try:
        started = await agent_manager.run(
            task_id,
            prompt,
            system_extra=system_extra,
            mode=mode,
            profile_id=profile_id,
            resume=resume,
            auto_approve_plan=auto_approve_plan,
            store_slug=(store.slug if store else None),
            # The conversation router already persisted the user's
            # message before spawning us — persisting the prompt
            # again in AgentSession.start() duplicated every
            # follow-up message (fresh-session and dead-session
            # resume paths both start with empty message_history).
            persist_prompt=False,
            on_start=_on_start if start_as else None,
        )
    except Exception:
        logger.exception(
            'Background follow-up agent run failed for task %s', task_id
        )
    if started:
        asyncio.create_task(finalize_followup_session(task_id, store))
        return
    # Revert — but only row writes carrying THIS launch's identity.
    # The row is shared: a stop writes FAILED over a stopped launch,
    # and the NEXT message's router writes QUEUED (a different token)
    # for its own spawn. The old guard ("the row is in
    # QUEUED/RUNNING/DESIGNING") matched states this launch never
    # wrote: a stopped launch's revert clobbered the QUEUED a continue
    # had just committed, the continue's compare-and-set then failed,
    # and the user's message was lost with the task left terminal
    # (observed live, e2e test_stop_mid_turn_then_continue).
    # A newer launch already in flight owns the row now — hands off.
    if agent_manager.is_launching(task_id):
        logger.info(
            'Follow-up for task %s gave up while a newer launch has '
            'the task; the row is left to it',
            task_id[:8],
        )
        return
    async with async_session() as db2:
        task_obj = await db2.get(Task, task_id)
        if task_obj is None:
            return
        if (
            launch_token is not None
            and task_obj.status == TaskStatus.QUEUED.value
        ):
            condition = _condition(task_obj.wait_condition)
            if condition.get('launch_token') != launch_token:
                # A newer message's requeue — not this launch's write.
                logger.info(
                    'Follow-up for task %s gave up; the queued row '
                    'belongs to a newer message and is left to it',
                    task_id[:8],
                )
                return
            # The router's QUEUED for THIS launch, and the launch died
            # before its on_start (no slot granted, a refused spawn).
            # Undo it: drop the wake and restore the terminal state —
            # otherwise the UI shows a task waiting for nothing.
            task_obj.wait_condition = None
            task_obj.status = revert_status.value
            if revert_error is not None or revert_error_category is not None:
                task_obj.error = revert_error
                task_obj.error_category = revert_error_category
            task_obj.updated_at = datetime.now(UTC).isoformat()
            await db2.commit()
        elif start_as is not None and task_obj.status == start_as.value:
            # This launch's on_start wrote it, and nothing newer has
            # since (the is_launching gate above; a stop's FAILED does
            # not match). Undo the transition.
            task_obj.status = revert_status.value
            if revert_error is not None or revert_error_category is not None:
                task_obj.error = revert_error
                task_obj.error_category = revert_error_category
            task_obj.updated_at = datetime.now(UTC).isoformat()
            await db2.commit()
        elif (
            revert_from is not None
            and task_obj.status == revert_from.value
            and not agent_manager.is_running(task_id)
        ):
            # The router wrote revert_from on this launch's behalf
            # (the plan-feedback path's DESIGNING). Undo it only while
            # the row still shows it and nothing is live for the task:
            # a newer message's write with its launch in flight (the
            # is_launching gate) or its session running is not ours to
            # take back. The token cannot ride in wait_condition here
            # — the turn-end path would read it as a wake condition
            # and park a finished re-plan as WAITING.
            task_obj.status = revert_status.value
            if revert_error is not None or revert_error_category is not None:
                task_obj.error = revert_error
                task_obj.error_category = revert_error_category
            task_obj.updated_at = datetime.now(UTC).isoformat()
            await db2.commit()
        else:
            # Anything else — a stop's FAILED, or a state another
            # writer owns — stands.
            logger.info(
                'Follow-up for task %s gave up; the row (status=%s) is '
                'left to its latest writer',
                task_id[:8],
                task_obj.status,
            )
            return
    await event_bus.emit(
        'task_update',
        {'task_id': task_id, 'status': revert_status.value},
    )


def _condition(raw: str | None) -> dict:
    """A wait_condition's JSON, tolerantly ({}) — a diagnostic-grade
    parse whose failure only means "no token present"."""
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}
