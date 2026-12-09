"""Trigger logic for all-stores schedules.

Three runner shapes live here, picked by ``phase_mode`` at registration
time in :func:`app.scheduler.cron.add_schedule_job`:

- :func:`run_fanout_job` — ``phase_mode='fanout'`` (default). One
  independent task per active store, linked by a shared ``batch_id``.
  Each task goes through the normal design/execute pipeline and is
  queued per-store via ``TaskQueueScheduler``.
- :func:`run_single_job` — ``phase_mode='single'``. One no-store task
  per tick. For shared work (IMAP sweep, account health, housekeeping)
  where fanning per store would be wasteful or semantically wrong.
- :func:`_run_l2_phase` + fanout — ``phase_mode='two_phase'``. Create
  a single no-store prerequisite task, await completion, then fan out
  per store. Used by catalog sync where the L2 (global) catalog must
  be rebuilt before any L3 (per-store).
"""

import asyncio
from datetime import UTC, datetime
import logging
import time
import uuid

from sqlalchemy import select

from app import ads_notes_contract, knowledge_contract
from app.ai import ai_readiness
from app.ai.profiles import resolve_schedule_profile
from app.config import DEFAULT_USER_ID
from app.database import async_session
from app.events.bus import event_bus
from app.models.schedule import Schedule
from app.models.schedule_constants import PhaseMode, StalenessCheck
from app.models.store import Store
from app.models.task import Task
from app.plan_states import fire_plan, schedule_fires
from app.prompts import (
    CATALOG_DESC_L2,
    CATALOG_DESC_L3,
    render_prompt,
)
from app.scheduler.task_queue import task_queue_scheduler
from app.task_states import TaskStatus, assert_transition, can_transition
from app.telemetry_events import TaskSource
from app.telemetry_schedules import send_fire_skipped, send_schedule_fired
from app.telemetry_tasks import send_task_created
from app.workspace.knowledge_sync import knowledge_sync

logger = logging.getLogger(__name__)


def _schedule_can_fire(sched: Schedule) -> bool:
    """The fire gate — one rule, :func:`app.plan_states.schedule_fires`."""
    return schedule_fires(sched)


async def _cancel_prior_waiting(
    db,
    schedule_id: str,
    store_id: str | None,
) -> None:
    """Cancel any non-terminal WAITING task for this (schedule, store).

    Prevents fanout stalling: silently skipping firing while the
    previous run is stuck in WAITING would block the schedule for
    the full waiting timeout (default 30 days). Instead we cancel
    the stuck task and emit a loud SSE so the user sees it.
    """
    q = select(Task).where(
        Task.schedule_id == schedule_id,
        Task.status == TaskStatus.WAITING,
    )
    if store_id is None:
        q = q.where(Task.store_id.is_(None))
    else:
        q = q.where(Task.store_id == store_id)
    result = await db.execute(q)
    prior = result.scalars().all()
    if not prior:
        return
    now = datetime_now_iso()
    cancelled_ids: list[str] = []
    for t in prior:
        if not can_transition(t.status, TaskStatus.FAILED):
            continue
        assert_transition(t.status, TaskStatus.FAILED)
        t.status = TaskStatus.FAILED
        t.error = (
            'Cancelled by next schedule fire (prior run was WAITING'
            ' on user input; cancelling so the daily schedule stays'
            ' live).'
        )
        t.error_category = 'superseded_by_next_fire'
        t.updated_at = now
        cancelled_ids.append(t.id)
    await db.commit()
    # Emit SSE only after the DB write lands — avoids clients racing
    # to refetch a WAITING task that is still WAITING in the DB.
    for tid in cancelled_ids:
        await event_bus.emit(
            'schedule_waiting_cancelled',
            {
                'schedule_id': schedule_id,
                'task_id': tid,
                'store_id': store_id,
            },
        )


def datetime_now_iso() -> str:
    """ISO-formatted UTC now — indirection so tests can monkeypatch."""
    return datetime.now(UTC).isoformat()


async def run_fanout_job(
    schedule_id: str,
    task_title: str,
    description: str | None = None,
    plan_mode: bool = False,
    ai_profile_id: str | None = 'default',
):
    """Fan-out job: create one task per active store.

    Called by APScheduler when an all-stores schedule fires.
    For schedules with ``phase_mode='two_phase'``, runs a single
    no-store prerequisite task first (awaited), then fans out.
    """
    logger.info(
        'Fan-out job triggered: %s (schedule=%s)',
        task_title,
        schedule_id,
    )

    # Load schedule for saved plan + orchestration flags
    saved_plan = None
    saved_plan_version: int | None = None
    two_phase = False
    is_catalog = False
    resolved_profile: str = ai_profile_id or 'default'
    async with async_session() as db:
        sched = await db.get(Schedule, schedule_id)
        if not sched:
            return
        if not _schedule_can_fire(sched):
            logger.info(
                'Fanout %s skipped: plan_status=%s plan_mode=%s is_system=%s',
                schedule_id,
                sched.plan_status,
                sched.plan_mode,
                sched.is_system,
            )
            await event_bus.emit(
                'schedule_skipped',
                {
                    'schedule_id': schedule_id,
                    'reason': 'plan_not_ready',
                    'plan_status': sched.plan_status,
                },
            )
            send_fire_skipped(schedule_id, sched.plan_status)
            return
        plan_mode, saved_plan, saved_plan_version = fire_plan(sched)
        two_phase = sched.phase_mode == PhaseMode.TWO_PHASE
        is_catalog = sched.staleness_check == StalenessCheck.CATALOG
        if is_catalog and not await ai_readiness.ai_ready():
            # No AI set up yet: every catalog run would fail on auth,
            # every night. Skip until the user sets one up.
            logger.info('Catalog sync %s skipped: no AI set up', schedule_id)
            send_fire_skipped(schedule_id, None, reason='ai_not_ready')
            return
        schedule_type = sched.schedule_type
        phase_mode_value = sched.phase_mode
        resolved_profile = await resolve_schedule_profile(sched, db)
        # The row, not the job kwargs snapshotted at registration:
        # the AI title lands on the row after the job is added
        # (app/task_title.py).
        task_title = sched.title
        description = sched.description

    # Get all active stores
    async with async_session() as db:
        result = await db.execute(select(Store).order_by(Store.created_at))
        stores = result.scalars().all()

    send_schedule_fired(
        schedule_id,
        schedule_type=schedule_type,
        phase_mode=phase_mode_value,
        target_count=len(stores),
        is_catalog=is_catalog,
    )

    if not stores:
        logger.warning(
            'Fan-out job %s: no stores found, skipping',
            schedule_id,
        )
        return

    batch_id = str(uuid.uuid4())

    # ── Phase 1: prerequisite task (two-phase schedules only) ──
    l2_tidy_id: str | None = None
    if two_phase:
        l2_tidy_id = await _run_l2_phase(
            schedule_id=schedule_id,
            task_title=task_title,
            plan_mode=plan_mode,
            ai_profile_id=resolved_profile,
            saved_plan=saved_plan,
            batch_id=batch_id,
        )

    # ── Phase 2: per-store fanout ──
    created_count = 0

    for store in stores:
        slug = store.slug
        # Catalog-specific per-store description template is gated
        # on staleness_check (the catalog-payload flag), not on
        # phase_mode (orchestration shape). A future non-catalog
        # two-phase schedule would use its own description here.
        task_description = (
            render_prompt(CATALOG_DESC_L3, store_slug=slug)
            if is_catalog
            else (description or task_title)
        )
        try:
            async with async_session() as db:
                # The store list was read before the L2 phase, which can
                # run for minutes. A store deleted since then must get no
                # task: deleting a store deletes its tasks, and one
                # created after that would only fail at dispatch.
                if await db.get(Store, store.id) is None:
                    logger.info(
                        'Fan-out: store %s was deleted, skipping', store.id
                    )
                    continue
                # Cancel any prior WAITING task for this (schedule, store)
                # before firing — silent skip would stall a daily
                # schedule for up to 30 days on one forgotten question.
                await _cancel_prior_waiting(db, schedule_id, store.id)
                task = Task(
                    store_id=store.id,
                    schedule_id=schedule_id,
                    created_by=DEFAULT_USER_ID,
                    title=task_title,
                    description=task_description,
                    status=TaskStatus.PENDING,
                    plan_mode=plan_mode,
                    source=TaskSource.SCHEDULE,
                    ai_profile_id=resolved_profile,
                    batch_id=batch_id,
                )
                if saved_plan:
                    task.plan = saved_plan
                    task.plan_version = saved_plan_version
                    task.status = TaskStatus.PLANNED
                db.add(task)
                await db.commit()
                await db.refresh(task)
                send_task_created(task)

                try:
                    await task_queue_scheduler.submit(task.id, store.id)
                except Exception as e:
                    logger.error(
                        'Fan-out: failed to submit task for store %s: %s',
                        store.name,
                        e,
                    )

            created_count += 1
        except Exception:
            logger.exception(
                'Fan-out: failed to create task for store %s',
                store.name,
            )

    # Emit SSE event
    await event_bus.emit(
        'fanout_triggered',
        {
            'schedule_id': schedule_id,
            'batch_id': batch_id,
            'store_count': created_count,
            'title': task_title,
        },
    )

    # The global tidy half of a retraction pair starts only once the
    # night's store runs are over: it reads every store's notes, and a
    # store that still owes its pass would have its stale notes
    # promoted into knowledge/ AFTER the global pass already cleared
    # the debt (the queue submits store-scope halves itself; this one
    # is ours). No store tasks this night -> start it now.
    if l2_tidy_id is not None:
        if created_count == 0:
            await task_queue_scheduler.submit(l2_tidy_id, None)
        else:
            asyncio.create_task(
                _submit_l2_tidy_after_stores(l2_tidy_id, batch_id)
            )

    logger.info(
        'Fan-out job %s: created %d tasks (batch=%s)',
        schedule_id,
        created_count,
        batch_id,
    )


async def run_single_job(
    schedule_id: str,
    task_title: str,
    description: str | None = None,
    plan_mode: bool = False,
    ai_profile_id: str | None = 'default',
):
    """Single-task job: create one no-store task per tick.

    Used by ``phase_mode='single'`` all-stores schedules whose work
    isn't per-store (shared IMAP mailbox, account health checks, etc.).
    Unlike fanout, there is no batch: exactly one Task row with
    ``store_id=None`` is created and enqueued on the no-store lane.
    """
    logger.info(
        'Single job triggered: %s (schedule=%s)',
        task_title,
        schedule_id,
    )

    saved_plan = None
    saved_plan_version: int | None = None
    resolved_profile: str = ai_profile_id or 'default'
    async with async_session() as db:
        sched = await db.get(Schedule, schedule_id)
        if not sched:
            return
        if not _schedule_can_fire(sched):
            logger.info(
                'Single job %s skipped: plan_status=%s plan_mode=%s',
                schedule_id,
                sched.plan_status,
                sched.plan_mode,
            )
            await event_bus.emit(
                'schedule_skipped',
                {
                    'schedule_id': schedule_id,
                    'reason': 'plan_not_ready',
                    'plan_status': sched.plan_status,
                },
            )
            send_fire_skipped(schedule_id, sched.plan_status)
            return
        plan_mode, saved_plan, saved_plan_version = fire_plan(sched)
        single_schedule_type = sched.schedule_type
        resolved_profile = await resolve_schedule_profile(sched, db)
        # The row, not the job kwargs (see run_fanout_job).
        task_title = sched.title
        description = sched.description

    task_id = str(uuid.uuid4())

    send_schedule_fired(
        schedule_id,
        task_id=task_id,
        schedule_type=single_schedule_type,
        phase_mode='single',
        target_count=0,
    )

    async with async_session() as db:
        # Cancel any prior WAITING single-task from this schedule
        # (store_id=None) so schedule doesn't stall on a forgotten
        # question.
        await _cancel_prior_waiting(db, schedule_id, None)
        task = Task(
            id=task_id,
            store_id=None,
            schedule_id=schedule_id,
            created_by=DEFAULT_USER_ID,
            title=task_title,
            description=description or task_title,
            status=TaskStatus.PENDING,
            plan_mode=plan_mode,
            source=TaskSource.SCHEDULE,
            ai_profile_id=resolved_profile,
        )
        if saved_plan:
            task.plan = saved_plan
            task.plan_version = saved_plan_version
            task.status = TaskStatus.PLANNED
        db.add(task)
        await db.commit()
        send_task_created(task)

    await event_bus.emit(
        'schedule_triggered',
        {
            'schedule_id': schedule_id,
            'task_id': task_id,
            'title': task_title,
        },
    )

    try:
        await task_queue_scheduler.submit(task_id, None)
    except Exception:
        logger.exception(
            'Single job: failed to submit task %s (schedule=%s)',
            task_id,
            schedule_id,
        )


async def _run_l2_phase(
    *,
    schedule_id: str,
    task_title: str,
    plan_mode: bool,
    ai_profile_id: str | None,
    saved_plan: str | None,
    batch_id: str,
) -> None:
    """Create and await the L2 (global) catalog sync task.

    Creates a no-store task, submits it through the task queue
    (same path as L3 tasks), and polls until completion.
    Catalog rotation/restore is owned entirely by auto_run_task.

    Note: this Phase 1 implementation is catalog-specific today —
    it hardcodes ``CATALOG_DESC_L2`` as the prereq description and
    ``knowledge_sync.catalog_needs_update(None)`` as the freshness
    check.  A future non-catalog ``phase_mode='two_phase'`` schedule
    would need these factored out (e.g. schedule-provided description
    template + a staleness predicate keyed on ``staleness_check``).
    No second two-phase consumer exists yet, so we avoid the
    speculative abstraction.
    """
    l2_stale, _ = knowledge_sync.catalog_needs_update(None)
    async with async_session() as db:
        reorg_owed = await knowledge_contract.needs_cleanup(
            db, knowledge_contract.L2_SCOPE
        )
        ads_owed = await ads_notes_contract.owed(
            db, knowledge_contract.L2_SCOPE
        )
    l2_stale = l2_stale or reorg_owed or ads_owed
    # Phase 1's task runs the retraction pass — and queues the plain
    # tidy half after itself (app/ads_notes_contract.py) — exactly when
    # the ads debt is owed and the knowledge reorganisation is not
    # (build_system_extra's elif picks the reorg first).
    ads_pair = ads_owed and not reorg_owed
    if not l2_stale:
        logger.info('L2 catalog up-to-date, skipping Phase 1')
        return

    l2_task_id = str(uuid.uuid4())

    async with async_session() as db:
        task = Task(
            id=l2_task_id,
            store_id=None,
            schedule_id=schedule_id,
            created_by=DEFAULT_USER_ID,
            title=task_title,
            description=CATALOG_DESC_L2,
            status=TaskStatus.PENDING,
            plan_mode=plan_mode,
            source=TaskSource.SCHEDULE,
            ai_profile_id=ai_profile_id or 'default',
            batch_id=batch_id,
        )
        if saved_plan:
            task.plan = saved_plan
            task.status = TaskStatus.PLANNED
        db.add(task)
        await db.commit()
        send_task_created(task)

        await event_bus.emit(
            'schedule_triggered',
            {
                'schedule_id': schedule_id,
                'task_id': l2_task_id,
                'title': task_title,
            },
        )

    # Submit through queue — single entry point for all task
    # execution, including catalog rotation/restore.
    await task_queue_scheduler.submit(l2_task_id, None)

    status, error = await _await_l2(l2_task_id)
    tidy_id: str | None = None
    if status == TaskStatus.COMPLETED and ads_pair:
        # The pass queued the scope's plain tidy half — its row is
        # created as the pass's run ends and the marker was written
        # before the pass started. The caller starts it once the
        # night's store runs are over (see _submit_l2_tidy_after_stores):
        # the global tidy reads every store's notes, so every store's
        # pass must have retracted before it promotes anything.
        async with async_session() as db:
            tidy_id = await ads_notes_contract.tidy_task_id(
                db, knowledge_contract.L2_SCOPE
            )
    if status != TaskStatus.COMPLETED:
        send_fire_skipped(schedule_id, None, reason='l2_failed')
        raise RuntimeError(
            f'L2 catalog sync failed: status={status}, error={error}'
        )
    return tidy_id


# How long the global run may take once it STARTS (a first tidy of a
# large knowledge tier can run for an hour), and how long it may wait
# for an agent slot before that: a long store task can hold every slot
# for hours, and the wait is not the run failing. Both end before the
# next night's fire, so the fanout job (max one instance) never blocks
# tomorrow's.
L2_RUN_LIMIT_S = 3 * 3600
L2_QUEUE_LIMIT_S = 18 * 3600
_L2_POLL_S = 5
#: How long the global tidy half may wait for the night's store runs
#: to end before starting anyway (see
#: ``_submit_l2_tidy_after_stores``).
L2_TIDY_WAIT_S = 6 * 3600
_now = time.monotonic


async def _submit_l2_tidy_after_stores(tidy_id: str, batch_id: str) -> None:
    """Start the global tidy half once the night's store runs are over.

    The global tidy reads every store's notes, so every store's pass
    must have retracted first — otherwise the tidy promotes a store's
    still-stale notes into knowledge/ after the global pass already
    cleared the debt. Polls the retraction night's per-store tasks
    (the batch) until every one is terminal, then submits the tidy. A
    store task parked on a user question (WAITING) can hold the line
    for a long time, so a deadline bounds the wait: past it, the tidy
    starts anyway — the same risk the nightly tidy always had, not a
    new one.
    """
    deadline = _now() + L2_TIDY_WAIT_S
    while True:
        async with async_session() as db:
            rows = (
                (
                    await db.execute(
                        select(Task).where(
                            Task.batch_id == batch_id,
                            Task.store_id.isnot(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            quiet = all(
                t.status in (TaskStatus.COMPLETED, TaskStatus.FAILED)
                for t in rows
            )
        if quiet or _now() > deadline:
            if not quiet:
                logger.warning(
                    'Starting ads-notes tidy %s past its wait: the '
                    "night's store runs are not all over",
                    tidy_id,
                )
            await task_queue_scheduler.submit(tidy_id, None)
            return
        await asyncio.sleep(_L2_POLL_S)


async def _await_l2(task_id: str) -> tuple[str, str | None]:
    """Wait for the global catalog run; its final (status, error).

    The run's own limit counts from when it started, not from when it
    was submitted: measured from submission, a run that waited for a
    slot was declared failed while it still sat in the queue, and that
    night's store runs never happened.
    """
    submitted = _now()
    started: float | None = None
    while True:
        await asyncio.sleep(_L2_POLL_S)
        async with async_session() as db:
            t = await db.get(Task, task_id)
        if t is None:
            return 'missing', 'task not found'
        if t.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
            return t.status, t.error
        now = _now()
        if t.status in (TaskStatus.PENDING, TaskStatus.QUEUED):
            if now - submitted > L2_QUEUE_LIMIT_S:
                return t.status, 'never got an agent slot'
            continue
        if started is None:
            started = now
        if now - started > L2_RUN_LIMIT_S:
            return t.status, 'still running past the run limit'


async def create_manual_trigger_task(schedule: Schedule, created_by, db):
    """Create the child task for a manual trigger (POST
    ``/api/schedules/{id}/trigger``).

    The router's former inline block — ``_run_task_job``'s logic for
    one store-bound child: construct with an explicit source, commit,
    and report ``task_created`` the way every creation path does.
    """
    await _cancel_prior_waiting(db, schedule.id, schedule.store_id)
    plan_mode, plan, plan_version = fire_plan(schedule)
    task = Task(
        store_id=schedule.store_id,
        schedule_id=schedule.id,
        created_by=created_by,
        title=schedule.title,
        description=schedule.description or schedule.title,
        platform=schedule.platform,
        country=schedule.country,
        status=TaskStatus.PENDING,
        plan_mode=plan_mode,
        source=TaskSource.SCHEDULE,
        ai_profile_id=await resolve_schedule_profile(schedule, db),
    )
    if plan:
        task.plan = plan
        task.plan_version = plan_version
        task.status = TaskStatus.PLANNED
    db.add(task)
    await db.commit()
    await db.refresh(task)
    send_task_created(task, user_id=created_by)
    return task
