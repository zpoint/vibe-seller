"""CRUD router for scheduled tasks (Schedule model).

The Schedule DB table is the source of truth. APScheduler jobs
(MemoryJobStore) are rebuilt on startup and kept in sync on
create / update / delete / pause / resume.
"""

import asyncio
from datetime import UTC, datetime
import logging
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import schedule_attachments as att
from app.auth import get_current_user
from app.database import async_session, get_db
from app.events.bus import event_bus
from app.models.app_settings import AppSettings
from app.models.schedule import Schedule
from app.models.schedule_constants import (
    USER_SELECTABLE_PHASE_MODES,
    PhaseMode,
)
from app.models.store import Store
from app.models.task import Task
from app.models.user import User
from app.plan_states import PlanStatus, clear_plan_failure, schedule_fires
from app.routers.schedule_drafts import (
    announce_draft,
    claim_draft,
    open_draft_for_save,
)
from app.routers.schedule_planning import (
    abort_current_planning_task,
    drop_review_state,
    finalize_pending_abort,
    normalize_prompt,
    not_firing_detail,
    refuse_pausing_system,
    refuse_task_agent_review_off,
    schedule_needs_plan,
    spawn_planning_task,
    spawn_planning_task_or_fail,
    validate_fanout_serial,
    validate_finalize_description,
)
from app.routers.schedule_title import (
    rederive_blank_title,
    title_and_prompt,
    upgrade_title,
)
from app.schedule_timing import (
    schedule_day_error,
    schedule_time_error,
    schedule_type_error,
)
from app.scheduler.cron import (
    add_schedule_job_for,
    get_schedule_next_run,
    pause_schedule_job,
    remove_schedule_job,
)
from app.scheduler.fanout import (
    create_manual_trigger_task,
    run_fanout_job,
    run_single_job,
)
from app.scheduler.task_queue import task_queue_scheduler
from app.schemas.schedule import (
    ScheduleCreate,
    SchedulePlanResponse,
    SchedulePlanTaskSummary,
    ScheduleResponse,
    ScheduleUpdate,
)
from app.schemas.task import TaskResponse
from app.task_states import TaskStatus
from app.utils.timezone import get_server_timezone

logger = logging.getLogger(__name__)

router = APIRouter(prefix='/api/schedules', tags=['schedules'])


def _validate_timezone(tz: str) -> None:
    """Raise 400 if timezone string is invalid."""
    try:
        ZoneInfo(tz)
    except (KeyError, Exception):
        raise HTTPException(
            status_code=400,
            detail=f'Invalid timezone: {tz}',
        )


def _check(error: str | None) -> None:
    """A timing rule's error (``app.schedule_timing``) is a 400."""
    if error:
        raise HTTPException(status_code=400, detail=error)


def _resolve_phase_mode(
    store_id: str | None,
    requested: str | None,
) -> str:
    """Pick the phase_mode for a new schedule.

    - Store-bound schedule (``store_id`` set) → always ``'single'``.
    - Client passed a user-selectable mode → honor it.
    - Otherwise ``'single'``: one task per fire, as the create form
      sends unless "one task for each store" is ticked.

    Rejects ``'two_phase'`` from clients (system seeds use it directly).
    """
    if store_id is not None or requested is None:
        return PhaseMode.SINGLE.value
    if requested not in USER_SELECTABLE_PHASE_MODES:
        raise HTTPException(
            status_code=400,
            detail=(
                f'Invalid phase_mode: {requested}. '
                f'Must be one of {sorted(USER_SELECTABLE_PHASE_MODES)}'
            ),
        )
    return requested


async def _enrich_response(
    schedule: Schedule,
) -> ScheduleResponse:
    """Build a ScheduleResponse with computed fields."""
    resp = ScheduleResponse.model_validate(schedule)

    # next_run from APScheduler
    resp.next_run = get_schedule_next_run(schedule.id)

    # child_task_count + last_run_status + pending_questions_count from DB
    async with async_session() as db:
        # Count child tasks (plan-only tasks excluded — they are a
        # creation-time artefact, not a schedule run).
        count_result = await db.execute(
            select(func.count())
            .select_from(Task)
            .where(
                Task.schedule_id == schedule.id,
                Task.is_plan_only.is_(False),
            )
        )
        resp.child_task_count = count_result.scalar() or 0

        # Latest fire's status.
        latest = await db.execute(
            select(Task.status)
            .where(
                Task.schedule_id == schedule.id,
                Task.is_plan_only.is_(False),
            )
            .order_by(Task.created_at.desc())
            .limit(1)
        )
        row = latest.first()
        resp.last_run_status = row[0] if row else None

        # Count WAITING child tasks so the UI can badge schedules
        # that need user input at fire-time.
        waiting_count = await db.execute(
            select(func.count())
            .select_from(Task)
            .where(
                Task.schedule_id == schedule.id,
                Task.status == TaskStatus.WAITING,
            )
        )
        resp.pending_questions_count = waiting_count.scalar() or 0

        resp.attachments = await att.attachment_list(db, schedule.id)

        if schedule.source_task_id:
            resp.source_task_title = await db.scalar(
                select(Task.title).where(Task.id == schedule.source_task_id)
            )

    return resp


# ------------------------------------------------------------------
# Endpoints
# ------------------------------------------------------------------


@router.get('', response_model=list[ScheduleResponse])
async def list_schedules(
    store_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """List schedules, optionally filtered by store_id."""
    q = select(Schedule).order_by(Schedule.created_at.desc())
    if store_id:
        q = q.where(Schedule.store_id == store_id)
    result = await db.execute(q)
    schedules = result.scalars().all()
    return [await _enrich_response(s) for s in schedules]


@router.post('', response_model=ScheduleResponse, status_code=201)
async def create_schedule(
    data: ScheduleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Create a new schedule and register its APScheduler job."""
    _check(schedule_type_error(data.schedule_type))
    _check(schedule_time_error(data.schedule_time))
    _check(schedule_day_error(data.schedule_type, data.schedule_day))

    # Resolve timezone: explicit → AppSettings default → server local.
    if data.timezone is None:
        row = await db.get(AppSettings, 'default_schedule_timezone')
        data.timezone = (
            row.value if row and row.value else get_server_timezone()
        )
    _validate_timezone(data.timezone)

    # Resolve store (for platform/country)
    platform = None
    country = None
    if data.store_id:
        store = await db.get(Store, data.store_id)
        if not store:
            raise HTTPException(status_code=404, detail='Store not found')

    phase_mode = _resolve_phase_mode(data.store_id, data.phase_mode)

    validate_finalize_description(
        data.finalize_description, data.store_id, phase_mode
    )
    validate_fanout_serial(data.fanout_serial, data.store_id, phase_mode)
    draft = await open_draft_for_save(db, data.draft, data.store_id)

    title, description, auto_title = title_and_prompt(
        data.title, data.description
    )

    schedule = Schedule(
        store_id=data.store_id,
        title=title,
        description=description,
        platform=platform,
        country=country,
        schedule_type=data.schedule_type,
        schedule_time=data.schedule_time,
        schedule_day=data.schedule_day,
        interval_value=data.interval_value,
        timezone=data.timezone,
        phase_mode=phase_mode,
        finalize_description=data.finalize_description,
        fanout_serial=data.fanout_serial,
        source_task_id=data.draft.task_id if data.draft else None,
        finalize_enabled_at=(
            datetime.now(UTC).isoformat()
            if (data.finalize_description or '').strip()
            else None
        ),
        # Auto (False) unless the owner asked to review the plan
        # first. See app/plan_states.py.
        plan_mode=bool(data.plan_mode),
        plan_status=(
            PlanStatus.PLANNING.value
            if data.plan_mode
            else PlanStatus.NONE.value
        ),
        # Inherit the owner's default at fire time, not at creation:
        # store the client value as-is and resolve the owner's CURRENT
        # default live via resolve_schedule_profile() (no snapshot of
        # current_user.default_profile_id — that freeze was the bug).
        # 'default'/None means inherit; any other value is a pin.
        ai_profile_id=data.ai_profile_id,
        created_by=current_user.id,
    )
    db.add(schedule)
    await claim_draft(db, draft, schedule)
    files = await att.edit_attachments(db, schedule, data.attachment_ids)
    await db.commit()
    await att.finish_edit(files)
    await db.refresh(schedule)

    # Register APScheduler job
    try:
        add_schedule_job_for(schedule)
    except Exception as e:
        logger.exception(
            'Failed to add APScheduler job for schedule %s',
            schedule.id,
        )
        raise HTTPException(
            status_code=500,
            detail=f'Schedule created but job failed: {e}',
        )

    if auto_title:
        await upgrade_title(schedule, db)

    await announce_draft(draft)

    # Review schedules: start the planner. The APScheduler job is
    # already registered, but the fire-gate refuses until a plan is
    # approved (READY).
    if schedule_needs_plan(schedule):
        await spawn_planning_task_or_fail(schedule, current_user, db)

    return await _enrich_response(schedule)


@router.get('/{schedule_id}', response_model=ScheduleResponse)
async def get_schedule(
    schedule_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Get a single schedule with computed fields."""
    schedule = await db.get(Schedule, schedule_id)
    if not schedule:
        raise HTTPException(status_code=404, detail='Schedule not found')
    return await _enrich_response(schedule)


@router.put('/{schedule_id}', response_model=ScheduleResponse)
async def update_schedule(
    schedule_id: str,
    data: ScheduleUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update a schedule and recreate its APScheduler job.

    - ``plan_mode`` switches plan review (see app/plan_states.py):
      on → a planner starts and the schedule stops firing until a
      plan is approved; off → plan, proposal and feedback are
      dropped and fires run the prompt.
    - ``plan_version`` acts as an optimistic-lock token (If-Match
      semantics). When provided, returns 412 on mismatch.
    - A change to ``description`` (the agent prompt, normalized) on
      a review schedule invalidates its plan: any running planner is
      aborted and a fresh one starts (``plan_status=planning``); the
      schedule fires again once the new plan is approved.
    """
    schedule = await db.get(Schedule, schedule_id)
    if not schedule:
        raise HTTPException(status_code=404, detail='Schedule not found')

    update_data = data.model_dump(exclude_unset=True)

    client_version = update_data.pop('plan_version', None)
    add, drop = att.pop_edit_ids(update_data)

    # Review on/off is applied after the field edits (below).
    review_change: bool | None = None
    if 'plan_mode' in update_data:
        new_plan_mode = update_data.pop('plan_mode')
        if new_plan_mode is not None and bool(new_plan_mode) != bool(
            schedule.plan_mode
        ):
            if schedule.is_system:
                raise HTTPException(
                    status_code=400,
                    detail='System schedules have no plan review.',
                )
            review_change = bool(new_plan_mode)
    refuse_task_agent_review_off(current_user, review_change)

    if 'schedule_type' in update_data:
        _check(schedule_type_error(update_data['schedule_type']))
    if 'schedule_time' in update_data:
        _check(schedule_time_error(update_data['schedule_time']))
    # The day is checked on the schedule as it WILL be: switching to
    # weekly without a day, or clearing a weekly's day, is refused too.
    _check(
        schedule_day_error(
            update_data.get('schedule_type', schedule.schedule_type),
            update_data.get('schedule_day', schedule.schedule_day),
        )
    )
    if 'timezone' in update_data:
        _validate_timezone(update_data['timezone'])
    validate_finalize_description(
        update_data.get('finalize_description'),
        schedule.store_id,
        schedule.phase_mode,
    )
    validate_fanout_serial(
        update_data.get('fanout_serial'),
        schedule.store_id,
        schedule.phase_mode,
    )
    if update_data.get('fanout_serial', False) is None:
        # Nullable only so a PUT can leave it out; NULL is not a value
        # the NOT NULL column can hold.
        update_data.pop('fanout_serial')

    # Blank title (the one-box edit dialog): re-derived from the prompt.
    auto_title = rederive_blank_title(update_data, schedule)

    # Detect prompt change BEFORE applying (normalized compare so
    # whitespace-only edits don't spuriously invalidate).
    prompt_changed = False
    if 'description' in update_data:
        new_desc = update_data['description']
        if normalize_prompt(new_desc) != normalize_prompt(schedule.description):
            prompt_changed = True

    # Optimistic lock — client passes the plan_version it last saw.
    # Only edits that change the plan (the prompt, review on/off) are
    # held to it: a title or time edit must not 412 because a planner
    # proposed a plan while the edit form was open.
    if (
        (prompt_changed or review_change is not None)
        and client_version is not None
        and client_version != schedule.plan_version
    ):
        raise HTTPException(
            status_code=412,
            detail=(
                f'Stale plan_version: client={client_version} '
                f'server={schedule.plan_version}'
            ),
        )

    # Which plan work this edit owes (decided before the fields
    # apply): a new planner when review turns on, or when a review
    # schedule's prompt changed; nothing for auto schedules.
    if review_change is False:
        await abort_current_planning_task(
            schedule, db, reason='Plan review switched off.'
        )
        drop_review_state(schedule)
    needs_new_plan = review_change is True or (
        prompt_changed and schedule_needs_plan(schedule)
    )
    if needs_new_plan:
        # Clear the pointer now; the agent stop + Task → FAILED happen
        # AFTER commit via finalize_pending_abort to avoid races with
        # the agent session's concurrent DB writes.
        await abort_current_planning_task(
            schedule,
            db,
            reason='Schedule prompt edited; plan invalidated.',
        )
        # The approved plan, a pending proposal and old feedback all
        # answered the old prompt: none of them may fire or steer the
        # new one. Nothing fires until the new plan is approved.
        schedule.plan = None
        schedule.proposed_plan = None
        schedule.plan_feedback = None
        clear_plan_failure(schedule)

    # Arm (or disarm) the finalize step. Only the empty ↔ non-empty
    # TRANSITION moves the stamp: editing the prompt text of a schedule
    # that already finalizes must not re-arm it, or every edit would
    # strand whichever batch was in flight at the time. Turning the step
    # off clears the stamp so turning it back on starts a fresh window
    # rather than reviving every batch from the first era.
    if 'finalize_description' in update_data:
        was_on = bool((schedule.finalize_description or '').strip())
        now_on = bool((update_data['finalize_description'] or '').strip())
        if now_on and not was_on:
            schedule.finalize_enabled_at = datetime.now(UTC).isoformat()
        elif was_on and not now_on:
            schedule.finalize_enabled_at = None

    for key, value in update_data.items():
        setattr(schedule, key, value)
    schedule.updated_at = datetime.now(UTC).isoformat()

    if review_change is not None:
        schedule.plan_mode = review_change

    files = await att.edit_attachments(db, schedule, add, drop)
    if needs_new_plan:
        # Commits the edit together with the new planner pointer and
        # plan_status=planning — one transaction, so neither a fire
        # nor the plan reaper sees the edited prompt with the old
        # plan state in between.
        await spawn_planning_task_or_fail(schedule, current_user, db)
    else:
        await db.commit()
    await att.finish_edit(files)
    # After the commit: stop the superseded planner, fail its task.
    await finalize_pending_abort(schedule)
    if needs_new_plan or review_change is not None:
        # Refresh SchedulePlanPanel + the list badge + the banner.
        await event_bus.emit(
            'schedule_plan_changed',
            {'schedule_id': schedule.id, 'plan_status': schedule.plan_status},
        )
    await db.refresh(schedule)
    if auto_title:
        await upgrade_title(schedule, db)

    # Recreate APScheduler job with new params
    remove_schedule_job(schedule.id)
    if schedule.is_active:
        try:
            add_schedule_job_for(schedule)
        except Exception as e:
            logger.exception(
                'Failed to recreate job for schedule %s',
                schedule.id,
            )
            raise HTTPException(
                status_code=500,
                detail=f'Schedule updated but job failed: {e}',
            )

    return await _enrich_response(schedule)


@router.delete('/{schedule_id}')
async def delete_schedule(
    schedule_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Remove APScheduler job and delete the schedule record.

    An in-flight planning task is stopped too: left running, its
    ExitPlanMode would find the schedule gone and park the task at
    PLANNED — holding one of the server's agent slots forever.
    """
    schedule = await db.get(Schedule, schedule_id)
    if not schedule:
        raise HTTPException(status_code=404, detail='Schedule not found')

    remove_schedule_job(schedule.id)
    await abort_current_planning_task(schedule, db, 'Schedule deleted.')
    files = await att.delete_all(db, schedule.id)
    await db.delete(schedule)
    await db.commit()
    await att.finish_edit(files)
    # After the delete: stop the agent, fail the task in its own session.
    await finalize_pending_abort(schedule)
    return {'ok': True}


@router.post('/{schedule_id}/pause', response_model=ScheduleResponse)
async def pause_schedule(
    schedule_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Set is_active=False and pause the APScheduler job."""
    schedule = await db.get(Schedule, schedule_id)
    if not schedule:
        raise HTTPException(status_code=404, detail='Schedule not found')
    refuse_pausing_system(schedule)

    schedule.is_active = False
    schedule.updated_at = datetime.now(UTC).isoformat()
    await db.commit()

    pause_schedule_job(schedule.id)
    return await _enrich_response(schedule)


@router.post('/{schedule_id}/resume', response_model=ScheduleResponse)
async def resume_schedule(
    schedule_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Set is_active=True and resume the APScheduler job."""
    schedule = await db.get(Schedule, schedule_id)
    if not schedule:
        raise HTTPException(status_code=404, detail='Schedule not found')

    # Fire-gate: a review schedule may not resume without an approved
    # plan. Otherwise the APScheduler job would fire and be silently
    # rejected by the gate in cron/fanout, leaving the user confused.
    if not schedule_fires(schedule):
        raise HTTPException(
            status_code=409,
            detail=not_firing_detail(schedule),
        )

    schedule.is_active = True
    schedule.updated_at = datetime.now(UTC).isoformat()
    await db.commit()

    # Re-add the job (in case it was removed rather than paused)
    remove_schedule_job(schedule.id)
    try:
        add_schedule_job_for(schedule)
    except Exception as e:
        logger.exception('Failed to resume job for schedule %s', schedule.id)
        raise HTTPException(
            status_code=500,
            detail=f'Schedule resumed but job failed: {e}',
        )

    return await _enrich_response(schedule)


@router.get('/{schedule_id}/tasks', response_model=list[TaskResponse])
async def list_schedule_tasks(
    schedule_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """List scheduled RUN tasks (fires) for this schedule.

    Excludes plan-only tasks (``is_plan_only=True``) — those are a
    creation-time authoring artefact, not runs, and they surface
    through ``GET /{id}/plan``'s ``planning_task_history`` instead.
    Without this filter the frontend rendered them under a
    "System" group and inflated the run count.
    """
    schedule = await db.get(Schedule, schedule_id)
    if not schedule:
        raise HTTPException(status_code=404, detail='Schedule not found')

    result = await db.execute(
        select(Task)
        .where(
            Task.schedule_id == schedule_id,
            Task.is_plan_only.is_(False),
        )
        .order_by(Task.created_at.desc())
    )
    return result.scalars().all()


@router.get('/{schedule_id}/plan', response_model=SchedulePlanResponse)
async def get_schedule_plan(
    schedule_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Return the plan-authoring state for a schedule.

    Used by the frontend's SchedulePlanPanel to render every state
    (ready / planning / stale / failed / none) plus a short history
    of prior plan-only Tasks. Limited to the last 10 planning tasks
    newest-first; older entries stay in the DB but aren't surfaced.
    """
    schedule = await db.get(Schedule, schedule_id)
    if not schedule:
        raise HTTPException(status_code=404, detail='Schedule not found')

    result = await db.execute(
        select(Task)
        .where(
            Task.schedule_id == schedule_id,
            Task.is_plan_only.is_(True),
        )
        .order_by(Task.created_at.desc())
        .limit(10)
    )
    history = [
        SchedulePlanTaskSummary(
            id=t.id,
            status=t.status,
            created_at=t.created_at,
            completed_at=t.completed_at,
            error=t.error,
        )
        for t in result.scalars().all()
    ]

    return SchedulePlanResponse(
        plan_status=schedule.plan_status,
        plan_version=schedule.plan_version,
        plan_text=schedule.plan,
        proposed_plan=schedule.proposed_plan,
        plan_feedback=schedule.plan_feedback,
        plan_error=schedule.plan_error,
        plan_error_code=schedule.plan_error_code,
        current_planning_task_id=schedule.current_planning_task_id,
        planning_task_history=history,
        finalize_description=schedule.finalize_description,
    )


@router.post('/{schedule_id}/trigger')
async def trigger_schedule(
    schedule_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Manually trigger a schedule: create a child task now.

    All-stores schedules route by ``phase_mode``:
    - ``single`` → one no-store task via ``run_single_job``
    - ``fanout`` / ``two_phase`` → one task per active store via
      ``run_fanout_job`` (two_phase handled inside the runner)
    """
    schedule = await db.get(Schedule, schedule_id)
    if not schedule:
        raise HTTPException(status_code=404, detail='Schedule not found')

    # Fire-gate: a review schedule fires only an approved plan.
    # System and auto schedules always fire.
    if not schedule_fires(schedule):
        raise HTTPException(
            status_code=409,
            detail=not_firing_detail(schedule),
        )

    # All-stores schedules: route by phase_mode (mirror cron.py)
    if schedule.store_id is None:
        if schedule.phase_mode == PhaseMode.SINGLE:
            runner = run_single_job
            response_shape = 'single'
        else:
            runner = run_fanout_job
            response_shape = 'fanout'
        asyncio.create_task(
            runner(
                schedule_id=schedule.id,
                task_title=schedule.title,
                description=schedule.description,
                plan_mode=schedule.plan_mode,
                ai_profile_id=schedule.ai_profile_id,
            )
        )
        return {'ok': True, 'mode': response_shape}

    # Create child task via the schedule service layer.
    task = await create_manual_trigger_task(schedule, current_user.id, db)

    # Emit SSE event
    await event_bus.emit(
        'schedule_triggered',
        {
            'schedule_id': schedule.id,
            'task_id': task.id,
            'title': schedule.title,
        },
    )

    # Submit to task queue if store-bound
    if schedule.store_id:
        try:
            await task_queue_scheduler.submit(task.id, schedule.store_id)
        except Exception as e:
            logger.error('Manual trigger: failed to submit task: %s', e)

    return {
        'ok': True,
        'task_id': task.id,
        'status': task.status,
    }


@router.post('/{schedule_id}/replan', response_model=ScheduleResponse)
async def replan_schedule(
    schedule_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Spawn (or re-spawn) the planning task for a schedule.

    Idempotent: if a non-terminal planning task already exists for
    this schedule we return the current response without spawning a
    duplicate. Used both for explicit re-planning after a prompt edit
    (``plan_status=stale``) and for retrying a failed plan.
    """
    schedule = await db.get(Schedule, schedule_id)
    if not schedule:
        raise HTTPException(status_code=404, detail='Schedule not found')
    if not schedule_needs_plan(schedule):
        raise HTTPException(
            status_code=400,
            detail=(
                'Schedule does not use plan mode; nothing to plan. '
                'Only non-system plan_mode schedules have plans.'
            ),
        )

    # Idempotency: if a planning task is already non-terminal, reuse it.
    if schedule.current_planning_task_id:
        existing = await db.get(Task, schedule.current_planning_task_id)
        if existing and existing.status not in {
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
        }:
            return await _enrich_response(schedule)

    # Spawn a fresh planning task (after cleaning up any stale pointer).
    await abort_current_planning_task(
        schedule,
        db,
        reason='Superseded by /replan request.',
    )
    # _spawn_planning_task commits the caller's session, so finalize
    # the abort AFTER that commit (in its own session — see
    # _finalize_pending_abort for the session-isolation rationale).
    await spawn_planning_task(schedule, current_user, db)
    await finalize_pending_abort(schedule)
    return await _enrich_response(schedule)
