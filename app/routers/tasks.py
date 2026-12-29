import asyncio
import base64
from datetime import UTC, datetime, timedelta
import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.claude_backend_manager import agent_manager
from app.ai.profiles import (
    DEFAULT_PROFILE_ID,
    resolve_owner_profile,
)
from app.ai.stop_gates import (
    AD_SKILLS,
    clear_skill_bindings,
    reset_attempts,
    resolve_skill_gates,
)
from app.ai.turn_hold_budget import reset_ledger
from app.auth import get_current_user
from app.database import get_db
from app.events.bus import event_bus
from app.models.ad_declaration import AdTaskDeclaration
from app.models.schedule import Schedule
from app.models.store import Store
from app.models.task import Task
from app.models.user import User
from app.plan_states import (
    approve_task_plan,
    awaits_plan_review,
    plan_auto_accepted,
)
from app.routers.task_submission import (
    SetTaskResultRequest,
    apply_round,
    declared_gaps,
    gate_denials,
    resolve_submitted_result,
    retain_submission as _retain_submission,
)
from app.routers.tasks_files import resolve_store_rules
from app.scheduler.task_queue import task_queue_scheduler
from app.schemas.task import TaskCreate, TaskResponse
from app.schemas.user import TaskModeToggle
from app.subtask_rules import validate_parent_task
from app.task_children import reopen_parent_if_child_active
from app.task_delete import delete_task as delete_task_record
from app.task_finalize import stop_as_failed
from app.task_launch import schedule_or_run
from app.task_outcome import apply_outcome, resolve_outcome
from app.task_runner_exec import execute_planned_task
from app.task_states import (
    STARTABLE,
    STOPPABLE,
    TaskStatus,
    assert_transition,
)
from app.task_title import derive_placeholder, refresh_title
from app.telemetry_events import TaskSource, TelemetryEvent
from app.telemetry_tasks import send_plan_verdict, send_task_created
from app.telemetry_via import current_via, source_of_via
from app.turn_files import AttachResult, attach_turn_files
from app.workspace import corrections
from app.workspace.managed_skills import ADS_SKILL
from app.workspace.manager import VIBE_SELLER_DIR

logger = logging.getLogger(__name__)


# ── Router ───────────────────────────────────────────────────

router = APIRouter(prefix='/api/tasks', tags=['tasks'])


async def _resolve_creator_names(
    tasks: list[Task],
    db: AsyncSession,
) -> dict[str, str]:
    """Build {user_id: username} map for task creators."""
    user_ids = {t.created_by for t in tasks if t.created_by}
    if not user_ids:
        return {}
    result = await db.execute(
        select(User.id, User.username).where(User.id.in_(user_ids))
    )
    return {uid: uname for uid, uname in result.all()}


def _tasks_with_creator(
    tasks: list[Task],
    names: dict[str, str],
) -> list[TaskResponse]:
    """Convert Task ORM objects to responses with creator name."""
    out = []
    for t in tasks:
        resp = TaskResponse.model_validate(t)
        resp.created_by_name = names.get(t.created_by, 'admin')
        out.append(resp)
    return out


# ── the listing cursor (one encoding, both halves of the contract) ──
#
# Opaque on the wire (base64 of the [created_at, id] pair) so callers
# treat it as a token, not a query they can hand-edit. Decode failures
# are the caller's to fix, so they raise a 400 that names the problem
# instead of silently paging from the top.

_CURSOR_ENCODING = 'utf-8'


def encode_task_cursor(created_at: str, task_id: str) -> str:
    """The continue-after token for one row of a newest-first list."""
    payload = json.dumps([created_at, task_id])
    return base64.b64encode(payload.encode(_CURSOR_ENCODING)).decode('ascii')


def decode_task_cursor(cursor: str) -> tuple[str, str]:
    """The ``(created_at, id)`` a cursor continues after.

    Raises HTTP 400 with an actionable message on anything that is
    not a cursor this server minted.
    """
    try:
        payload = base64.b64decode(cursor, validate=True).decode(
            _CURSOR_ENCODING
        )
        pair = json.loads(payload)
        created_at, task_id = pair
        if not isinstance(created_at, str) or not isinstance(task_id, str):
            raise ValueError('not a pair of strings')
    except (ValueError, TypeError, UnicodeDecodeError) as exc:
        raise HTTPException(
            status_code=400,
            detail='Invalid cursor — pass back the next_cursor value '
            'exactly as a previous page returned it',
        ) from exc
    return created_at, task_id


@router.get('/mine/active')
async def my_active_task_count(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """How many of the signed-in user's own tasks are still in progress.

    The frontend asks before offering a survey: someone with a task
    running is working, not browsing.
    """
    active = (
        TaskStatus.PENDING,
        TaskStatus.QUEUED,
        TaskStatus.DESIGNING,
        TaskStatus.RUNNING,
    )
    count = await db.scalar(
        select(func.count())
        .select_from(Task)
        .where(Task.created_by == user.id, Task.status.in_(active))
    )
    return {'count': int(count or 0)}


@router.get('', response_model=list[TaskResponse])
async def list_tasks(
    store_id: str | None = None,
    parent_task_id: str | None = None,
    include_archived: bool = True,
    status: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """List tasks, newest first.

    ``status`` and ``limit`` are filters the hosted MCP endpoint needs
    (``app/agent_mcp/tools.py``). They live HERE rather than in the MCP
    layer so both callers run the same query — a filter that only the
    MCP path had would be a second definition of "which tasks are
    these".

    ``cursor`` is the stable way to continue a listing: an opaque
    encoding of the last row's ``(created_at, id)`` from a previous
    page. OFFSET paging on a newest-first list is unstable — a task
    created between two pages shifts every row (duplicates on one
    page, skips on the next) — while a keyset cursor names the row to
    continue AFTER, which new rows cannot move. The web UI does not
    page (it loads the newest window), so only the MCP tool sends a
    cursor; both callers share this one query either way.
    """
    q = select(Task).order_by(Task.created_at.desc(), Task.id.desc())
    if cursor:
        after = decode_task_cursor(cursor)
        # Keyset: strictly below the cursor's row in the sort order
        # (created_at desc, then id desc as the tiebreaker — bulk
        # creation can share a timestamp to the microsecond).
        q = q.where(
            (Task.created_at < after[0])
            | ((Task.created_at == after[0]) & (Task.id < after[1]))
        )
    if store_id == '__none__':
        q = q.where(Task.store_id.is_(None))
    elif store_id:
        q = q.where(Task.store_id == store_id)
    if parent_task_id:
        q = q.where(Task.parent_task_id == parent_task_id)
    if status:
        q = q.where(Task.status == status)
    if not include_archived:
        # Exclude terminal tasks older than 7 days
        cutoff = (datetime.now(UTC) - timedelta(days=7)).isoformat()
        terminal = (TaskStatus.COMPLETED, TaskStatus.FAILED)
        q = q.where(~(Task.status.in_(terminal) & (Task.updated_at < cutoff)))
    if limit is not None:
        q = q.limit(limit)
    result = await db.execute(q)
    tasks = list(result.scalars().all())
    names = await _resolve_creator_names(tasks, db)
    return _tasks_with_creator(tasks, names)


@router.post('', response_model=TaskResponse)
async def create_task(
    data: TaskCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    store = None
    if data.store_id:
        store = await db.get(Store, data.store_id)
        if not store:
            raise HTTPException(status_code=404, detail='Store not found')
    parent = None
    if data.parent_task_id:
        parent = await validate_parent_task(
            db, data.parent_task_id, data.store_id
        )

    # Provenance is derived from the via channel (who is calling —
    # app.telemetry_via), never from a request field: a sub-task is
    # always 'subtask', an MCP caller is 'mcp_external'.
    source = (
        TaskSource.SUBTASK
        if data.parent_task_id
        else source_of_via(current_via())
    )

    # The dialog is one prompt box: a blank title is derived from the
    # description now and upgraded by the AI after commit.
    title = (data.title or '').strip()
    description = (data.description or '').strip() or None
    if not title and not description:
        raise HTTPException(
            status_code=422, detail='title or description is required'
        )
    auto_title = not title
    if auto_title:
        title = derive_placeholder(description)

    # Resolve plan_mode — one rule for every task, store or not:
    # explicit wins, else a sub-task runs Auto (its parent's mode
    # already decided review — auto was the user's choice, planned
    # was a plan the user approved), else the user's default.
    plan_mode = data.plan_mode
    if plan_mode is None:
        plan_mode = (
            False if data.parent_task_id else (current_user.plan_mode_default)
        )

    # A sub-task runs on its parent's AI unless the caller chose one.
    # The caller of an agent's sub-task is the bot account, whose
    # fallback is the default admin's profile, not the one in use.
    if parent:
        inherited_profile = parent.ai_profile_id
    else:
        inherited_profile = await resolve_owner_profile(current_user, db)

    task = Task(
        store_id=data.store_id,
        parent_task_id=data.parent_task_id,
        schedule_id=data.schedule_id,
        created_by=current_user.id,
        title=title,
        description=description,
        platform=data.platform,
        country=data.country,
        status=TaskStatus.PENDING,
        plan_mode=plan_mode,
        source=source,
        ai_profile_id=(
            data.profile_id or inherited_profile or DEFAULT_PROFILE_ID
        ),
    )
    db.add(task)
    await db.commit()

    # If this is a new child of a completed parent, reopen parent
    if data.parent_task_id:
        await reopen_parent_if_child_active(task, db)

    # Notify other tabs/users so their list updates without a
    # refetch.  Emitted before schedule_or_run so any subsequent
    # task_update (QUEUED → RUNNING) arrives after task_created
    # — the client relies on that ordering to apply the patch.
    names = await _resolve_creator_names([task], db)
    payload = _tasks_with_creator([task], names)[0]
    await event_bus.emit(
        TelemetryEvent.TASK_CREATED,
        {
            'task_id': task.id,
            'store_id': task.store_id,
            'task': payload.model_dump(mode='json'),
        },
    )
    send_task_created(
        task,
        user_id=current_user.id,
        created_by_role=current_user.role,
    )
    # A prompt short enough to BE its title (one short sentence) is
    # left as typed; only a lossy placeholder is worth a model call.
    if auto_title and title != ' '.join(description.split()):
        refresh_title(task.id, title, description, task.ai_profile_id)

    # Route through queue for store tasks (enforces
    # platform/country concurrency rules), or launch
    # directly for no-store tasks. When the client will upload
    # attachments first (defer_start), skip the launch — the client
    # POSTs /start once the files are in the workspace, so the agent's
    # prompt sees them (see build_system_extra uploaded-files note).
    if not data.defer_start:
        await schedule_or_run(task.id, store)

    return task


@router.get('/{task_id}', response_model=TaskResponse)
async def get_task(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    names = await _resolve_creator_names([task], db)
    return _tasks_with_creator([task], names)[0]


@router.delete('/{task_id}')
async def delete_task(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Delete a task: dependent rows, workspace dir, then the row.

    Refuses while the task is DESIGNING/RUNNING — caller should
    Stop first. Returns ``{ok: true}`` whether or not the row
    existed (idempotent), matching the store-delete pattern.
    """
    try:
        await delete_task_record(db, task_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # Drop the gate-attempt counters, the turn hold's re-drive
    # ledger, and the durable skill→gate binding file with the task
    # (bounded server state).
    reset_attempts(task_id)
    reset_ledger(task_id)
    clear_skill_bindings(task_id)
    return {'ok': True}


@router.post('/{task_id}/start')
async def start_task(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Launch a task that isn't running yet.

    Two callers, one meaning — "launch this task": the manual Run
    button, and the resume half of the deferred create flow
    (``defer_start``: the client uploads attachments into the workspace
    first, then POSTs here so the agent's prompt sees them).  It must
    therefore accept every task shape ``create_task`` accepts.

    Routing is delegated to ``schedule_or_run``.  This endpoint used to
    re-derive it inline — queue-submit, and 400 unless the task had a
    store — which predated ``defer_start``, back when /start meant only
    "start a browser task".  Once create started deferring, that guard
    became a dead end: a no-store task with an attachment was never
    launched by create, was refused by /start, and sat at PENDING with
    no error for the user to see.
    """
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    if task.status not in STARTABLE:
        raise HTTPException(
            status_code=400,
            detail=f'Cannot start task in status {task.status}',
        )

    store = None
    if task.store_id:
        store = await db.get(Store, task.store_id)
        if not store:
            raise HTTPException(status_code=404, detail='Store not found')

    # A task stopped before it started may hold a plan; the executor
    # runs it only if it was approved, else it plans again. A direct
    # (no-store) launch only takes QUEUED or PENDING rows.
    if task.status == TaskStatus.FAILED or task.plan:
        assert_transition(task.status, TaskStatus.QUEUED)
        task.status = TaskStatus.QUEUED
        task.error = None
        task.error_category = None
        task.updated_at = datetime.now(UTC).isoformat()
        await db.commit()
        await event_bus.emit(
            'task_update',
            {'task_id': task_id, 'status': TaskStatus.QUEUED, 'error': None},
        )
    launcher = execute_planned_task if task.plan else None
    queued = await schedule_or_run(task_id, store, launcher=launcher)

    return {
        'ok': True,
        'task_id': task_id,
        # Only the queue parks the task at QUEUED; a direct launch
        # leaves it where it was until the launcher moves it.
        'status': TaskStatus.QUEUED if queued else task.status,
    }


@router.patch('/{task_id}/review-plan')
async def toggle_task_mode(
    task_id: str,
    body: TaskModeToggle,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Switch THIS task between auto and review-the-plan-first.

    Only the task changes. The user's default execution mode (what new
    tasks start in) is set in Settings → General, through
    ``PATCH /api/auth/me/profile`` — switching one task never changes
    what the next task starts in.
    """
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')

    # Read before the switch: in Auto nothing awaits review.
    was_awaiting_review = awaits_plan_review(task)
    if body.plan_mode is not None:
        task.plan_mode = body.plan_mode

    task.updated_at = datetime.now(UTC).isoformat()
    await db.commit()
    # A session already running keeps the mode it was launched in
    # unless told: switched to Auto mid-run, its next plan would still
    # wait for a Confirm the Auto view never shows. Same rule as launch.
    schedule = (
        await db.get(Schedule, task.schedule_id) if task.schedule_id else None
    )
    agent_manager.set_auto_approve_plan(
        task_id, plan_auto_accepted(task, schedule)
    )
    # Auto means "run without review". A plan already parked for review
    # runs now, exactly as Confirm would: left PLANNED it would wait
    # for an approval whose button exists only in Review mode.
    if (
        body.plan_mode is False
        and was_awaiting_review
        and task.plan is not None
    ):
        started = await execute_plan(task_id, db, current_user)
        return {
            'ok': True,
            'plan_mode': False,
            'status': started['status'],
        }
    return {
        'ok': True,
        'plan_mode': task.plan_mode,
    }


@router.post('/{task_id}/execute-plan')
async def execute_plan(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Execute a planned task — starts agent with plan as context."""
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    if task.status != TaskStatus.PLANNED:
        raise HTTPException(
            status_code=400,
            detail=f'Cannot execute task in status {task.status}',
        )
    if task.plan is None:
        raise HTTPException(status_code=400, detail='Task has no plan')
    if task.is_plan_only:
        raise HTTPException(
            status_code=400,
            detail='This plan is approved on its schedule',
        )

    store = None
    if task.store_id:
        store = await db.get(Store, task.store_id)

    # Transition PLANNED → QUEUED before enqueueing so a
    # second call to execute-plan is rejected (guard above
    # requires PLANNED) and no duplicate queue entries.
    approve_task_plan(task)
    queued = bool(store and task_queue_scheduler.is_running)
    if queued:
        assert_transition(task.status, TaskStatus.QUEUED)
        task.status = TaskStatus.QUEUED
    task.updated_at = datetime.now(UTC).isoformat()
    await db.commit()
    if queued:
        await event_bus.emit(
            'task_update',
            {'task_id': task_id, 'status': TaskStatus.QUEUED},
        )

    await schedule_or_run(task.id, store, launcher=execute_planned_task)
    actual_status = TaskStatus.RUNNING
    if store and task_queue_scheduler.is_running:
        actual_status = TaskStatus.QUEUED
    send_plan_verdict(task_id, approved=True)
    return {
        'ok': True,
        'task_id': task_id,
        'status': actual_status,
    }


@router.post('/{task_id}/agent/stop')
async def stop_agent(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Stop a task: the running agent, or a queued one before it starts.

    A queued/pending stop marks the task FAILED ('Stopped by user') and
    removes it from the queue — nothing would otherwise catch it: the
    launcher's entry guard only refuses non-PENDING/QUEUED statuses, and
    the queue entry itself launches whatever still reads QUEUED. A task
    already terminal gets the best-effort agent stop only."""
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    if task.status not in STOPPABLE:
        # Best-effort stop even if task is already terminal
        await agent_manager.stop(task_id)
        return {'ok': True, 'task_id': task_id, 'status': task.status}

    if task.status in (TaskStatus.PENDING, TaskStatus.QUEUED):
        # Remove it from the queue too: the FAILED commit below is what
        # the launcher's guard reads, but a stale queue entry would
        # still dispatch (and clean up) — better to not dispatch at all.
        await task_queue_scheduler.cancel(task_id, task.store_id)

    # One writer for every external stop (see
    # task_finalize.stop_as_failed): the FAILED commit happens before
    # the agent stop so auto_run_task sees FAILED when it reads the DB
    # after agent_manager.is_running() flips to False.
    await stop_as_failed(task_id, 'Stopped by user', 'stopped_by_user')

    return {'ok': True, 'task_id': task_id, 'status': 'agent_stopped'}


async def _ad_correction_facts(db: AsyncSession, task_id: str, loaded) -> dict:
    """Correction files of the ads skill an ad-declared task is using.

    Returned with the result so a task that loaded its ads skill and
    made an ad-task declaration is reminded, at the finish, of the
    correction files on this install and of the skill's Update-log
    check (only when the corrected skill's installed copy carries one,
    ``references/updates.md``). A task that declared no ad work, or
    whose loaded ad skill has no correction file, gets nothing.
    """
    used = set(loaded or ()) & (AD_SKILLS | {ADS_SKILL})
    if not used:
        return {}
    declared = await db.scalar(
        select(AdTaskDeclaration.id)
        .where(AdTaskDeclaration.task_id == task_id)
        .limit(1)
    )
    if declared is None:
        return {}
    pairs, with_log = await asyncio.to_thread(_ad_corrections, used)
    if not pairs:
        return {}
    listed = '; '.join(
        f'{path} (corrects skill {slug})' for path, slug in pairs
    )
    note = f'Correction files on this install for read-only skills: {listed}.'
    if with_log:
        note += ' Check them against the skill Update log before finishing.'
    return {
        'correction_files': [path for path, _ in pairs],
        'note': note,
    }


def _ad_corrections(used: set[str]) -> tuple[list[tuple[str, str]], bool]:
    """(correction path, skill slug) pairs for *used*, and whether any
    of those skills' installed trees carries an Update log."""
    pairs = corrections.for_skills(VIBE_SELLER_DIR, used)
    skills = VIBE_SELLER_DIR / '.claude' / 'skills'
    with_log = any(
        (skills / slug / 'references' / 'updates.md').is_file()
        for _, slug in pairs
    )
    return pairs, with_log


@router.post('/{task_id}/result')
async def set_task_result(
    task_id: str,
    body: SetTaskResultRequest,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Record the task result summary.

    Called by the agent via the `vibe_seller_set_task_result`
    MCP tool when it wants the final result shown to the user
    to differ from its last chat message.

    The deliverable is exactly one of: `result` (the text itself)
    or `result_file` (a file inside this task's workspace, read
    here so the UI renders the report inline).

    This endpoint does NOT transition task status — status is
    owned by `auto_run_task` cleanup after the agent session
    ends. Keeping status transitions in one place avoids the
    short-circuit race that the old `/complete` endpoint
    created (MCP flipped the status mid-session, which caused
    `auto_run_task` to skip post-task knowledge commit and
    metadata sync).
    """
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    if task.status not in {TaskStatus.RUNNING, TaskStatus.DESIGNING}:
        raise HTTPException(
            status_code=400,
            detail=(f'Cannot set result on task in status {task.status}'),
        )

    task_root = (VIBE_SELLER_DIR / 'tasks' / task_id).resolve()

    # The agent states which deliverable it means: `result_file` is a
    # declared file in this task's workspace (read for it), `result` is
    # the text. A `result` that happens to name a real workspace file is
    # still read — the legacy pointer mode the skill docs use — but a
    # value is never REFUSED for looking like a path (see
    # ``resolve_submitted_result`` for the contract).
    final_result, resolved_from_file = await resolve_submitted_result(
        body.result, body.result_file, task_root
    )

    # RETAIN BEFORE REVIEW. Every gate below refuses by raising, and a
    # raise here used to discard the submission entirely — N refusals
    # left the run holding nothing, so the finalizer had only streamed
    # prose to offer. Submission and verdict are separate facts: what
    # the agent submitted is recorded now, unconditionally, and a
    # refusal only annotates it (``task_submission.refuse``). ``task.result`` is
    # still set only once every gate accepts.
    declared = declared_gaps(body)
    await _retain_submission(db, task, final_result)

    # Skill-declared domain gates: the session's loaded skills name WHICH
    # gates apply (``gates: [...]`` in SKILL.md → get_registered_gates).
    # A session that loaded no gate-declaring skill gets only the generics.
    rules = await resolve_store_rules(db, task.store_id)
    # Gates and their inputs read files and the task DB synchronously;
    # keep each off the event loop.
    loaded, workspace = await asyncio.to_thread(
        agent_manager.loaded_skills_and_workspace, task_id
    )
    skill_gates = await asyncio.to_thread(
        resolve_skill_gates, loaded, workspace or VIBE_SELLER_DIR
    )
    # The listing upload-verdict gate is one of these: amazon-listing
    # declares ``gates: [upload_verdict]``, so it runs for sessions that
    # loaded the skill instead of probing every task workspace on every
    # submit.
    denies = await gate_denials(db, task, skill_gates, final_result, rules)
    final_result, stalled_gaps = await apply_round(
        db, task, denies, final_result, declared
    )

    # Recovery: a valid result supersedes an earlier agent-reported
    # error this turn (error → recovered → result must not ship as
    # FAILED). Infra-detected errors are not cleared. Cleared BEFORE
    # resolving, so a superseded error isn't re-rendered as a caveat —
    # the agent replaced it, it isn't an outstanding qualification.
    if task.error and task.error_category == 'agent_reported':
        task.error = None
        task.error_category = None

    # ACCEPTED — top of the precedence order.
    task.accepted_result = final_result
    task.submitted_result = final_result
    # A gate that failed open still had unmet items; keep them so the
    # outcome carries its caveats. Otherwise the verdict is clean.
    task.review_gaps = (
        json.dumps(declared + stalled_gaps, ensure_ascii=False)
        if (stalled_gaps or declared)
        else None
    )
    # Materialise the derived view now, so the SSE result card and any
    # reader before finalize see the same text the finalizer will.
    apply_outcome(task, resolve_outcome(task))
    task.updated_at = datetime.now(UTC).isoformat()
    await db.commit()

    # Result persisted — drop the per-task gate-attempt counters and the
    # turn hold's re-drive ledger, so the next turn gets its own round.
    reset_attempts(task_id)
    reset_ledger(task_id)
    # The files this turn hands over, copied as the turn's own (a
    # declared result_file is one of them). One thread for the whole
    # snapshot: it stats and copies each file.
    wanted = [p for p in body.files or [] if p]
    report = (body.result_file or '').strip() or None
    attached = (
        await asyncio.to_thread(
            attach_turn_files, task_id, task_root, wanted, report
        )
        if wanted or report
        else AttachResult(files=[], skipped=[])
    )
    # This turn's result message carries the deliverable, so a later
    # turn's result cannot take its place in the transcript; its files
    # row follows it.
    agent_manager.note_recorded_result(task_id, task.result, attached.files)

    # Emit a result message so the frontend conversation stream
    # renders the Result section immediately via SSE. Don't
    # persist a TaskMessage here — the agent's _stream_output
    # will persist one when the CLI sends its own result event.
    await event_bus.emit(
        'task_message',
        {
            'task_id': task_id,
            'role': 'result',
            'content': task.result,
            'provisional': True,
        },
    )
    return {
        'ok': True,
        'task_id': task_id,
        'status': task.status,
        'resolved_from_file': resolved_from_file,
        'files_attached': [f['path'] for f in attached.files],
        'files_skipped': attached.skipped,
        **(await _ad_correction_facts(db, task_id, loaded)),
    }
