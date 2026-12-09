import asyncio
from datetime import UTC, datetime
import logging
import uuid

from app import ads_notes_contract, knowledge_contract
from app.ai.claude_backend_manager import agent_manager
from app.ai.profiles import DEFAULT_PROFILE_ID
from app.ai.turn_hold_budget import reset_ledger
from app.browser.manager import browser_manager
from app.database import async_session
from app.email.access import MailboxAccess, mailboxes_for
from app.env_options import Options
from app.errors import launch_error_category
from app.events.bus import event_bus
from app.knowledge_contract import L2_SCOPE, cleanup_scope
from app.models.schedule import Schedule
from app.models.schedule_constants import StalenessCheck
from app.models.store import Store
from app.models.task import Task
from app.plan_states import plan_auto_accepted
from app.prompts import (
    CATALOG_DESC_L2,
    CATALOG_DESC_L3,
    render_prompt,
)
from app.routers.dida365_oauth import refresh_token_if_needed
from app.store_metadata import sync_store_metadata
from app.sync import jobs as sync_jobs
from app.sync.scheduler import sync_scheduler
from app.task_finalize import (
    check_parent_after_run,
    finalize_terminal_state as _finalize_terminal_state,
)
from app.task_owners import holds_task
from app.task_runner import (
    TaskHeader,
    build_system_extra,
    maybe_inject_pending_answers,
)
from app.task_session_lifecycle import (
    wait_for_session_with_retry,
)
from app.task_states import (
    TaskStatus,
    can_transition,
)
from app.task_status_cas import transition_if
from app.telemetry_events import TaskSource
from app.telemetry_harness import send_cleanup_finished
from app.telemetry_tasks import send_task_created
from app.workspace import agent_files, catalog_index, corrections
from app.workspace.actor import clear_request_actor
from app.workspace.knowledge_sync import knowledge_sync
from app.workspace.manager import workspace_manager

logger = logging.getLogger(__name__)


async def create_ads_tidy_task(
    pass_task_id: str, tidy_task_id: str, store: Store | None
) -> Task:
    """Create the plain-tidy half of a retraction pair, PENDING.

    A sibling of the pass's task — same schedule, store, profile,
    batch and description an ordinary catalog-sync task of that scope
    gets — so the run is exactly what an install owing nothing would
    execute.
    Submitted by the queue (not here): this module cannot import the
    queue without an import cycle, and the queue must only start the
    tidy once the pass's coroutine — snapshot, guard and restore
    included — has fully returned.
    """
    async with async_session() as db:
        pass_task = await db.get(Task, pass_task_id)
        if pass_task is None:
            raise ValueError(f'pass task {pass_task_id} not found')
        description = (
            CATALOG_DESC_L2
            if pass_task.store_id is None
            else render_prompt(
                CATALOG_DESC_L3, store_slug=store.slug if store else ''
            )
        )
        tidy = Task(
            id=tidy_task_id,
            store_id=pass_task.store_id,
            schedule_id=pass_task.schedule_id,
            created_by=pass_task.created_by,
            title=pass_task.title,
            description=description,
            status=TaskStatus.PENDING,
            plan_mode=False,
            source=TaskSource.SCHEDULE,
            ai_profile_id=pass_task.ai_profile_id or DEFAULT_PROFILE_ID,
            # The night's batch, so the global tidy half's waiter (and
            # the batch's UI) sees this run as part of the same night.
            batch_id=pass_task.batch_id,
        )
        db.add(tidy)
        await db.commit()
        await db.refresh(tidy)
    send_task_created(tidy)
    return tidy


@holds_task
async def auto_run_task(task_id: str, store: Store | None):
    """Background pipeline: single plan_then_execute session.

    Uses native plan mode: agent plans in read-only mode, calls
    ExitPlanMode, backend captures plan and auto-approves (or
    waits for user if interactive), then agent executes in
    the same session with full permissions.

    Launched as a background asyncio task from create_task().
    Multiple tasks for the same store can run concurrently
    with CDP-level isolation via CDPMuxProxy.
    """
    # A new turn — the turn hold's budget starts over here and
    # nowhere else. See reset_ledger.
    reset_ledger(task_id)
    catalog_backups: dict = {}
    # (store slug or None, l2, l3): rotated once the slot is taken.
    catalog_rotation: tuple[str | None, bool, bool] | None = None
    cleanup_pending: str | None = None
    # The ads-notes retraction pass this scope owes, if any
    # (app/ads_notes_contract.py) — same lifetime as cleanup_pending.
    ads_pending: str | None = None
    ads_snapshot: dict[str, str] | None = None
    # This run is the plain-tidy half of a retraction pair (its id was
    # reserved by the pass), or — on the pass itself — the id reserved
    # for the tidy half this pass will queue.
    ads_tidy = False
    ads_tidy_id: str | None = None
    schedule: Schedule | None = None
    try:
        # Check task wasn't cancelled while queued.  Also load the
        # Schedule (if any) in the same session — reused for the
        # staleness gate below and for prompt assembly, so we pay
        # at most one Schedule lookup per task.
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if not task or task.status not in (
                TaskStatus.PENDING,
                TaskStatus.QUEUED,
            ):
                return
            if task.schedule_id:
                schedule = await db.get(Schedule, task.schedule_id)

        # 0. Write MCP config (no browser start — agent does that lazily).
        # Store tasks get their per-store wrapper; no-store tasks get the
        # store-less "web" wrapper. Also query linked email addresses.
        store_emails: list[MailboxAccess] = []
        async with async_session() as db:
            await browser_manager.write_task_browser_config(store, db)
            if store:
                store_emails = await mailboxes_for(db, store.id)

        # 1. Join any remote sync still in flight before reading the
        # skills/knowledge trees. The central sync scheduler owns the
        # polling now (app/sync/jobs.py) — a task launch neither
        # triggers one nor waits for the network. Local package sync
        # runs once at startup (main.py lifespan).
        await sync_scheduler.ready(
            (
                sync_jobs.KNOWLEDGE_JOB,
                sync_jobs.SKILLS_JOB,
            ),
            timeout=Options.SYNC_READY_TIMEOUT_S.get_float(),
        )

        # 1c. Catalog sync: staleness check + rotation
        # Driven by the schedule's staleness_check flag.
        if (
            schedule is not None
            and schedule.staleness_check == StalenessCheck.CATALOG
        ):
            # A scope still owing the one-time knowledge cleanup runs
            # even when its catalog is current (app/knowledge_contract).
            # A scope owing the ads-notes retraction pass runs too — but
            # only when the knowledge cleanup is not owed: the reorg
            # prompt takes the run (build_system_extra's elif), and a
            # guard snapshot around a reorg run would roll the reorg
            # back. The ads debt simply waits a night.
            scope = cleanup_scope(task.store_id)
            # The plain-tidy half of a retraction pair: its id was
            # reserved by the pass that just ran; the retraction is not
            # this run's job (a still-kept debt retries tomorrow).
            async with async_session() as db:
                ads_tidy = (
                    await ads_notes_contract.tidy_task_id(db, scope) == task_id
                )
                if await knowledge_contract.needs_cleanup(db, scope):
                    cleanup_pending = scope
                elif not ads_tidy and await ads_notes_contract.owed(db, scope):
                    ads_pending = scope
            if ads_pending is not None:
                # The byte-identical guarantee is checked, not promised:
                # the tier as it stands now is the yardstick the
                # completed pass is diffed against (app/ads_notes_contract).
                ads_snapshot = await asyncio.to_thread(
                    ads_notes_contract.snapshot_tier,
                    store.slug if store else None,
                )
                # Reserve the plain-tidy half's id BEFORE this pass
                # runs: the queue (store halves) and the L2 fanout
                # (the global half, after the night's store runs) read
                # it to start that run without racing this run's end.
                ads_tidy_id = str(uuid.uuid4())
                async with async_session() as db:
                    await ads_notes_contract.mark_tidy_due(
                        db, ads_pending, ads_tidy_id
                    )
                    await db.commit()
            if task.store_id is None:
                # L2: global catalog only
                l2_stale, _ = knowledge_sync.catalog_needs_update(None)
                l2_stale = l2_stale or cleanup_pending is not None
                l2_stale = l2_stale or ads_pending is not None
                l2_stale = l2_stale or ads_tidy
                if not l2_stale:
                    async with async_session() as db:
                        task = await db.get(Task, task_id)
                        if task:
                            task.status = TaskStatus.COMPLETED
                            task.result = 'L2 catalog already up-to-date'
                            task.completed_at = datetime.now(UTC).isoformat()
                            task.updated_at = task.completed_at
                            await db.commit()
                            await event_bus.emit(
                                'task_update',
                                {
                                    'task_id': task_id,
                                    'status': TaskStatus.COMPLETED,
                                },
                            )
                    return
                catalog_rotation = (None, True, False)
            else:
                # L3: per-store catalog only
                store_slug = store.slug
                _, l3_stale = knowledge_sync.catalog_needs_update(
                    store_slug,
                )
                l3_stale = l3_stale or cleanup_pending is not None
                l3_stale = l3_stale or ads_pending is not None
                l3_stale = l3_stale or ads_tidy
                if not l3_stale:
                    async with async_session() as db:
                        task = await db.get(Task, task_id)
                        if task:
                            task.status = TaskStatus.COMPLETED
                            task.result = 'L3 catalog already up-to-date'
                            task.completed_at = datetime.now(UTC).isoformat()
                            task.updated_at = task.completed_at
                            await db.commit()
                            await event_bus.emit(
                                'task_update',
                                {
                                    'task_id': task_id,
                                    'status': TaskStatus.COMPLETED,
                                },
                            )
                    return
                catalog_rotation = (store_slug, False, True)

        # 2. Start session: auto mode or plan_then_execute
        # Re-read task to get current fields; status transition is
        # deferred to on_start (after the concurrency semaphore is
        # acquired) so queued tasks stay PENDING until they truly
        # start.
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if not task or task.status not in (
                TaskStatus.PENDING,
                TaskStatus.QUEUED,
            ):
                return

        h = TaskHeader.DESIGN if task.plan_mode else TaskHeader.AUTO
        bundle = await build_system_extra(
            task,
            store,
            header=h,
            store_emails=store_emails,
            schedule=schedule,
        )

        # If this run is resuming a WAITING task that the operator
        # answered via the UI, inject their answers as the user turn
        # and clear the wait_condition so a subsequent re-queue
        # doesn't re-deliver the same stale answers. The resumed
        # session (task.session_id -> `claude --resume`) already has
        # the AskUserQuestion tool call in its transcript, so the
        # agent just needs the answers delivered as a follow-up turn.
        bundle = await maybe_inject_pending_answers(task_id, bundle)

        async def _on_start() -> bool:
            """Transition status after concurrency slot acquired.

            Compare-and-set (``transition_if``): a stop/abort that
            failed the row while this launch waited must win, not be
            overwritten by a read-then-write that saw ``pending``.
            """
            to = TaskStatus.DESIGNING if task.plan_mode else TaskStatus.RUNNING
            extra = (
                {}
                if task.plan_mode
                else {'started_at': datetime.now(UTC).isoformat()}
            )
            async with async_session() as db2:
                moved = await transition_if(
                    db2,
                    task_id,
                    (TaskStatus.PENDING, TaskStatus.QUEUED),
                    to,
                    **extra,
                )
            if not moved:
                return False
            if catalog_rotation is not None:
                # Rotated only now that the slot is held: a catalog run
                # can wait hours for one, and every task launched
                # meanwhile still needs the catalog it reads first.
                nonlocal catalog_backups
                slug, l2, l3 = catalog_rotation
                catalog_backups = await asyncio.to_thread(
                    knowledge_sync.rotate_catalogs,
                    slug,
                    l2_stale=l2,
                    l3_stale=l3,
                    task_id=task_id,
                )
            await event_bus.emit(
                'task_update', {'task_id': task_id, 'status': to}
            )
            return True

        await refresh_token_if_needed()
        # Resume when a prior session exists for this task — e.g.
        # WAITING → QUEUED flow where the operator just answered a
        # pending AskUserQuestion. Harmless when session_id is null
        # (the backend no-ops the resume flag in that case).
        resume_existing_session = bool(task.session_id)
        started = await agent_manager.run(
            task_id,
            bundle.prompt,
            system_extra=bundle.system_extra,
            mode=bundle.mode,
            profile_id=task.ai_profile_id or DEFAULT_PROFILE_ID,
            no_store=not store,
            # One rule for every launch path: a planner only hands its
            # plan to the schedule as a proposal, non-plan-mode tasks
            # have nothing to review, and everything else waits for a
            # human (see plan_auto_accepted). Nothing reads the plan's
            # wording here: the fanout no-sub-tasks rule is enforced on
            # the action, at POST /api/tasks.
            auto_approve_plan=plan_auto_accepted(task, schedule),
            store_slug=(store.slug if store else None),
            on_start=_on_start,
            resume=resume_existing_session,
            persist_prompt=not bundle.answered,
        )
        if not started:
            return

        # Wait for the session and finalize status. Shared with
        # follow-up paths (see `finalize_followup_session` below).
        # `wait_for_session_with_retry` transparently retries when
        # Claude Code rejects a `--resume` session_id — old design
        # did this inside `claude_backend_manager._release_on_done`,
        # but that raced with this finalizer.
        my_session = await wait_for_session_with_retry(
            task_id, agent_manager.get_session(task_id)
        )
        if my_session is None:
            return

        # Guard + DESIGNING handling are in `_finalize_terminal_state`
        # below; bail out here only to skip the knowledge-commit /
        # metadata-sync side effects when the task is already terminal
        # (user stop, retry reset, etc.).
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if not task or task.status not in {
                TaskStatus.RUNNING,
                TaskStatus.DESIGNING,
            }:
                return

        # 5b. Commit any knowledge changes from the agent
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

        # 5c. Sync store metadata.json → DB
        if store:
            async with async_session() as db_meta:
                await sync_store_metadata(store.id, db_meta, task_id)

        # 6. Re-check supersession before terminal writes — the
        #    awaits above (knowledge commit, metadata sync) may
        #    have yielded long enough for a retry to start.
        if agent_manager.get_session(task_id) is not my_session:
            return

        # 6b. The index must be whole BEFORE the task says it is done
        # (the finally block reconciles both paths, but it runs after
        # the status flip): a completed catalog run whose catalog
        # still misses rows hides knowledge from every later task
        # that starts — or every test that polls — in the gap
        # (observed: the knowledge-cleanup e2e polled status,
        # returned, and read a mid-reconcile catalog). The finally's
        # own call becomes a no-op here (reconcile is idempotent)
        # and stays the coverage for a FAILED run.
        if catalog_rotation is not None:
            await _reconcile_catalog_index(
                task_id,
                catalog_rotation[0],
                reorg=cleanup_pending is not None,
            )

        # 7. Terminal transition (shared with follow-up path).
        await _finalize_terminal_state(task_id, my_session)

    except Exception as e:
        logger.exception('Auto-run pipeline failed for task %s: %s', task_id, e)
        try:
            async with async_session() as db:
                task = await db.get(Task, task_id)
                if task and can_transition(task.status, TaskStatus.FAILED):
                    # Still pending/queued: the agent never ran, so the
                    # cause is this machine (CLI or uv missing, the
                    # workspace not preparable), and it gets a category
                    # the frontend explains instead of the raw text.
                    never_ran = task.status in (
                        TaskStatus.PENDING,
                        TaskStatus.QUEUED,
                    )
                    task.status = TaskStatus.FAILED
                    task.error = str(e)
                    task.error_category = (
                        launch_error_category(e)
                        if never_ran
                        else getattr(e, 'category', None)
                    )
                    task.updated_at = datetime.now(UTC).isoformat()
                    await db.commit()
                    await event_bus.emit(
                        'task_update',
                        {
                            'task_id': task_id,
                            'status': TaskStatus.FAILED,
                            'error': task.error,
                            'error_category': task.error_category,
                        },
                    )
        except Exception:
            logger.exception(
                'Failed to update task %s status after error',
                task_id,
            )
    finally:
        if cleanup_pending is not None:
            # Recorded only on COMPLETED: a failed run (out of credits, a
            # crash) leaves the scope owing, so the next catalog sync
            # runs the reorganisation again.
            tier = 'l2' if cleanup_pending == L2_SCOPE else 'l3'
            try:
                cleaned = False
                async with async_session() as db_kc:
                    t = await db_kc.get(Task, task_id)
                    if t and t.status == TaskStatus.COMPLETED:
                        await knowledge_contract.mark_cleaned(
                            db_kc, cleanup_pending
                        )
                        await db_kc.commit()
                        cleaned = True
                send_cleanup_finished(
                    task_id, tier, 'cleaned' if cleaned else 'failed'
                )
            except Exception:
                send_cleanup_finished(task_id, tier, 'failed')
                logger.warning(
                    'Recording knowledge cleanup failed for %s',
                    task_id,
                    exc_info=True,
                )
        if ads_pending is not None:
            # Same rule as the knowledge cleanup: recorded only on
            # COMPLETED, so a failed run leaves the scope owing its
            # ads-notes retraction pass and the next catalog sync
            # retries it. And the pass is only accepted when the guard
            # finds no changed line a retraction entry fails to account
            # for — otherwise the tier rolls back to its snapshot and
            # the scope stays owing, with the refused lines logged.
            slug = store.slug if store else None
            try:
                violations: list[str] = []
                completed = False
                async with async_session() as db_ads:
                    t = await db_ads.get(Task, task_id)
                    completed = bool(t and t.status == TaskStatus.COMPLETED)
                    if completed:
                        if ads_snapshot is not None:
                            violations = await asyncio.to_thread(
                                ads_notes_contract.guard_violations,
                                ads_snapshot,
                                slug,
                            )
                        if not violations:
                            await ads_notes_contract.mark_cleaned(
                                db_ads, ads_pending
                            )
                            await db_ads.commit()
                if not completed:
                    # A failed run may have edited files halfway: the
                    # scope stays owing and the tier goes back to its
                    # snapshot, same as the catalog rotation does.
                    await asyncio.to_thread(
                        ads_notes_contract.restore_tier,
                        ads_snapshot,
                        slug,
                    )
                elif violations:
                    await asyncio.to_thread(
                        ads_notes_contract.restore_tier,
                        ads_snapshot,
                        slug,
                    )
                    logger.warning(
                        'Ads-notes retraction pass for %s changed lines '
                        'no retraction entry accounts for; tier restored, '
                        'scope stays owing. Refused: %s',
                        ads_pending,
                        '; '.join(violations[:10]),
                    )
            except Exception:
                logger.warning(
                    'Recording ads-notes cleanup failed for %s',
                    task_id,
                    exc_info=True,
                )
        if ads_pending is not None and ads_tidy_id is not None:
            # The pass has ended — completed, restored or failed — so
            # the scope's normal tidy follows now, as its own run:
            # never combined with the pass (the guard would roll the
            # tidy's legitimate edits back), and never skipped (the
            # scope is not worse off than an install owing nothing,
            # whatever the pass did). Only the row is created here;
            # the queue submits it once this coroutine has fully
            # returned (TaskQueueScheduler reads the reserved id).
            try:
                await create_ads_tidy_task(task_id, ads_tidy_id, store)
            except Exception:
                logger.warning(
                    'Queueing the ads-notes tidy for %s failed',
                    ads_pending,
                    exc_info=True,
                )
        if ads_tidy:
            # The tidy half's run has ended: the reservation it ran
            # under is spent.
            try:
                async with async_session() as db_tidy:
                    await ads_notes_contract.clear_tidy_due(
                        db_tidy, cleanup_scope(task.store_id)
                    )
                    await db_tidy.commit()
            except Exception:
                logger.warning(
                    'Clearing the ads-notes tidy marker failed for %s',
                    task_id,
                    exc_info=True,
                )
        if catalog_backups:
            try:
                async with async_session() as db_cat:
                    t = await db_cat.get(Task, task_id)
                    done = t is not None and t.status == TaskStatus.COMPLETED
                await asyncio.to_thread(
                    knowledge_sync.cleanup_catalog_backups
                    if done
                    else knowledge_sync.restore_catalogs,
                    catalog_backups,
                )
            except Exception:
                logger.warning(
                    'Catalog backup cleanup failed for %s',
                    task_id,
                    exc_info=True,
                )
        # After the old catalog is back (a failed run) or the new one kept:
        # either way the files may have moved, and the index must match.
        if catalog_rotation is not None:
            await _reconcile_catalog_index(
                task_id,
                catalog_rotation[0],
                reorg=cleanup_pending is not None,
            )
        # If this task has a parent waiting on children, check
        # whether all siblings are now terminal.
        await check_parent_after_run(task_id)


async def _reconcile_catalog_index(
    task_id: str, slug: str | None, *, reorg: bool = False
) -> None:
    """After a catalog run ends — completed or not — make its catalogs
    index exactly the files on disk (app/workspace/catalog_index.py): a
    tidy that moved or deleted a file after writing the catalog, a
    catalog the model left incomplete, or a run that failed halfway
    after moving files (its old catalog restored), must not hide
    knowledge from every later task.

    A run reconciles its own tier's catalog. A store's run cannot
    write ``knowledge/`` (``knowledge_contract.tier_error``) — except
    the one-time reorganisation's correction appends, and that
    exception is exactly what *reorg* says this run owed: then it may
    have added shared files, so it reconciles the shared catalog and
    every store's too (observed live: reorg appends created two
    correction files after the L2 catalog was written, leaving it
    without their rows). Outside that window nothing else reconciles
    the shared tier from a store run, and a changed L2 catalog reaches
    each store through that store's own run: a change in the L2 rows
    makes every L3 stale (``knowledge_sync.catalog_needs_update``
    compares the rows the store catalog carries against the shared
    catalog's), so the next sync runs the store, whose catalog write
    assembles the current L2 rows
    (``catalog_validation.assemble_store_catalog``)."""
    root = workspace_manager.root
    async with async_session() as db:
        t = await db.get(Task, task_id)
        done = t is not None and t.status == TaskStatus.COMPLETED
    if done and slug is None:
        # The global tidy re-read every correction it was asked to:
        # record where their shipped targets stand now.
        await asyncio.to_thread(corrections.record_checked, root)
    tiers: list[str | None] = [slug] if slug is not None else [None]
    if reorg and slug is not None:
        # The shared catalog first (the row a store copies comes from
        # it), then its own, then every other store's: what this run
        # appended to knowledge/ is a row each of them carries. A
        # store whose run is still going has its catalog moved aside
        # and is skipped — its own run reconciles when it ends.
        others = await asyncio.to_thread(
            lambda: (
                sorted(
                    p.name
                    for p in (root / 'stores').iterdir()
                    if p.is_dir()
                    and p.name != slug
                    and (p / 'CATALOG.md').exists()
                )
                if (root / 'stores').is_dir()
                else []
            )
        )
        tiers = [None, slug, *others]
    for tier in tiers:
        rel = (
            'knowledge/CATALOG.md'
            if tier is None
            else f'stores/{tier}/CATALOG.md'
        )
        try:
            async with agent_files.path_lock(rel):
                added, dropped = await asyncio.to_thread(
                    catalog_index.reconcile, root, tier
                )
        except Exception:
            logger.warning('Catalog reconcile failed: %s', rel, exc_info=True)
            continue
        if added or dropped:
            logger.info(
                'Catalog %s reconciled after %s: +%s -%s',
                rel,
                task_id,
                added,
                dropped,
            )
            await workspace_manager._auto_commit(f'Reconcile {rel}')
    if done:
        await asyncio.to_thread(catalog_index.mark_reviewed, root, slug)


async def finalize_followup_session(task_id: str, store: Store | None):
    """Finalize a follow-up session's status outside `auto_run_task`.

    Follow-ups spawned via POST /tasks/{id}/messages call
    `agent_manager.run()` directly rather than going through
    `auto_run_task`, so nothing transitioned `task.status` from
    RUNNING / DESIGNING to COMPLETED / FAILED after the new session
    ended.  This helper is scheduled as a background task by
    `tasks_conversation.py` right after it starts a follow-up
    session; it waits for that session to finish and then runs the
    same terminal-state logic as `auto_run_task`.

    Skipped fast-paths (not applicable to follow-ups):
    - Catalog staleness check (catalog-sync tasks don't use
      /messages follow-ups).
    - The DESIGNING-without-plan branch (follow-ups re-enter via
      the Plan rejected path, which `execute_planned_task` owns
      after approve; the standalone case is not reachable here).
    """
    # This coroutine owns a "Knowledge update after task" commit; like
    # the orchestrators (which clear via reset_ledger), its work is the
    # task AGENT's, never whoever's request happened to spawn it.
    clear_request_actor()
    initial_session = agent_manager.get_session(task_id)
    if initial_session is None:
        return
    try:
        my_session = await wait_for_session_with_retry(task_id, initial_session)
        if my_session is None:
            return

        # Bail on user-initiated stops that already wrote FAILED,
        # and on retries that reset status to PENDING / QUEUED.
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if not task or task.status not in {
                TaskStatus.RUNNING,
                TaskStatus.DESIGNING,
            }:
                return

        # Knowledge commit + per-store metadata sync.  Same as the
        # §5b / §5c block in `auto_run_task`.  Errors are logged,
        # never fatal — the terminal transition below must still run.
        try:
            async with async_session() as db:
                task = await db.get(Task, task_id)
            if task:
                await workspace_manager._auto_commit(
                    f'Knowledge update after task: {task.title}'
                )
        except Exception as e:
            logger.warning(
                'Knowledge commit after follow-up %s failed: %s',
                task_id,
                e,
            )
        if store:
            try:
                async with async_session() as db_meta:
                    await sync_store_metadata(store.id, db_meta)
            except Exception:
                logger.debug(
                    'Store metadata sync after follow-up %s failed',
                    task_id,
                    exc_info=True,
                )

        # Re-check supersession before terminal writes — the awaits
        # above may have yielded long enough for another retry /
        # follow-up to start.
        if agent_manager.get_session(task_id) is not my_session:
            return

        # This follow-up finalize IS the owner of the terminal
        # transition — the /messages follow-up path has no
        # execute_planned_task — so tell _finalize_terminal_state not to
        # defer plan-mode completion to that (absent) owner.
        await _finalize_terminal_state(task_id, my_session, is_followup=True)
    except Exception as e:
        logger.exception(
            'Follow-up finalize failed for task %s: %s',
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
                'Failed to update task %s status after finalize error',
                task_id,
            )
    finally:
        # A follow-up turn's end re-checks the parent just like
        # auto_run_task's finally does — see check_parent_after_run.
        await check_parent_after_run(task_id)
