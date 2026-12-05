"""Follow-up agent spawn helper (off the request path).

Extracted from ``routers/tasks_conversation.py`` (which owns the HTTP
handlers and the fresh-session context-rot guard) so the router stays
within the module line cap. Sibling of ``task_runner_auto`` /
``task_runner_exec`` — this is the lifecycle piece for user-initiated
follow-up turns.
"""

import asyncio
from datetime import UTC, datetime
import logging

from app.ai.claude_backend_manager import agent_manager
from app.ai.turn_hold_budget import reset_ledger
from app.database import async_session
from app.events.bus import event_bus
from app.models.store import Store
from app.models.task import Task
from app.task_runner_auto import finalize_followup_session
from app.task_states import TaskStatus
from app.task_status_cas import transition_if

logger = logging.getLogger(__name__)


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

    On success, schedules ``finalize_followup_session`` so the
    session still transitions out of RUNNING/DESIGNING when it
    ends. On failure (started=False or exception), reverts the
    task back to its prior terminal state via a fresh DB session
    so the UI doesn't get stuck mid-transition.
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
        async with async_session() as db:
            moved = await transition_if(
                db,
                task_id,
                (TaskStatus.QUEUED,),
                start_as,
                wait_condition=None,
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
    # Revert to prior terminal state — the request handler already
    # committed RUNNING/DESIGNING and emitted task_update; we need
    # to roll that back so the UI doesn't sit on a phantom phase.
    async with async_session() as db2:
        task_obj = await db2.get(Task, task_id)
        # Only what this launch wrote is undone: a stop that failed the
        # row while it waited for a slot stands.
        if task_obj is None or task_obj.status not in (
            TaskStatus.QUEUED,
            TaskStatus.RUNNING,
            TaskStatus.DESIGNING,
        ):
            return
        if task_obj.status == TaskStatus.QUEUED:
            task_obj.wait_condition = None
        task_obj.status = revert_status.value
        if revert_error is not None or revert_error_category is not None:
            task_obj.error = revert_error
            task_obj.error_category = revert_error_category
        task_obj.updated_at = datetime.now(UTC).isoformat()
        await db2.commit()
    await event_bus.emit(
        'task_update',
        {'task_id': task_id, 'status': revert_status.value},
    )
