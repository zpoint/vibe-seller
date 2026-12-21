from datetime import UTC, datetime, timedelta
import json
import logging

from sqlalchemy import select

from app.ai.claude_backend_manager import agent_manager
from app.ai.profiles import DEFAULT_PROFILE_ID
from app.ai.question_policy import (
    agent_wait_condition,
    may_wait_on_a_person,
    note_dropped_wait,
)
from app.ai.turn_hold_budget import reset_ledger
from app.browser.manager import browser_manager
from app.database import async_session
from app.email.access import MailboxAccess, mailboxes_for
from app.events.bus import event_bus
from app.models.store import Store
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.question_park import settle_question_park
from app.subtask_results import children_done_context
from app.task_children import children_snapshot, maybe_wait_for_children
from app.task_finalize import check_parent_after_run
from app.task_outcome import OutcomeKind, apply_outcome, resolve_outcome
from app.task_owners import holds_task
from app.task_runner import (
    TaskHeader,
    build_system_extra,
    coalesce_history,
    format_trigger_context,
    has_incomplete_todos,
    mark_waiting_for_input,
    maybe_inject_pending_answers,
)
from app.task_session_lifecycle import (
    _wait_for_session_end,
    make_exec_on_start as _make_exec_on_start,
    wait_for_session_with_retry,
)
from app.task_states import (
    TaskStatus,
    assert_transition,
    can_transition,
)
from app.telemetry_tasks import send_task_resumed
from app.workspace.manager import workspace_manager

logger = logging.getLogger(__name__)


async def _fail_on_agent_error(db, task, task_id, outcome) -> bool:
    """Land the task in FAILED if the outcome says so. True if it did.

    Only an outcome with no deliverable at all — or an infra-detected
    error — is terminal here; an agent-reported error over real output
    was already folded into the result as a caveat by
    ``apply_outcome``. Shared by both cleanup paths in this module,
    which were byte-identical copies.
    """
    if not (outcome.kind is OutcomeKind.FAILED and task.error):
        return False
    assert_transition(task.status, TaskStatus.FAILED)
    task.status = TaskStatus.FAILED
    task.updated_at = datetime.now(UTC).isoformat()
    await db.commit()
    await event_bus.emit(
        'task_update',
        {
            'task_id': task_id,
            'status': TaskStatus.FAILED,
            'error': task.error,
        },
    )
    return True


@holds_task
async def execute_planned_task(task_id: str, store: Store | None):
    """Background pipeline for executing a planned task.

    First tries to approve the pending plan in a running session
    (native plan mode). If the session died, starts a new execute
    session. Either way, the agent session is held during execution.
    """
    # The queue dispatches by plan presence; a task stopped while
    # QUEUED reads FAILED here, and nothing later in this pipeline
    # re-reads the status — refuse before any session is spawned.
    async with async_session() as db_guard:
        guard_task = await db_guard.get(Task, task_id)
        if not guard_task or guard_task.status not in (
            TaskStatus.PLANNED,
            TaskStatus.DESIGNING,
            TaskStatus.QUEUED,
        ):
            return
    reset_ledger(task_id)  # new turn — see reset_ledger
    try:
        # Write browser config (needed for retry — server may have
        # restarted since the task was created; no-store tasks get the
        # store-less web wrapper with a fresh token so the execute phase
        # can browse even though planning ran in a separate session).
        async with async_session() as db_mcp:
            await browser_manager.write_task_browser_config(store, db_mcp)

        # Plan-only tasks (is_plan_only=True): the hook commits plan
        # + Task DESIGNING/PLANNED → COMPLETED + sends control deny.
        # We must NOT also force the task to RUNNING here — that
        # races the hook's status write and, when it wins, hides the
        # approved plan from `_commit_plan_proposal`'s guard
        # (which expects PLANNED/DESIGNING/QUEUED). Load the flag
        # before approving so we branch correctly.
        async with async_session() as db_pre:
            pre_task = await db_pre.get(Task, task_id)
            is_plan_only = bool(pre_task and pre_task.is_plan_only)

        # Try to approve pending plan in running session first.
        # This handles the native plan mode case where the agent
        # is still alive waiting for plan approval.
        # Capture the session BEFORE approve so we await the same
        # session object that owns the plan (approve_plan just
        # unblocks the existing session, it doesn't spawn a new one).
        existing_session = agent_manager.get_session(task_id)
        approved = await agent_manager.approve_plan(task_id)
        if approved:
            if not is_plan_only:
                # Regular plan_then_execute: ensure status is RUNNING.
                # _approve_plan_request may skip the transition if the
                # task was still PLANNED or QUEUED when it ran.
                async with async_session() as db:
                    task = await db.get(Task, task_id)
                    if task and task.status in (
                        TaskStatus.PLANNED,
                        TaskStatus.QUEUED,
                    ):
                        assert_transition(
                            task.status,
                            TaskStatus.RUNNING,
                        )
                        task.status = TaskStatus.RUNNING
                        task.started_at = (
                            task.started_at or datetime.now(UTC).isoformat()
                        )
                        task.updated_at = datetime.now(UTC).isoformat()
                        await db.commit()
                        await event_bus.emit(
                            'task_update',
                            {
                                'task_id': task_id,
                                'status': TaskStatus.RUNNING,
                            },
                        )

            # Block on the session's own done event (event-driven,
            # shared with `auto_run_task`). Bail on supersession —
            # a retry that registered a fresh session under this
            # task_id owns the state machine now; the status-based
            # guard below only catches resets (PENDING / FAILED),
            # not the RUNNING-committed-by-retry window.
            if not await _wait_for_session_end(task_id, existing_session):
                return
            # Fall through to post-execution handling below
        else:
            # Session died — start a new execute session
            # Load prior message history in a separate session
            # to avoid StaticPool contention with the status
            # update below.
            history: list[dict] = []
            async with async_session() as db_hist:
                msgs = await db_hist.execute(
                    select(TaskMessage)
                    .where(TaskMessage.task_id == task_id)
                    .order_by(TaskMessage.seq)
                )
                history = coalesce_history(msgs.scalars().all())

            async with async_session() as db:
                task = await db.get(Task, task_id)
                if not task:
                    return
                # Plan mode requires a plan; auto mode continues
                # without one.
                if task.plan is None and task.plan_mode:
                    return

            bundle = await build_system_extra(
                task,
                store,
                header=TaskHeader.EXECUTE,
            )
            # Resuming a parked question: deliver the operator's answer
            # (and clear the condition, or the run ends back in WAITING).
            bundle = await maybe_inject_pending_answers(task_id, bundle)
            await agent_manager.run(
                task_id,
                bundle.prompt,
                system_extra=bundle.system_extra,
                mode=bundle.mode,
                profile_id=(task.ai_profile_id or DEFAULT_PROFILE_ID),
                message_history=history,
                resume=True,
                persist_prompt=not bundle.answered,
                store_slug=(store.slug if store else None),
                # RUNNING is committed only AFTER the concurrency
                # semaphore is acquired (mirrors auto_run_task's
                # _on_start). Setting it before run() left fan-out
                # tasks RUNNING-and-silent while queued for a slot:
                # updated_at never moved, the stall reaper failed them
                # as "stalled" (they were queued, not stalled), and
                # the queued run then started the agent anyway on the
                # already-FAILED task. on_start returning False makes
                # run() release the slot and skip the spawn entirely.
                on_start=_make_exec_on_start(task_id),
            )

            # Event-driven wait on the freshly-registered session.
            # Bail on supersession for the same reason as the
            # approved-branch wait above. The helper transparently
            # retries-without-resume if Claude Code rejected the
            # `--resume` session_id (we passed resume=True above).
            if (
                await wait_for_session_with_retry(
                    task_id, agent_manager.get_session(task_id)
                )
                is None
            ):
                return

        # Guard: bail out if task left our expected state.
        # Catches user-initiated stops (status flipped to FAILED
        # directly) AND retries that reset to PENDING/QUEUED while
        # we were in the wait loop. Agent-initiated errors via
        # set_task_error leave status RUNNING so we fall through
        # to the cleanup pipeline (§5b, §5c, §7) which transitions
        # on the task.error field.
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if await settle_question_park(
                db, task, agent_manager.get_session(task_id)
            ):
                return
            if not task or task.status not in {
                TaskStatus.RUNNING,
                TaskStatus.DESIGNING,
            }:
                return

        # Guard: auto-mode agent exited without result → FAILED
        # (plan-mode may design without result, so only check auto mode)
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if (
                task
                and task.status == TaskStatus.RUNNING
                and not task.plan_mode
                and not task.result
            ):
                task.status = TaskStatus.FAILED
                task.error = 'Agent exited without producing a result'
                task.updated_at = datetime.now(UTC).isoformat()
                await db.commit()
                await event_bus.emit(
                    'task_update',
                    {
                        'task_id': task_id,
                        'status': TaskStatus.FAILED,
                        'error': task.error,
                    },
                )
                return

        # Commit any knowledge changes from the agent
        try:
            await workspace_manager._auto_commit(
                f'Knowledge update after task: {task.title}'
            )
        except Exception as e:
            logger.warning(
                'Knowledge commit after task %s failed: %s',
                task_id,
                e,
            )

        # Check for wait condition or mark completed
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if task and task.status == TaskStatus.RUNNING:
                # Resolve what the run produced before anything reads
                # result/error — see app.task_outcome.
                outcome = resolve_outcome(task)
                apply_outcome(task, outcome)
                # Fallback parse
                if not task.wait_condition and task.result:
                    parsed = agent_wait_condition(task, task.result)
                    if parsed:
                        task.wait_condition = json.dumps(parsed)
                    else:
                        # A wait signal the parser could not read must
                        # not vanish with the run: one caveat, visible
                        # in the result this verdict delivers.
                        redone = note_dropped_wait(task, task.result)
                        if redone is not None:
                            outcome = redone

                if task.wait_condition:
                    condition = json.loads(task.wait_condition)
                    now = datetime.now(UTC).isoformat()
                    condition['waiting_since'] = now
                    condition['last_checked_at'] = now
                    interval = condition.get('check_interval_hours', 24)
                    condition['next_check_at'] = (
                        datetime.now(UTC) + timedelta(hours=interval)
                    ).isoformat()
                    task.wait_condition = json.dumps(condition)
                    assert_transition(task.status, TaskStatus.WAITING)
                    task.status = TaskStatus.WAITING
                    task.updated_at = now
                    await db.commit()
                    await event_bus.emit(
                        'task_update',
                        {
                            'task_id': task_id,
                            'status': TaskStatus.WAITING,
                        },
                    )
                    return

                # Terminal verdict from the resolved outcome (an agent
                # error over real output is a caveat, not a failure).
                if await _fail_on_agent_error(db, task, task_id, outcome):
                    return

                # Check if agent exited with an error result (CLI
                # signaled is_error=true in its final result event,
                # distinct from the agent-annotated error above).
                session = agent_manager.get_session(task_id)
                if session and getattr(session, '_is_error_result', False):
                    assert_transition(task.status, TaskStatus.FAILED)
                    task.status = TaskStatus.FAILED
                    # Prefer the CLI's error text (e.g. "API Error:
                    # 529 ...") over task.result which may hold an
                    # earlier successful output.  This ensures
                    # pytest --only-rerun filters can match the
                    # actual error.
                    cli_error = getattr(session, '_last_result_event', '')
                    task.error = (
                        cli_error or task.result or 'Agent exited with error'
                    )
                    task.error_category = getattr(
                        session, '_error_category', None
                    )
                    task.updated_at = datetime.now(UTC).isoformat()
                    await db.commit()
                    await event_bus.emit(
                        'task_update',
                        {
                            'task_id': task_id,
                            'status': TaskStatus.FAILED,
                            'error': task.error,
                        },
                    )
                    return

                # Agent exited with incomplete todos → wait (only if no result)
                if (
                    may_wait_on_a_person(task)
                    and has_incomplete_todos(task)
                    and not (task.result and task.result.strip())
                ):
                    await mark_waiting_for_input(
                        task,
                        db,
                        task_id,
                    )
                    return

                if await maybe_wait_for_children(task, task_id, db):
                    return
                assert_transition(task.status, TaskStatus.COMPLETED)
                task.status = TaskStatus.COMPLETED
                task.completed_at = datetime.now(UTC).isoformat()
                task.updated_at = datetime.now(UTC).isoformat()
                await db.commit()
                await event_bus.emit(
                    'task_update',
                    {
                        'task_id': task_id,
                        'status': TaskStatus.COMPLETED,
                    },
                )

    except Exception as e:
        logger.exception(
            'Execute-plan pipeline failed for task %s: %s',
            task_id,
            e,
        )
        try:
            async with async_session() as db:
                task = await db.get(Task, task_id)
                if task and can_transition(task.status, TaskStatus.FAILED):
                    task.status = TaskStatus.FAILED
                    task.error = str(e)
                    task.updated_at = datetime.now(UTC).isoformat()
                    await db.commit()
                    await event_bus.emit(
                        'task_update',
                        {
                            'task_id': task_id,
                            'status': TaskStatus.FAILED,
                            'error': str(e),
                        },
                    )
        except Exception:
            logger.exception(
                'Failed to update task %s status after error',
                task_id,
            )
    finally:
        await check_parent_after_run(task_id)


@holds_task
async def execute_woken_task(task_id: str, store: Store | None):
    """Resume a woken waiting task with trigger context."""
    reset_ledger(task_id)  # new turn — see reset_ledger
    try:
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if not task:
                return
            # A task stopped after its wake was queued reads FAILED
            # here; the resume below spawns unconditionally, so this
            # is the stop's only catch on the woken path.
            if task.status not in (
                TaskStatus.WAITING,
                TaskStatus.QUEUED,
                TaskStatus.RUNNING,
            ):
                return
            condition = json.loads(task.wait_condition or '{}')
            trigger_data = condition.get('trigger_data')
            strategy = condition.get('check_strategy', 'manual')
            woken_by = condition.get('woken_by', strategy)

            wait_started = condition.get('waiting_since')
            wait_secs: float | None = None
            if wait_started:
                try:
                    wait_secs = (
                        datetime.now(UTC) - datetime.fromisoformat(wait_started)
                    ).total_seconds()
                except (ValueError, TypeError):
                    wait_secs = None
            send_task_resumed(task, wait_secs=wait_secs, wake_reason=woken_by)

            if woken_by == 'children':
                # Read now, not at wake: a sub-task the user followed up
                # on meanwhile counts with its latest outcome.
                kids = (
                    await db.execute(
                        select(Task)
                        .where(Task.parent_task_id == task_id)
                        .order_by(Task.created_at)
                    )
                ).scalars()
                kid_rows = list(kids)
                trigger_context = children_done_context(kid_rows)
                # The exact outcomes this turn's prompt hands the agent:
                # the run's end compares them with the sub-tasks' state
                # to decide whether another summary turn is owed.
                condition['children_delivered'] = children_snapshot(kid_rows)
            else:
                trigger_context = format_trigger_context(
                    strategy, woken_by, trigger_data
                )

            prompt = (
                f'You were working on: {task.title}\n\n'
                f'You previously entered a waiting state because: '
                f'{condition.get("reason", "waiting for response")}'
                f'\n\n{trigger_context}\n\n'
                f'Please review the new information and continue '
                f'working on the task.'
            )
            if task.plan:
                prompt += f' Your previous plan was:\n{task.plan}\n\n'
            prompt += f'Your previous result/progress:\n{task.result or "N/A"}'

            # Load prior message history for continuity
            msgs = await db.execute(
                select(TaskMessage)
                .where(TaskMessage.task_id == task_id)
                .order_by(TaskMessage.seq)
            )
            history = coalesce_history(msgs.scalars().all())

            # Preserve wait_condition bookkeeping now; the RUNNING
            # transition itself is deferred to on_start so a wake that
            # queues behind the agent semaphore isn't reaped as
            # "stalled" while it waits.
            condition['resumed'] = True
            task.wait_condition = json.dumps(condition)
            task.updated_at = datetime.now(UTC).isoformat()
            await db.commit()

        # Build system prompt (MCP config only — no browser start)
        store_emails: list[MailboxAccess] = []
        async with async_session() as db:
            await browser_manager.write_task_browser_config(store, db)
            if store:
                store_emails = await mailboxes_for(db, store.id)

        bundle = await build_system_extra(
            task,
            store,
            header=TaskHeader.WOKEN,
            store_emails=store_emails,
        )
        await agent_manager.run(
            task_id,
            prompt,
            system_extra=bundle.system_extra,
            mode=bundle.mode,
            profile_id=(task.ai_profile_id or DEFAULT_PROFILE_ID),
            message_history=history,
            resume=True,
            # RUNNING deferred to post-semaphore, same contract as
            # execute_planned_task above.
            on_start=_make_exec_on_start(task_id),
            store_slug=(store.slug if store else None),
        )

        # Event-driven wait on the resumed session.  Bail on
        # supersession — a retry that took over this task_id
        # while the waiter was parked owns the terminal transition.
        # `wait_for_session_with_retry` transparently retries when
        # Claude Code rejects the `--resume` session_id (the wake
        # path always uses resume=True; without retry, a stale
        # session_id falls straight through to FAILED).
        if (
            await wait_for_session_with_retry(
                task_id, agent_manager.get_session(task_id)
            )
            is None
        ):
            return

        # Guard: bail out if task left our expected state.
        # Catches user-initiated stops (status flipped to FAILED
        # directly) AND retries that reset to PENDING/QUEUED while
        # we were in the wait loop. Agent-initiated errors via
        # set_task_error leave status RUNNING so we fall through
        # to the cleanup pipeline (§5b, §5c, §7) which transitions
        # on the task.error field.
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if await settle_question_park(
                db, task, agent_manager.get_session(task_id)
            ):
                return
            if not task or task.status not in {
                TaskStatus.RUNNING,
                TaskStatus.DESIGNING,
            }:
                return

        try:
            await workspace_manager._auto_commit(
                f'Knowledge update after task: {task.title}'
            )
        except Exception as e:
            logger.warning(
                'Knowledge commit after woken task %s failed: %s',
                task_id,
                e,
            )

        # Check for another wait condition or mark completed
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if task and task.status == TaskStatus.RUNNING:
                # Resolve what the run produced before anything reads
                # result/error — see app.task_outcome.
                outcome = resolve_outcome(task)
                apply_outcome(task, outcome)
                if not task.wait_condition and task.result:
                    parsed = agent_wait_condition(task, task.result)
                    if parsed:
                        task.wait_condition = json.dumps(parsed)
                    else:
                        # A wait signal the parser could not read must
                        # not vanish with the run: one caveat, visible
                        # in the result this verdict delivers.
                        redone = note_dropped_wait(task, task.result)
                        if redone is not None:
                            outcome = redone

                # Check if agent signalled a NEW wait
                cond = json.loads(task.wait_condition or '{}')
                if task.wait_condition and not cond.get('resumed'):
                    now = datetime.now(UTC).isoformat()
                    cond['waiting_since'] = now
                    cond['last_checked_at'] = now
                    interval = cond.get('check_interval_hours', 24)
                    cond['next_check_at'] = (
                        datetime.now(UTC) + timedelta(hours=interval)
                    ).isoformat()
                    task.wait_condition = json.dumps(cond)
                    assert_transition(task.status, TaskStatus.WAITING)
                    task.status = TaskStatus.WAITING
                    task.updated_at = now
                    await db.commit()
                    await event_bus.emit(
                        'task_update',
                        {
                            'task_id': task_id,
                            'status': TaskStatus.WAITING,
                        },
                    )
                    return

                # Terminal verdict from the resolved outcome (an agent
                # error over real output is a caveat, not a failure).
                if await _fail_on_agent_error(db, task, task_id, outcome):
                    return

                # Check if agent exited with an error result (CLI
                # signaled is_error=true in its final result event,
                # distinct from the agent-annotated error above).
                session = agent_manager.get_session(task_id)
                if session and getattr(session, '_is_error_result', False):
                    assert_transition(task.status, TaskStatus.FAILED)
                    task.status = TaskStatus.FAILED
                    # Prefer the CLI's error text (e.g. "API Error:
                    # 529 ...") over task.result which may hold an
                    # earlier successful output.  This ensures
                    # pytest --only-rerun filters can match the
                    # actual error.
                    cli_error = getattr(session, '_last_result_event', '')
                    task.error = (
                        cli_error or task.result or 'Agent exited with error'
                    )
                    task.error_category = getattr(
                        session, '_error_category', None
                    )
                    task.updated_at = datetime.now(UTC).isoformat()
                    await db.commit()
                    await event_bus.emit(
                        'task_update',
                        {
                            'task_id': task_id,
                            'status': TaskStatus.FAILED,
                            'error': task.error,
                        },
                    )
                    return

                # Agent exited with incomplete todos → wait (only if no result)
                if (
                    may_wait_on_a_person(task)
                    and has_incomplete_todos(task)
                    and not (task.result and task.result.strip())
                ):
                    await mark_waiting_for_input(
                        task,
                        db,
                        task_id,
                    )
                    return

                # The summary turn may delegate more work; and a
                # sub-task that ended during it was never seen.
                if await maybe_wait_for_children(task, task_id, db):
                    return

                # Clear old wait_condition on completion
                task.wait_condition = None
                assert_transition(task.status, TaskStatus.COMPLETED)
                task.status = TaskStatus.COMPLETED
                task.completed_at = datetime.now(UTC).isoformat()
                task.updated_at = datetime.now(UTC).isoformat()
                await db.commit()
                await event_bus.emit(
                    'task_update',
                    {
                        'task_id': task_id,
                        'status': TaskStatus.COMPLETED,
                    },
                )

    except Exception as e:
        logger.exception(
            'Woken task pipeline failed for %s: %s',
            task_id,
            e,
        )
        try:
            async with async_session() as db:
                task = await db.get(Task, task_id)
                if task and can_transition(task.status, TaskStatus.FAILED):
                    task.status = TaskStatus.FAILED
                    task.error = str(e)
                    task.updated_at = datetime.now(UTC).isoformat()
                    await db.commit()
                    await event_bus.emit(
                        'task_update',
                        {
                            'task_id': task_id,
                            'status': TaskStatus.FAILED,
                            'error': str(e),
                        },
                    )
        except Exception:
            logger.exception(
                'Failed to update woken task %s after error',
                task_id,
            )
    finally:
        await check_parent_after_run(task_id)
