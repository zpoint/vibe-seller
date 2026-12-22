"""The terminal-state writer — the one place a run is declared over.

Lives beside :mod:`app.task_outcome` because the two halves belong
together: that module decides WHAT a run produced, this one turns that
verdict into a status transition, an SSE event and a commit. Split out
of ``task_runner_auto`` (which was over the per-file line limit) rather
than shuffling lines to fit — the finalizer is called from both the
auto-run pipeline and the follow-up pipeline and was never specific to
either.

Both entry points in ``task_runner_auto`` call
:func:`finalize_terminal_state`; nothing else may write a terminal
status for a RUNNING/DESIGNING task.
"""

import asyncio
from datetime import UTC, datetime, timedelta
import json
import logging

from app.ai.claude_backend_manager import agent_manager
from app.ai.question_policy import (
    agent_wait_condition,
    may_wait_on_a_person,
    note_dropped_wait,
)
from app.ai.task_status_reconcile import should_park_qa_followup
from app.database import async_session
from app.events.bus import event_bus
from app.models.task import Task
from app.question_park import settle_question_park
from app.task_children import check_parent_completion, maybe_wait_for_children
from app.task_outcome import (
    OutcomeKind,
    apply_outcome,
    mark_cut_by_restart,
    resolve_outcome,
)
from app.task_reaper import reap_task_processes
from app.task_runner import (
    has_incomplete_todos,
    mark_waiting_for_input,
    park_waiting_for_pending_question,
    park_waiting_for_text_only_response,
)
from app.task_states import TaskStatus, assert_transition, can_transition

logger = logging.getLogger(__name__)


async def _mark_catalog_reviewed(
    catalog_rotation: tuple[str | None, bool, bool] | None,
    catalog_root,
) -> None:
    """The tier's catalog is what the run reviewed — marked BEFORE the
    COMPLETED status is written (see :func:`finalize_terminal_state`).
    *catalog_root* comes from the caller (the workspace root the RUN
    used — a test patches it in the runner's namespace, so importing
    the singleton here would read the wrong one). Blocking file I/O:
    the caller is already off the hot path."""
    if catalog_rotation is None or catalog_root is None:
        return
    from app.workspace import catalog_index  # noqa: PLC0415 — no cycle

    await asyncio.to_thread(
        catalog_index.mark_reviewed, catalog_root, catalog_rotation[0]
    )


async def finalize_terminal_state(
    task_id: str,
    my_session,
    *,
    is_followup: bool = False,
    catalog_rotation: tuple[str | None, bool, bool] | None = None,
    catalog_root=None,
):
    """Shared terminal-state writer — now also the reaping trigger.

    Every natural end of a run funnels through here, so this is the
    single place that turns "the task is over" into "everything the
    agent left running is gone" (:func:`app.task_reaper.
    reap_task_processes` — detached ``nohup`` / ``ssh -f`` children
    included). Reaping runs only when the task actually landed in a
    terminal state: a WAITING park must keep its browser daemon.

    *catalog_rotation* (a catalog-sync run that rotated its catalogs)
    with *catalog_root* (both computed by ``auto_run_task``, which
    owns the workspace root it runs against): the tier's catalog is
    marked reviewed JUST BEFORE the COMPLETED status is written — any
    reader that sees COMPLETED (the UI, a poll, the next night's
    staleness check) must see the marked catalog, or a file the run
    edited after writing it reads as newer and the next sync re-tidies
    for nothing.
    """
    await _finalize_terminal_state_impl(
        task_id,
        my_session,
        is_followup=is_followup,
        catalog_rotation=catalog_rotation,
        catalog_root=catalog_root,
    )
    try:
        async with async_session() as db:
            task = await db.get(Task, task_id)
            terminal = task is not None and task.status in (
                TaskStatus.COMPLETED,
                TaskStatus.FAILED,
            )
    except Exception:
        logger.debug(
            'Post-finalize status read failed for %s', task_id, exc_info=True
        )
        return
    if terminal:
        asyncio.create_task(reap_task_processes(task_id))


async def _finalize_terminal_state_impl(
    task_id: str,
    my_session,
    *,
    is_followup: bool = False,
    catalog_rotation: tuple[str | None, bool, bool] | None = None,
    catalog_root=None,
):
    """Shared terminal-state writer.

    Called by both `auto_run_task` (post-wait section) and
    `finalize_followup_session`. Handles:
    - Plan-mode exit during DESIGNING without a plan → COMPLETED (skip-
      plan success) or FAILED (design failure)
    - Plan saved, ownership handed to `execute_planned_task` → return
    - Wait-condition → WAITING
    - Resolved outcome (see app.task_outcome) → COMPLETED / FAILED
    - CLI `_is_error_result` → FAILED
    - Incomplete todos without result → WAITING (set_task_error-free)
    - Children-waiting guard

    ``task.result`` is materialised up front by
    :func:`app.task_outcome.resolve_outcome`, which picks the best
    available deliverable — accepted result, else a retained-but-refused
    submission with its gaps, else the streamed prose tail. Every branch
    below that reads ``task.result`` therefore sees the same value the
    user will, and the terminal status comes from ``outcome.status``
    rather than from a bare ``if task.error:``.
    """
    async with async_session() as db:
        task = await db.get(Task, task_id)
        # First, before any guard or error branch: a session stopped to
        # park on an unanswered question exits non-zero on purpose.
        if await settle_question_park(db, task, my_session):
            return
        if agent_manager.get_session(task_id) is not my_session:
            return
        if not task or task.status not in {
            TaskStatus.RUNNING,
            TaskStatus.DESIGNING,
        }:
            return

        # A run the backend ended itself (the provider rejected the
        # credentials, ...) carries its own reason — the CLI's last
        # result after an interrupt does not. Recorded before the
        # outcome so it resolves FAILED and every branch keeps it.
        fatal = getattr(my_session, '_fatal_error', None)
        if fatal:
            task.error = fatal
            task.error_category = getattr(my_session, '_error_category', None)

        # Resolve ONCE, before any branch reads result/error. This is
        # the single place that decides what the run produced.
        outcome = resolve_outcome(task)
        apply_outcome(task, outcome)

        # Plan mode only: agent exited during planning without a plan.
        # Auto-mode tasks are RUNNING (not DESIGNING) so this block is
        # skipped for them.
        if (
            task.plan_mode
            and task.status == TaskStatus.DESIGNING
            and not task.plan
        ):
            session = agent_manager.get_session(task_id)
            is_error = session and getattr(session, '_is_error_result', False)
            # Plan-only tasks MUST produce a plan (the whole task
            # exists to author one). No skip-plan success path —
            # if the agent didn't call ExitPlanMode, the Schedule
            # never gets the plan committed and would silently stay
            # stuck at plan_status='planning'. Force-fail with a
            # specific error so the reaper + UI can surface it.
            # Guard MUST come before the `task.result and not is_error`
            # branch — a plan-only agent that returned a chat result
            # but skipped ExitPlanMode would otherwise be treated as
            # a success.
            if task.is_plan_only:
                assert_transition(task.status, TaskStatus.FAILED)
                task.status = TaskStatus.FAILED
                if not task.error:
                    task.error = (
                        'Planning task ended without submitting a plan '
                        'through ExitPlanMode. The plan was never saved to '
                        "the schedule, so it can't fire. Re-plan to "
                        'try again.'
                    )
                    if task.result:
                        task.error += f'\n\nAgent message: {task.result}'
                task.error_category = task.error_category or 'plan_missing'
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

            # If the agent has a result and no error it skipped
            # planning and executed directly → treat as success.
            # (Normal plan-mode tasks only — the is_plan_only branch
            # above already returned.)
            if task.result and not is_error:
                if await maybe_wait_for_children(task, task_id, db):
                    return
                await _mark_catalog_reviewed(catalog_rotation, catalog_root)
                assert_transition(task.status, TaskStatus.COMPLETED)
                task.status = TaskStatus.COMPLETED
                task.completed_at = datetime.now(UTC).isoformat()
                task.updated_at = datetime.now(UTC).isoformat()
                await db.commit()
                await event_bus.emit(
                    'task_update',
                    {'task_id': task_id, 'status': TaskStatus.COMPLETED},
                )
                return
            # Otherwise → fail.  Preserve any error annotated by the
            # agent via set_task_error (task.error already set); only
            # synthesize "Design phase did not produce a plan" when
            # the agent didn't provide its own error.
            assert_transition(task.status, TaskStatus.FAILED)
            task.status = TaskStatus.FAILED
            cat = getattr(session, '_error_category', None) if session else None
            if not task.error:
                error_detail = 'Design phase did not produce a plan'
                if task.result:
                    error_detail += f'\n\n{task.result}'
                task.error = error_detail
            task.error_category = task.error_category or cat or 'design_failed'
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

        # Plan-mode follow-up: agent re-entered DESIGNING via follow-up
        # message, already has a plan from a prior phase, and wrote a
        # result without calling ExitPlanMode (e.g. Phase 2 execution
        # in a multi-turn plan-mode task).
        if task.plan_mode and task.plan and task.status == TaskStatus.DESIGNING:
            session = agent_manager.get_session(task_id)
            is_error = session and getattr(session, '_is_error_result', False)
            if task.result and not is_error:
                if await maybe_wait_for_children(task, task_id, db):
                    return
                await _mark_catalog_reviewed(catalog_rotation, catalog_root)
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
                return
            assert_transition(task.status, TaskStatus.FAILED)
            task.status = TaskStatus.FAILED
            cat = getattr(session, '_error_category', None) if session else None
            if not task.error:
                error_detail = (
                    'Agent exited during follow-up without producing a result'
                )
                if task.result:
                    error_detail += f'\n\n{task.result}'
                task.error = error_detail
            task.error_category = (
                task.error_category or cat or 'followup_failed'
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

        # Interactive plan mode with a saved plan: normally
        # `execute_planned_task` owns the terminal transition from here
        # (possibly already RUNNING after a concurrent /execute-plan),
        # so auto_run_task must NOT fall through. But a /messages
        # follow-up has no execute_planned_task — this finalize IS the
        # owner — so it must fall through and complete the task.
        if (
            not is_followup
            and task.plan_mode
            and not task.schedule_id
            and task.plan
            and task.status in (TaskStatus.PLANNED, TaskStatus.RUNNING)
        ):
            return

        # The remaining transitions (wait-condition / error / COMPLETED)
        # only apply to tasks in RUNNING — DESIGNING was fully handled
        # above.
        if task.status != TaskStatus.RUNNING:
            return

        if not task.wait_condition and task.result:
            parsed = agent_wait_condition(task, task.result)
            if parsed:
                task.wait_condition = json.dumps(parsed)
                logger.info(
                    'Fallback wait-condition parsed for %s',
                    task_id,
                )
            else:
                # A wait signal the parser could not read must not
                # vanish with the run: one caveat, visible in the
                # result the verdict below delivers.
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
                {'task_id': task_id, 'status': TaskStatus.WAITING},
            )
            return

        # Terminal verdict from the resolved outcome. A recorded error
        # no longer fails a run on its own: an INCOMPLETE outcome — a
        # refused-but-retained submission, or an agent explaining
        # caveats over real output — completes with those caveats
        # attached. Only FAILED (no deliverable at all, or an
        # infra-detected error) lands in FAILED.
        if outcome.kind is OutcomeKind.FAILED and task.error:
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
            return

        session = agent_manager.get_session(task_id)
        if session and getattr(session, '_is_error_result', False):
            assert_transition(task.status, TaskStatus.FAILED)
            task.status = TaskStatus.FAILED
            cli_error = getattr(session, '_last_result_event', '')
            task.error = cli_error or task.result or 'Agent exited with error'
            task.error_category = getattr(session, '_error_category', None)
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

        if (
            may_wait_on_a_person(task)
            and has_incomplete_todos(task)
            and not (task.result and task.result.strip())
        ):
            await mark_waiting_for_input(task, db, task_id)
            return

        agent_ok = session and getattr(session, '_agent_success', False)
        if (
            not task.result
            and not task.wait_condition
            and task.status != TaskStatus.FAILED
            and not agent_ok
        ):
            # The subprocess exited without persisting a result.
            # Look for two shapes that should park in WAITING instead
            # of failing:
            #   (a) AskUserQuestion still outstanding — the operator
            #       answers via the UI and the task resumes via
            #       `claude --resume`.
            #   (b) Agent wrote text-only output (no tool_use) — likely
            #       a prose question; same operator-answer path.
            # Note: we intentionally keep this nested under the empty-
            # result gate. When the stream backend persists prose into
            # task.result (the common success path), `_save_result`
            # already ran and `agent_ok` is True — those tasks are
            # legitimate completions even if the prose looks question-
            # like (e.g. "Reply with OK" → "OK", "Capital?" → "Paris").
            # See PR #151 review + e2e regression for context.
            pending = getattr(session, '_last_pending_questions', {}) or {}
            if pending:
                await park_waiting_for_pending_question(
                    task, db, task_id, pending
                )
                return
            had_tool_use = getattr(session, '_had_tool_use', False)
            text_parts = getattr(session, '_exec_phase_text_parts', [])
            has_text = any(p.strip() for p in text_parts)
            if not had_tool_use and has_text and may_wait_on_a_person(task):
                logger.info(
                    'Agent %s exited with no tool_use blocks — '
                    'parking in WAITING (text-only response)',
                    task_id[:8],
                )
                await park_waiting_for_text_only_response(task, db, task_id)
                return
            assert_transition(task.status, TaskStatus.FAILED)
            task.status = TaskStatus.FAILED
            task.error = 'Agent exited without producing a result'
            task.error_category = 'agent_empty_result'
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

        if may_wait_on_a_person(task) and should_park_qa_followup(
            session, task.result
        ):
            await park_waiting_for_text_only_response(task, db, task_id)
            return
        if await maybe_wait_for_children(task, task_id, db):
            return

        await _mark_catalog_reviewed(catalog_rotation, catalog_root)
        assert_transition(task.status, TaskStatus.COMPLETED)
        task.status = TaskStatus.COMPLETED
        task.completed_at = datetime.now(UTC).isoformat()
        task.updated_at = datetime.now(UTC).isoformat()
        await db.commit()
        await event_bus.emit(
            'task_update',
            {'task_id': task_id, 'status': TaskStatus.COMPLETED},
        )


async def stop_as_failed(
    task_id: str, error: str, category: str | None
) -> bool:
    """THE writer for an EXTERNAL stop of a live task.

    Two callers end a task from OUTSIDE its own run — the user's Stop
    (``POST /api/tasks/{id}/agent/stop``) and a terminal
    browser-start failure (``app/browser/start_failure.py``). Both go
    through here so a terminal status has exactly two writers, by
    role: the run's OWN outcome → :func:`finalize_terminal_state`;
    an external stop → this function. Nothing else writes one.

    Order matters: the FAILED commit happens FIRST, so the run's own
    finalizer (``finalize_terminal_state``) sees a terminal status and
    bails instead of overwriting; then the ``task_update`` event, the
    agent stop, and a parent waiting on children is re-checked.
    Returns True when the task was failed here; False when its status
    no longer allows it (the caller's guard selected the task; this
    is the race-closing second guard).
    """
    async with async_session() as db:
        task = await db.get(Task, task_id)
        if task is None or not can_transition(task.status, TaskStatus.FAILED):
            return False
        task.status = TaskStatus.FAILED
        task.error = error
        task.error_category = category
        task.updated_at = datetime.now(UTC).isoformat()
        await db.commit()
        await event_bus.emit(
            'task_update',
            {
                'task_id': task_id,
                'status': TaskStatus.FAILED,
                'error': error,
                'error_category': category,
            },
        )
        await agent_manager.stop(task_id)
        # The reaping that used to live in the stop route moved here
        # with the single-writer refactor: every process the agent
        # left behind (nohup / ssh -f / setsid escape the process
        # group stop above) dies here, on BOTH external-stop paths —
        # the user's Stop and a terminal browser-start failure.
        asyncio.create_task(reap_task_processes(task_id))
        await check_parent_completion(task, db)
    return True


async def check_parent_after_run(task_id: str) -> None:
    """Re-check a parent waiting on children after a child's run ends.

    THE CONTRACT: ``reopen_parent_if_child_active`` reverts the parent
    to WAITING every time a child becomes active again (follow-up,
    retry, wake). The mirror side — re-completing the parent once the
    child is terminal and all siblings are done — must therefore run
    at the end of EVERY pipeline that owns a child's run, whoever owns
    it: ``auto_run_task``, ``finalize_followup_session``, the planned
    executor, the woken executor. Wiring it into only the auto-run
    finally left the parent parked at WAITING forever after a child
    follow-up turn (the follow-up finalize is a separate pipeline).
    Errors are logged, never fatal — the terminal transition has
    already happened.
    """
    try:
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if task:
                await check_parent_completion(task, db)
    except Exception:
        logger.debug('Parent check after task %s: %s', task_id, exc_info=True)


async def stop_agents_for_shutdown() -> None:
    """Stop every live agent for a graceful server stop.

    Their tasks are recorded as cut by the restart FIRST: a run that
    ends because its agent was stopped looks like an agent error to its
    own finalizer, which would record a failure with no reason.
    """
    try:
        await record_shutdown_cut(agent_manager.live_task_ids())
    except Exception:
        logger.exception('Recording the tasks a shutdown cut failed')
    await agent_manager.stop_all()


async def record_shutdown_cut(task_ids: list[str]) -> None:
    """THE writer for a graceful stop of the server, before the agents.

    A shutdown stops every live agent; a run that ends that way looks
    like an agent error to its own finalizer, which would record a
    failure with no reason (and race the process exit, so whether it
    did depended on timing). Committing the restart outcome FIRST, as
    :func:`stop_as_failed` does for a user's Stop, makes every
    finalizer see a settled task and stand back. Boot recovery decides
    the same way for what a crash left RUNNING.
    """
    if not task_ids:
        return
    now_iso = datetime.now(UTC).isoformat()
    async with async_session() as db:
        for task_id in task_ids:
            task = await db.get(Task, task_id)
            if task and task.status in (
                TaskStatus.RUNNING,
                TaskStatus.DESIGNING,
            ):
                mark_cut_by_restart(task, now_iso)
        await db.commit()
