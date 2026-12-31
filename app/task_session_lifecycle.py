"""Shared agent-session lifecycle helpers.

Used by every task orchestrator (`auto_run_task`,
`execute_planned_task`, `execute_woken_task`,
`finalize_followup_session`) to wait for a session to end and
transparently retry-without-resume when Claude Code rejects a stale
``--resume`` session_id.

Single owner per task: by living in the orchestrator's coroutine
(not in `claude_backend_manager`), the wait + retry + finalize
sequence runs sequentially in one coroutine, eliminating the race
where the manager's hidden retry could either miss a finalize or
let the orchestrator finalize on prior-run residue.
"""

import asyncio
from datetime import UTC, datetime
import logging

from sqlalchemy import select

from app.ai.claude_backend_manager import agent_manager
from app.ai.model_switch import resume_failed as _is_resume_failure
from app.database import async_session
from app.events.bus import event_bus
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.task_chat_context import build_chat_context
from app.task_states import TaskStatus, assert_transition

logger = logging.getLogger(__name__)


async def _wait_for_session_end(task_id: str, my_session) -> bool:
    """Block until `my_session` finishes (or is superseded).

    Event-driven — does not poll `is_running()` or sleep on a timer.
    Waits on two `asyncio.Event`s on the session object:

    * ``done`` — idempotent end-of-session signal. Typically set
      from `_stream_output`'s ``finally`` (real backend) or
      `_do_work`'s ``finally`` (FakeAgent), with defensive fallback
      sets in both backends' ``stop()`` paths. Multiple sets are
      safe — waiters only observe the first.
    * ``plan_saved_event`` — interactive plan mode only; set when
      the agent commits a plan and is waiting for user approval.
      Breaking out here hands ownership to ``execute_planned_task``
      while the session stays alive.

    The previous 1-second polling loop exposed a race under load:
    a waiter could break via the ``is_running()`` path (without
    flagging ``session_replaced``) between the subprocess dying and
    a retry registering a fresh session under the same ``task_id``,
    then fall through and clobber the retry's state.  Collapsing to
    a single event signal eliminates that window — the waiter wakes
    the instant ``done`` fires, and the supersession check below
    uses the registry state at that exact moment.

    No time-based backstop: ``_stream_output``'s ``finally`` is a
    Python language guarantee, and ``AgentSession.stop()`` bounds
    subprocess-exit latency via its own signal escalation
    (``INTERRUPT_TIMEOUT`` → ``SIGINT`` → ``SIGTERM`` → ``kill`` →
    ``DRAIN_TIMEOUT``, on the order of seconds).  A hard cap would
    falsely truncate legitimate long-running sessions (multi-hour
    catalog syncs / browser flows) while providing no real
    recovery — a returned-False here just causes the caller to bail
    without finalizing, leaving the task in RUNNING until server
    restart.  ``app/scheduler/task_queue.py::_recover_from_db`` IS
    the absolute backstop: it marks any RUNNING/DESIGNING task
    FAILED on startup with ``error_category='server_restart'``.

    Returns True if the caller should proceed to finalize the task,
    False if the session was replaced (meaning a newer pipeline owns
    the task) or already absent.
    """
    if my_session is None:
        return False

    done: asyncio.Event | None = getattr(my_session, 'done', None)
    plan_saved: asyncio.Event | None = getattr(
        my_session, 'plan_saved_event', None
    )

    waiters: list[asyncio.Task] = []
    done_waiter: asyncio.Task | None = None
    if done is not None:
        done_waiter = asyncio.create_task(done.wait())
        waiters.append(done_waiter)
    # A parked plan is a stopping point; an auto-approved session runs
    # straight through, so for it only the session end counts. The
    # mode is read when the plan is saved, not when this wait starts:
    # the user can switch Auto/Review while the session runs
    # (``set_auto_approve_plan``), and a waiter that decided at start
    # would miss a plan that now waits, leaving two owners once the
    # user confirms it.
    if plan_saved is not None:
        waiters.append(asyncio.create_task(plan_saved.wait()))

    if waiters:
        try:
            while True:
                finished, _ = await asyncio.wait(
                    waiters, return_when=asyncio.FIRST_COMPLETED
                )
                if done_waiter is None or done_waiter in finished:
                    break
                if not getattr(my_session, 'auto_approve_plan', False):
                    break
                # Saved but auto-approved: not parked. Wait for the end.
                waiters = [done_waiter]
        finally:
            for w in waiters:
                if not w.done():
                    w.cancel()
            # Drain cancellations so pending-task warnings don't fire.
            # Narrow the suppressed types: CancelledError is expected
            # from the cancel() above; anything else is a real bug in
            # the awaited coroutine and should be logged loudly rather
            # than silently lost.
            for w in waiters:
                try:
                    await w
                except asyncio.CancelledError:
                    pass
                except Exception:
                    logger.exception(
                        'Unexpected error draining session-wait task for %s',
                        task_id,
                    )

    # A retry / server-restart may have registered a new session
    # under this task_id while we were parked on the event.  The
    # real backend doesn't pop on natural exit, so `cur is my_session`
    # remains True in that case — only a true supersession flips it.
    return agent_manager.get_session(task_id) is my_session


async def _give_conversation(db, task: Task, session) -> None:
    """Put the task's conversation into the prompt the retry inherits.

    A follow-up is launched for ``--resume`` with no transcript of its
    own (the CLI session holds it), so without this the new session knew
    only the last message. A launch that brought ``message_history``
    already carries it. In the prompt, not the system prompt: the new
    session's transcript keeps it for the next ``--resume``.
    """
    if getattr(session, 'message_history', None):
        return
    current = await db.scalar(
        select(TaskMessage.id)
        .where(TaskMessage.task_id == task.id, TaskMessage.role == 'user')
        .order_by(TaskMessage.seq.desc())
        .limit(1)
    )
    context = await build_chat_context(
        task,
        db,
        exclude_message_id=current or '',
        is_plan_feedback=(
            session.mode == 'plan_then_execute' and bool(task.plan)
        ),
        has_resumable_session=False,
    )
    if context:
        session.prompt = f'{context.strip()}\n\n---\n\n{session.prompt}'


async def _keep_resumable(task_id: str, resumed, retry) -> None:
    """The retry failed before the model said anything: the session
    worth resuming next time (on a model that works) is still the one
    that holds the whole conversation."""
    if not getattr(retry, '_is_error_result', False) or getattr(
        retry, 'model_answered', True
    ):
        return
    resumed_id = resumed.resume_session_id
    failed_id = retry.session_id
    # The run's end persists the session's id once more: same answer.
    retry.session_id = resumed_id
    async with async_session() as db:
        task = await db.get(Task, task_id)
        if task and task.session_id in (None, failed_id):
            task.session_id = resumed_id
            await db.commit()


async def _maybe_retry_without_resume(task_id: str, my_session):
    """If ``my_session`` ended as a resume failure, clear stale
    task state and start a fresh attempt (no ``--resume``). Owned
    by the orchestrator so it runs in the same coroutine as the
    finalizer — eliminating the race where the manager's hidden
    retry started a second session while the orchestrator
    finalized based on prior-run residue.

    Returns the new session (orchestrator should re-await it) or
    ``None`` if no retry was performed.
    """
    # Diagnostic: log the input state every call so we can see why
    # _is_resume_failure returns False on a real failed-resume case.
    logger.info(
        'RETRY_CHECK task=%s session=%s rc=%s resume_id=%s result_len=%s',
        task_id[:8],
        'set' if my_session else 'None',
        getattr(getattr(my_session, '_proc', None), 'returncode', 'n/a'),
        bool(getattr(my_session, 'resume_session_id', None)),
        len(getattr(my_session, '_result_text', '') or ''),
    )
    if not _is_resume_failure(my_session):
        return None

    rc = my_session._proc.returncode  # type: ignore[union-attr]
    logger.warning(
        'Session resume failed for %s (rc=%d), retrying without resume',
        task_id,
        rc,
    )

    # Clear stale state so the post-retry finalizer sees only this
    # attempt's outcome. Without this, prior `task.result` from
    # earlier rounds misclassifies the retry as success.
    try:
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if task:
                task.session_id = None
                task.result = None
                task.error = None
                task.error_category = None
                task.updated_at = datetime.now(UTC).isoformat()
                await db.commit()
                await _give_conversation(db, task, my_session)
    except Exception:
        logger.warning(
            'Failed to prepare the retry without resume for %s',
            task_id,
            exc_info=True,
        )

    started = await agent_manager.retry_without_resume(task_id)
    if not started:
        return None
    return agent_manager.get_session(task_id)


async def wait_for_session_with_retry(task_id: str, session):
    """Block on ``session`` end, then transparently retry-without-resume
    if Claude Code rejected the session_id.

    Combines ``_wait_for_session_end`` + ``_maybe_retry_without_resume``
    + a second ``_wait_for_session_end`` so every orchestrator
    (``auto_run_task``, ``execute_planned_task``, ``execute_woken_task``,
    ``finalize_followup_session``) gets retry handling from one
    callsite. Returns the session that actually finished (may be the
    retry session) or ``None`` on supersession / abort — caller should
    treat ``None`` exactly like the old `if not _wait_for_session_end(...)`.
    """
    if session is None:
        return None
    if not await _wait_for_session_end(task_id, session):
        return None
    retry = await _maybe_retry_without_resume(task_id, session)
    if retry is None:
        return session
    if not await _wait_for_session_end(task_id, retry):
        return None
    await _keep_resumable(task_id, session, retry)
    return retry


def make_exec_on_start(task_id: str):
    """RUNNING transition deferred until the concurrency slot is held.

    Mirrors ``auto_run_task``'s ``_on_start``: a task waiting for the
    agent semaphore keeps its pre-run status (PLANNED/QUEUED) so the
    stall reaper never mistakes a queued fan-out task for a stalled
    one (it reaped tasks whose ``updated_at`` was still the creation
    instant), and a task that left the expected state while queued
    (reaper-failed, user stop, retry) ABORTS the spawn instead of
    running a full agent session against a dead task.
    """

    async def _on_start() -> bool:
        async with async_session() as db:
            t = await db.get(Task, task_id)
            if not t or t.status not in (
                TaskStatus.PLANNED,
                TaskStatus.QUEUED,
                TaskStatus.RUNNING,  # approve-path already transitioned
            ):
                logger.warning(
                    'Exec on_start: task %s in status %s — aborting spawn',
                    task_id[:8],
                    getattr(t, 'status', 'missing'),
                )
                return False
            if t.status != TaskStatus.RUNNING:
                assert_transition(t.status, TaskStatus.RUNNING)
                t.status = TaskStatus.RUNNING
                t.started_at = t.started_at or datetime.now(UTC).isoformat()
            t.updated_at = datetime.now(UTC).isoformat()
            await db.commit()
        await event_bus.emit(
            'task_update',
            {'task_id': task_id, 'status': TaskStatus.RUNNING},
        )
        return True

    return _on_start
