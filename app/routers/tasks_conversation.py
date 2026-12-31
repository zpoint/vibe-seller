"""Task chat/conversation endpoints: messages, questions, retry."""

import asyncio
from datetime import UTC, datetime
import json
import logging
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import telemetry, vision
from app.agent_mcp.in_task import is_agent_credential
from app.ai.claude_backend_manager import agent_manager
from app.ai.model_switch import refuse_switch
from app.ai.profiles import DEFAULT_PROFILE_ID
from app.ai.unseen_images import chat_attachment_lines, record_notice
from app.attachment_markdown import with_attachments
from app.auth import get_current_user
from app.browser.manager import browser_manager
from app.database import get_db
from app.email.access import MailboxAccess, mailboxes_for
from app.events.bus import event_bus
from app.models.ad_declaration import AdTaskDeclaration
from app.models.report_declaration import ReportRunDeclaration
from app.models.schedule import Schedule
from app.models.store import Store
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.models.user import User
from app.plan_states import (
    plan_auto_accepted,
    plan_phase_active,
    seed_approved_plan,
)
from app.question_park import (
    answer_parked_question,
    pending_payload,
    record_answer_bubble,
    record_live_answer,
)
from app.routers.dida365_oauth import refresh_token_if_needed
from app.routers.schedule_drafts import take_draft_outcomes
from app.routers.schedule_planning import retry_schedule_plan
from app.routers.tasks_files import promote_staged_attachments
from app.scheduler.task_queue import task_queue_scheduler
from app.task_chat_context import build_chat_context
from app.task_children import (
    remember_children_summary,
    reopen_parent_if_child_active,
)
from app.task_delete import clear_gate_state
from app.task_launch import schedule_or_run
from app.task_outcome import clear_run_state
from app.task_runner import TaskHeader, build_system_extra
from app.task_runner_auto import auto_run_task
from app.task_runner_exec import execute_planned_task
from app.task_runner_followup import (
    requeue_for_followup,
    spawn_followup_agent as _spawn_followup_agent,
)
from app.task_states import RETRIABLE, WAKEABLE, TaskStatus, assert_transition
from app.telemetry_events import TelemetryEvent
from app.telemetry_tasks import send_message_submitted, send_plan_verdict
from app.telemetry_via import current_via, note_answer_via
from app.text_utils import sanitize_json
from app.workspace.manager import (
    reset_task_runtime_state,
    session_has_orphaned_bg_task,
    workspace_manager,
)

logger = logging.getLogger(__name__)

# Transcript size beyond which a follow-up starts a FRESH CLI session
# (compacted context) instead of --resume. See the context-rot guard
# in the message handler.
FRESH_SESSION_MSG_LIMIT = int(
    os.environ.get('VIBE_FRESH_SESSION_MSG_LIMIT', '400')
)

router = APIRouter(prefix='/api/tasks', tags=['tasks'])


async def _follow_up_auto_approve(task: Task, db: AsyncSession) -> bool:
    """The ``auto_approve_plan`` gate for follow-up launches.

    Follow-up flows bypass ``auto_run_task`` and call
    ``agent_manager.run()`` directly; both use the same rule,
    :func:`app.plan_states.plan_auto_accepted`, with the task's
    schedule row.
    """
    schedule = (
        await db.get(Schedule, task.schedule_id) if task.schedule_id else None
    )
    return plan_auto_accepted(task, schedule)


async def get_next_seq(db: AsyncSession, task_id: str) -> int:
    """Get the next sequence number for a task's messages."""
    result = await db.execute(
        select(TaskMessage)
        .where(TaskMessage.task_id == task_id)
        .order_by(TaskMessage.seq.desc())
        .limit(1)
    )
    last_msg = result.scalar_one_or_none()
    return (last_msg.seq + 1) if last_msg else 0


@router.post('/{task_id}/messages')
async def send_task_message(
    task_id: str,
    body: dict,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Send a chat message to a running agent with profile switching support.

    If profile_id differs from the task's current profile, the agent is
    restarted under the new profile and resumes the same Claude Code
    session (``app.ai.model_switch``).
    """
    # A user message is a person's (the app, or their API token): it is
    # what lets an ad task execute what an audit proposed. The service
    # credential an agent's environment holds may not speak as them.
    if getattr(request.state, 'auth_via', None) == 'service':
        raise HTTPException(
            status_code=403, detail='Task messages come from a person.'
        )
    # Untyped body — sanitize here, since SafeStr cannot reach it. The
    # content is written to the agent's stdin, which encodes UTF-8.
    body = sanitize_json(body)
    content = body.get('content', '').strip()
    attachment_ids = body.get('attachment_ids') or []
    if not isinstance(attachment_ids, list):
        attachment_ids = []
    if not content and not attachment_ids:
        raise HTTPException(status_code=400, detail='content is required')

    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')

    requested_profile_id = body.get(
        'profile_id', task.ai_profile_id or DEFAULT_PROFILE_ID
    )
    current_profile_id = task.ai_profile_id or DEFAULT_PROFILE_ID
    is_profile_switch = requested_profile_id != current_profile_id
    if is_profile_switch and (
        refusal := await refuse_switch(task, requested_profile_id)
    ):
        raise HTTPException(status_code=409, detail=refusal)

    # User-action telemetry (both surfaces land here): a message on a
    # parked plan IS the reject verdict; anything else is a message.
    if task.status == TaskStatus.PLANNED:
        send_plan_verdict(task_id, approved=False)
    else:
        send_message_submitted(task_id)

    # Promote staged chat attachments into the task workspace — the ONE
    # moment an attachment becomes visible to the agent. From here we keep
    # TWO content strings:
    #   display_content — stored + shown in the transcript; images become
    #                     markdown so the user sees a thumbnail, not a path.
    #   agent_content   — delivered to the agent; absolute paths it Reads
    #                     directly (images are vision input).
    attachments = (
        await asyncio.to_thread(
            promote_staged_attachments, task_id, attachment_ids
        )
        if attachment_ids
        else []
    )
    display_content = agent_content = content
    file_lines, notice = await asyncio.to_thread(
        chat_attachment_lines, requested_profile_id, attachments
    )
    if attachments:
        display_content = with_attachments(
            content, [(a['filename'], a['url']) for a in attachments]
        )
        agent_content = (
            f'{content}\n{file_lines}'.strip() if content else file_lines
        )

    # Save the user message (transcript-facing content)
    seq = await get_next_seq(db, task_id)
    user_message = TaskMessage(
        task_id=task_id,
        role='user',
        content=display_content,
        seq=seq,
        profile_id=requested_profile_id if is_profile_switch else None,
        # An agent's own credential speaking in a task is shown as its
        # message but never counts as the user's reply.
        actor='service' if is_agent_credential(request, _user) else None,
    )
    db.add(user_message)
    # What the user did with a schedule draft (saved / closed the form)
    # since the agent's last turn: told once, ahead of their words.
    if draft_note := await take_draft_outcomes(db, task_id):
        agent_content = f'{draft_note}\n\n{agent_content}'

    # The CLI session is kept: the new profile resumes it, and starts
    # over with the full conversation only when that fails.
    if is_profile_switch:
        task.ai_profile_id = requested_profile_id
        task.updated_at = datetime.now(UTC).isoformat()

    await db.commit()

    # Emit user message to SSE so other clients see it (transcript view)
    await event_bus.emit(
        'task_message',
        {
            'task_id': task_id,
            'role': 'user',
            'content': display_content,
        },
    )
    if notice:  # images the model cannot see — said before it answers
        await record_notice(task_id, notice)

    # Everything below delivers to the AGENT — use the path-bearing
    # content so promoted attachments reach it (send_message stdin, wake
    # trigger_data, resume/fresh-session prompt all read ``content``).
    content = agent_content

    # Canonical "message accepted" fields every return path echoes, so the
    # client can render the exact stored bubble (thumbnails, not paths).
    accepted = {
        'ok': True,
        'task_id': task_id,
        'profile_id': requested_profile_id,
        'content': display_content,
        'attachments': attachments,
    }

    # Handle waiting tasks: treat message as wake action
    if task.status in WAKEABLE:
        condition = json.loads(task.wait_condition or '{}')
        condition['woken_at'] = datetime.now(UTC).isoformat()
        condition['woken_by'] = 'user'
        condition['trigger_data'] = content
        task.wait_condition = json.dumps(condition)
        task.status = TaskStatus.QUEUED
        task.updated_at = datetime.now(UTC).isoformat()
        await db.commit()

        await event_bus.emit(
            'task_update',
            {'task_id': task_id, 'status': TaskStatus.QUEUED},
        )

        # Every woken task goes to the queue — store-less ones too, on
        # the ``None`` lane (``_dispatch`` resumes it via
        # execute_woken_task); gating this on store_id would leave it
        # QUEUED with nothing to start it.
        await task_queue_scheduler.submit(task_id, task.store_id)

        return {
            **accepted,
            'profile_switched': is_profile_switch,
            'woken': True,
        }

    # A follow-up while the agent is PARKED awaiting the user — a
    # shown-but-not-generating confirm card, or a pending AskUserQuestion
    # — INTERRUPTS the gate so the message reaches the agent now instead
    # of buffering behind the blocked tool (neither fires once real work
    # resumes). The message is delivered below as the agent's next turn.
    if not is_profile_switch:
        await vision.interrupt_pending_confirm(task_id)
        await agent_manager.interrupt_pending_question(task_id)

    # A stop commits FAILED before the agent dies; a message in that
    # window lands in the doomed stdin, never read (observed).
    if task.status in (TaskStatus.FAILED, TaskStatus.COMPLETED):
        await agent_manager.wait_until_gone(task_id)
    # Check if agent is running and handle profile switch or send message
    if agent_manager.is_running(task_id):
        if is_profile_switch:
            # Stop current agent - new one will start with new profile
            await agent_manager.stop(task_id)
        elif task.status != TaskStatus.PLANNED:
            # Skip when PLANNED: blocked on plan approval, can't
            # process stdin; must use reject_plan.
            # Delivery is confirmed: a message racing the turn
            # terminator returns False, falling through to the spawn
            # below instead of dying in the pipe.
            if await agent_manager.send_message(task_id, content):
                # The task-level verdict is TURN-SCOPED: a delivered
                # follow-up opens a new turn, so the prior turn's
                # result/error must not survive it (the finished-task
                # spawn path below clears the same fields). Without
                # this, a turn-1 ``set_task_result``/``set_task_error``
                # sticks: ``_save_result``'s preserve-existing rule
                # then refuses the new turn's streamed result and the
                # UI shows the stale verdict next to the new turn's
                # answer. Gate redrives do NOT pass through here, so
                # a converging turn keeps its accepted result.
                clear_run_state(task)
                task.updated_at = datetime.now(UTC).isoformat()
                await db.commit()
                await event_bus.emit(
                    'task_update',
                    {
                        'task_id': task_id,
                        'status': task.status,
                        'error': None,
                    },
                )
                return {**accepted, 'profile_switched': False}

    # Determine if we can resume a CLI session (has full context)
    is_plan_feedback = task.status == TaskStatus.PLANNED
    has_resumable_session = bool(task.session_id)
    # Context-rot guard: past a certain transcript size, a resumed
    # session carries more failed-attempt residue than signal (stale
    # paths, superseded conclusions) and re-verifies dead artifacts.
    # Beyond the threshold, start a FRESH session seeded with the compact
    # history summary the non-resumable branch below builds. Files on
    # disk are unchanged.
    if has_resumable_session:
        n_msgs = await db.scalar(
            select(func.count())
            .select_from(TaskMessage)
            .where(TaskMessage.task_id == task_id)
        )
        if (n_msgs or 0) > FRESH_SESSION_MSG_LIMIT:
            has_resumable_session = False
            logger.info(
                'Task %s transcript has %d messages (> %d) — starting '
                'a fresh session with compacted context instead of '
                'resuming',
                task_id,
                n_msgs,
                FRESH_SESSION_MSG_LIMIT,
            )
    # Runaway-background-task backstop: the turn now waits for a
    # background shell to finish, but one that never completes is
    # force-closed (HARD_IDLE) and orphaned. Resuming that session makes
    # the CLI inject a reconciliation notification that collides with
    # this follow-up and aborts the turn's tool calls. Start fresh
    # instead. See session_has_orphaned_bg_task.
    if has_resumable_session and session_has_orphaned_bg_task(
        task_id, task.session_id
    ):
        has_resumable_session = False
        logger.info(
            'Task %s prior session left an orphaned background task — '
            'starting a fresh session instead of resuming',
            task_id,
        )

    # Read before the branches below move the status.
    planning = plan_phase_active(task)

    conversation_context = await build_chat_context(
        task,
        db,
        exclude_message_id=user_message.id,
        is_plan_feedback=is_plan_feedback,
        has_resumable_session=has_resumable_session,
    )

    # Build full system prompt with all context
    store = await db.get(Store, task.store_id) if task.store_id else None
    store_emails: list[MailboxAccess] = []
    if store:
        store_emails = await mailboxes_for(db, store.id)

    bundle = await build_system_extra(
        task,
        store,
        header=TaskHeader.CHAT,
        store_emails=store_emails,
        extra_context=conversation_context,
    )
    system_extra = bundle.system_extra
    if is_profile_switch:
        system_extra += f'\n\n[Profile switched to: {requested_profile_id}]'

    if is_plan_feedback:
        # Transition planned → designing so UI updates
        assert_transition(task.status, TaskStatus.DESIGNING)
        task.status = TaskStatus.DESIGNING
        # Asking for changes withdraws the approval a queued plan had.
        task.plan_approved_at = None
        task.updated_at = datetime.now(UTC).isoformat()
        await db.commit()
        await event_bus.emit(
            'task_update',
            {
                'task_id': task_id,
                'status': TaskStatus.DESIGNING,
                'plan_approved_at': None,
            },
        )

        # Try rejecting plan in running session (native mode)
        rejected = await agent_manager.reject_plan(
            task_id,
            feedback=content,
        )
        if rejected:
            return {**accepted, 'profile_switched': is_profile_switch}

        # Session died — start fresh plan_then_execute. Spawn off
        # the request path so a saturated agent semaphore doesn't
        # block this POST past the client read timeout. The DESIGNING
        # above was written on this launch's behalf: revert_from lets
        # a launch that dies before starting undo it (back to
        # PLANNED), without touching a newer message's write.
        await refresh_token_if_needed()
        asyncio.create_task(
            _spawn_followup_agent(
                task_id,
                store,
                prompt=content,
                system_extra=system_extra,
                mode='plan_then_execute',
                profile_id=requested_profile_id,
                auto_approve_plan=await _follow_up_auto_approve(task, db),
                resume=has_resumable_session,
                revert_status=TaskStatus.PLANNED,
                revert_from=TaskStatus.DESIGNING,
            )
        )
        return {**accepted, 'profile_switched': is_profile_switch}
    elif task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
        # Follow-up on a finished task: clear stale data and restart.
        # It is QUEUED until an agent slot is free, then RUNNING (auto)
        # or DESIGNING (plan) — the UI shows what is true. Queued, the
        # row carries the user's message as a wake: a restart that
        # finds it still queued delivers it (the woken-task executor).
        prev_status = task.status
        prev_error = task.error
        prev_error_category = task.error_category
        if task.error:
            task.error = None
            task.error_category = None
        if planning:
            # Plan-mode task whose plan was never approved/executed —
            # a follow-up on it is still plan feedback: keep planning.
            start_as = TaskStatus.DESIGNING
            follow_up_mode = 'plan_then_execute'
        else:
            # Non-plan task, OR a plan-mode task whose plan was already
            # approved and executed. A follow-up continues execution
            # with full context, identical to a non-plan task — no
            # re-plan. Clear stale run-scoped state and resume.
            clear_run_state(task)
            task.todos = None
            # This turn executes. Stamped now, with the QUEUED write, so
            # a restart that delivers the message decides the same.
            task.started_at = task.started_at or datetime.now(UTC).isoformat()
            start_as = TaskStatus.RUNNING
            follow_up_mode = 'auto'
        launch_token = await requeue_for_followup(db, task, content)
        # Regenerate browser wrapper with fresh auth token so
        # the agent can auto-start the browser even if the
        # original token expired (e.g. follow-up next day).
        if store:
            await browser_manager.write_browser_config_for_store(store, db)
        await refresh_token_if_needed()
        # Spawn off the request path — see _spawn_followup_agent
        # docstring. Errors and started=False both fall through to
        # the same revert logic in the helper.
        asyncio.create_task(
            _spawn_followup_agent(
                task_id,
                store,
                prompt=content,
                system_extra=system_extra,
                mode=follow_up_mode,
                profile_id=requested_profile_id,
                auto_approve_plan=await _follow_up_auto_approve(task, db),
                resume=has_resumable_session,
                revert_status=TaskStatus(prev_status),
                revert_error=prev_error,
                revert_error_category=prev_error_category,
                start_as=start_as,
                launch_token=launch_token,
            )
        )
        return {**accepted, 'profile_switched': is_profile_switch}
    else:
        await refresh_token_if_needed()
        # Mode selection for follow-ups NOT in WAITING/COMPLETED/FAILED
        # (i.e. PENDING/QUEUED/DESIGNING/PLANNED/RUNNING).
        # Still in the plan phase (``plan_phase_active``) → keep
        # plan_then_execute so the resumed session stays in plan mode
        # (else ExitPlanMode errors "not in plan mode"). Non-plan task →
        # auto. Plan-mode task past its plan phase → execute (bypass,
        # continues with context, no re-plan) — like a non-plan follow-up.
        if planning:
            follow_up_mode = 'plan_then_execute'
        elif not task.plan_mode:
            follow_up_mode = 'auto'
        else:
            follow_up_mode = 'execute'
        # Spawn off the request path so the POST returns before
        # the agent semaphore wait. Tasks already in non-terminal
        # states have nothing to revert to on failure — leave
        # status as-is and rely on the next user signal. (This
        # caller's router writes nothing on the launch's behalf:
        # no start_as, no token, no revert_from — the spawn's
        # failure revert is a no-op by design.)
        asyncio.create_task(
            _spawn_followup_agent(
                task_id,
                store,
                prompt=content,
                system_extra=system_extra,
                mode=follow_up_mode,
                profile_id=requested_profile_id,
                auto_approve_plan=await _follow_up_auto_approve(task, db),
                resume=has_resumable_session,
                revert_status=TaskStatus(task.status),
            )
        )

    return {**accepted, 'profile_switched': is_profile_switch}


@router.get('/{task_id}/questions/pending')
async def get_pending_questions(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """The question a task waits on: live, being parked, or parked."""
    return await pending_payload(db, task_id)


@router.post('/{task_id}/questions/answer')
async def answer_question(
    task_id: str,
    body: dict,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Submit an answer for a pending AskUserQuestion from the agent.

    Two paths:
    1. Live session — forward answers over IPC so the SDK returns a
       `control_response` to the agent and it continues the turn.
    2. Dead session, task in WAITING with a matching ``pending_question``
       — persist answers into ``wait_condition.answers``, flip the
       task to QUEUED, and re-queue. The task runner will then
       spawn a fresh session with ``claude --resume <session_id>`` and
       deliver the answers as the next user turn.
    """
    # Untyped body — sanitize here, since SafeStr cannot reach it. The
    # answers are forwarded over IPC, which encodes UTF-8.
    body = sanitize_json(body)
    request_id = body.get('request_id', '')
    answers = body.get('answers', {})
    if not request_id:
        raise HTTPException(status_code=400, detail='request_id is required')
    # The answer lands on the agent's own task later — hand the
    # answering channel over by request_id (see app.telemetry_via).
    note_answer_via(request_id)
    # A card answer counts as the user's reply to what they were shown
    # when it came from a person (the app or their API token, the chat
    # bot relaying their words) — not from an agent's own credential
    # (the in-task MCP sends the AI bot's JWT as the auth cookie, the
    # workspace assistant as a Bearer token). Every answer is recorded
    # as before; an agent credential's answer is marked so counting
    # leaves it out.
    actor = 'service' if is_agent_credential(request, _user) else None

    # Path 1: live session
    live = agent_manager.get_pending_questions(task_id) or {}
    submitted = await agent_manager.submit_answer(task_id, request_id, answers)
    if submitted:
        if live.get('request_id') == request_id:
            await record_live_answer(
                db, task_id, live.get('questions', []), answers, actor=actor
            )
            await db.commit()
        return {'ok': True}

    # Path 2: dead session + WAITING task with matching pending question
    # (waits first for a question whose wait just timed out to park).
    task, cond = await answer_parked_question(db, task_id, request_id)
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    if cond is not None:
        questions = cond['pending_question'].get('questions', [])
        await record_answer_bubble(db, task_id, questions, answers, actor=actor)
        now = datetime.now(UTC).isoformat()
        cond['answers'] = answers
        cond['answered_at'] = now
        task.wait_condition = json.dumps(cond)
        task.status = TaskStatus.QUEUED
        task.updated_at = now
        await db.commit()
        await event_bus.emit(
            'task_update',
            {'task_id': task_id, 'status': TaskStatus.QUEUED},
        )
        # Store tasks go through the per-store queue (its dispatcher
        # picks the executor); no-store tasks launch directly with the
        # executor the queue would have picked.
        store = await db.get(Store, task.store_id) if task.store_id else None
        launcher = execute_planned_task if task.plan else auto_run_task
        await schedule_or_run(task_id, store, launcher=launcher)
        return {'ok': True, 'resumed': True}

    raise HTTPException(
        status_code=409, detail='No agent running or no pending question'
    )


class RetryRequest(BaseModel):
    profile_id: str | None = None


@router.post('/{task_id}/retry')
async def retry_task(
    task_id: str,
    body: RetryRequest | None = None,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Retry a retriable task (FAILED / PENDING / COMPLETED).

    Default: clear plan + restart from PENDING (re-plan if plan mode).
    Scheduled plan-mode tasks re-seed from the owning Schedule's frozen
    plan (``plan_status='ready'``) and go straight to PLANNED →
    execute, matching the cron fire path.
    """
    # BEFORE the task row is read: a stop marks FAILED at once while
    # the agent dies and keeps writing (the session_id persists);
    # clearing a STALE row is a None→None no-op and the straggler
    # persist survives it. Waiting first: every read sees final state.
    await agent_manager.wait_until_gone(task_id)
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    if task.status not in RETRIABLE:
        raise HTTPException(
            status_code=400,
            detail=f'Cannot retry task in status {task.status}',
        )
    # Decide BEFORE anything is wiped: a refusal must leave the task as
    # it was.
    reseed = await retry_schedule_plan(task, db)

    await db.execute(
        delete(TaskMessage).where(
            TaskMessage.task_id == task_id,
        )
    )
    # The run's ad declarations go with its messages: left behind, the
    # fresh run (zero user turns) read as the same turn as the old
    # "execute", so it could execute without the user answering.
    await db.execute(
        delete(AdTaskDeclaration).where(AdTaskDeclaration.task_id == task_id)
    )
    # Same reason for the report-run declarations: a declaration describes
    # the RUN that is being thrown away, and the workspace it promised to
    # fill is wiped below. A row left behind would hold the fresh run to a
    # month whose files cannot exist any more — an obligation inherited
    # from a run nobody is doing, which is the class of false demand this
    # table exists to prevent.
    await db.execute(
        delete(ReportRunDeclaration).where(
            ReportRunDeclaration.task_id == task_id
        )
    )

    # Retry = a truly fresh start: wipe on-disk runtime state (workspace +
    # Claude Code's per-task Task/todo store + project transcripts) so a
    # prior run's todos/refs can't leak into the new session. See helper.
    await asyncio.to_thread(reset_task_runtime_state, task_id)
    await asyncio.to_thread(clear_gate_state, task_id)

    store = None
    if task.store_id:
        store = await db.get(Store, task.store_id)

    if body and body.profile_id:
        task.ai_profile_id = body.profile_id

    await remember_children_summary(db, task)
    task.status = TaskStatus.PENDING
    task.plan = None
    task.plan_history = None
    # A retry is a genuinely fresh run: every resolver input goes, and
    # the submit counter restarts. See app/task_outcome.py.
    clear_run_state(task, reset_submissions=True)
    task.todos = None
    task.wait_condition = None
    task.session_id = None
    # Clear run-scoped timestamps so a retried COMPLETED task doesn't show
    # the previous run's duration mid-retry (execute_planned_task's resume
    # branch uses ``task.started_at or now()``, preserving a stale value).
    task.started_at = None
    task.plan_approved_at = None
    task.completed_at = None
    task.paused_seconds = 0
    task.paused_since = None

    # Scheduled fires follow their schedule's CURRENT mode (see
    # retry_schedule_plan): auto → a plain auto run; review → re-seed
    # the approved plan and go straight to PLANNED → execute, matching
    # the cron fire path.
    if reseed is not None:
        task.plan_mode, plan, version = reseed
        if plan:
            seed_approved_plan(task, plan, version)

    task.retry_count = (task.retry_count or 0) + 1
    task.updated_at = datetime.now(UTC).isoformat()
    await db.commit()
    telemetry.send(
        TelemetryEvent.TASK_RETRIED,
        {
            'task_id': task_id,
            'via': current_via(),
        },
    )
    await event_bus.emit(
        'task_update',
        {
            'task_id': task_id,
            'status': task.status,
            'plan_approved_at': task.plan_approved_at,
        },
    )
    # If this child was retried, revert parent to WAITING
    await reopen_parent_if_child_active(task, db)
    # Retry is a DESTRUCTIVE fresh restart, so WIPE the per-task
    # workspace (best-effort). Leftover run data — above all a prior
    # run's collected captures — must not survive into the new run: a
    # prior run's files let the agent "resume" stale data instead of
    # re-collecting, which is exactly the freshness hole this closes.
    # Incremental resume that
    # WANTS to keep banked progress (ad-audit reports/TSVs) goes through
    # Continue (POST /messages), which never wipes — see
    # test_wf_continue_vs_retry.
    try:
        await workspace_manager.prepare_task_workspace(task_id, clean=True)
    except Exception:
        logger.exception(
            'Failed to refresh workspace for task %s on retry',
            task_id,
        )
    # If plan was re-seeded from the schedule, skip planning: route
    # through execute_planned_task. For store tasks, _dispatch picks
    # the right handler from task.plan; for no-store tasks
    # schedule_or_run bypasses the queue and the launcher default
    # (auto_run_task) only accepts PENDING/QUEUED, so we must pass
    # it explicitly.
    launcher = (
        execute_planned_task if task.status == TaskStatus.PLANNED else None
    )
    await schedule_or_run(task.id, store, launcher=launcher)
    return {
        'ok': True,
        'task_id': task_id,
        'status': task.status,
        'profile_id': task.ai_profile_id,
    }


@router.get('/{task_id}/messages')
async def get_task_messages(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Get chat history for a task."""
    result = await db.execute(
        select(TaskMessage)
        .where(TaskMessage.task_id == task_id)
        .where(TaskMessage.role.notin_(['delta', 'thinking_delta']))
        .order_by(TaskMessage.seq)
    )
    messages = result.scalars().all()
    return [
        {
            'id': m.id,
            'role': m.role,
            'content': m.content,
            'created_at': m.created_at,
        }
        for m in messages
    ]
