"""
Task Queue Scheduler — concurrent per-store execution with session-aware scheduling.

Tasks run concurrently by default; only queued when they share the same platform
but target different countries (Ziniao country-switch constraint).

Scheduling rules:
- No running tasks for a store → RUN (start browser, dispatch)
- Session running, same platform+country OR different platform → RUN_IN_NEW_TAB
- Same platform, different country → QUEUE (Ziniao needs to switch country)
- Once a task is blocked by a country conflict, subsequent same-platform tasks
  for that store also wait until the conflict resolves.
- A child of a ``fanout_serial`` batch waits until every sibling created before
  it is done or paused (WAITING) — the batch's stores run one at a time.
"""

import asyncio
from datetime import UTC, datetime
import enum
import json
import logging

from sqlalchemy import select

from app import ads_notes_contract, task_owners
from app.browser.manager import browser_manager
from app.database import async_session
from app.events.bus import event_bus
from app.knowledge_contract import cleanup_scope
from app.models.browser_session import BrowserSession
from app.models.schedule import Schedule
from app.models.store import Store
from app.models.task import Task
from app.task_runner_auto import auto_run_task
from app.task_runner_exec import execute_planned_task, execute_woken_task
from app.task_states import TaskStatus
from app.telemetry_tasks import PipelinePhase

logger = logging.getLogger(__name__)


# In a serial batch, a sibling in one of these states is using the turn
# right now, whichever side of this task it sits on.
_HOLDS_SERIAL_TURN = (TaskStatus.DESIGNING, TaskStatus.RUNNING)
# An EARLIER sibling in one of these states is still waiting for its turn,
# and it gets it before this task does.
_AHEAD_IN_SERIAL_LINE = (
    TaskStatus.PENDING,
    TaskStatus.QUEUED,
    TaskStatus.PLANNED,
)


class ScheduleDecision(enum.Enum):
    RUN = 'run'
    RUN_IN_NEW_TAB = 'run_in_tab'
    QUEUE = 'queue'


class TaskQueueScheduler:
    def __init__(self):
        # store_id -> [task_id, ...]; None key = no-store tasks
        self._queues: dict[str | None, list[str]] = {}
        # store_id -> {task_id, ...}
        self._running_tasks: dict[str | None, set[str]] = {}
        self._lock = asyncio.Lock()
        self._tick_event = asyncio.Event()
        self._tick_task: asyncio.Task | None = None
        # Set while the server drains for an upgrade restart: nothing new
        # is dispatched, so the live agents can only go DOWN. Queued tasks
        # stay queued (and in the DB as QUEUED), which `_recover_from_db`
        # re-queues on the next boot — they lose nothing to the restart.
        self._dispatch_paused = False

    @property
    def is_running(self) -> bool:
        """True if the tick loop is active."""
        return self._tick_task is not None and not self._tick_task.done()

    def pause_dispatch(self) -> None:
        """Stop starting queued tasks (see ``app.upgrade_restart``)."""
        if not self._dispatch_paused:
            logger.info('Task dispatch paused: draining for a restart')
        self._dispatch_paused = True

    def resume_dispatch(self) -> None:
        """Undo :meth:`pause_dispatch`.

        Only for a pause that did not lead to a restart: the auto-update
        pause exists to close the window between "the server is idle"
        and "the update is applied", and if the second half turns out
        not to hold, queued work must go back to moving."""
        if self._dispatch_paused:
            logger.info('Task dispatch resumed: nothing to restart onto')
            self._dispatch_paused = False
        self._tick_event.set()

    async def start(self):
        """Recover state from DB and start the tick loop."""
        await self._recover_from_db()
        self._tick_task = asyncio.create_task(self._tick_loop())
        logger.info('TaskQueueScheduler started')

    async def stop(self):
        """Cancel the tick loop."""
        if self._tick_task:
            self._tick_task.cancel()
            try:
                await self._tick_task
            except asyncio.CancelledError:
                pass
            self._tick_task = None
        logger.info('TaskQueueScheduler stopped')

    async def submit(self, task_id: str, store_id: str | None):
        """Enqueue a task and signal the tick loop.

        Only sets status to QUEUED from the states that have no other
        meaning to the dispatcher — other states (e.g. PLANNED being
        submitted for execution) are left untouched so it can
        transition them correctly.

        FAILED is included because it is in ``STARTABLE``: the retry
        button (``POST /tasks/{id}/start``) accepts a failed task, but
        leaving the row FAILED here made retry a silent no-op — the
        task was enqueued and then dropped by ``_on_start``, which only
        spawns from PLANNED/QUEUED/RUNNING. Keep this set and
        ``STARTABLE`` in agreement.
        """
        async with self._lock:
            if store_id not in self._queues:
                self._queues[store_id] = []
            self._queues[store_id].append(task_id)

        # Only transition to QUEUED from states where it
        # makes sense.  PLANNED tasks stay PLANNED so
        # _approve_plan_request can transition them to
        # RUNNING correctly.
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if task and task.status in (
                TaskStatus.PENDING,
                TaskStatus.WAITING,
                TaskStatus.FAILED,
            ):
                task.status = TaskStatus.QUEUED
                # The previous run's error must not survive into this
                # one. It is a terminal-run artifact, and every consumer
                # reads it as current: the detail panel paints a red
                # banner from `task.error` with no status guard, and the
                # list sets `has_error` from it — so a retried task
                # rendered as "运行中" AND "任务已被用户停止。" at the
                # same time. Clearing it here (the single choke point
                # all launch paths route through) keeps the row
                # self-consistent instead of teaching each reader to
                # distrust the field. NOT a frontend fix: an agent may
                # legitimately set an error on a RUNNING task via
                # `set_task_error` (partial failure), so the view must
                # keep showing errors for active tasks.
                task.error = None
                task.error_category = None
                task.updated_at = datetime.now(UTC).isoformat()
                await db.commit()
                await event_bus.emit(
                    'task_update',
                    {
                        'task_id': task_id,
                        'status': TaskStatus.QUEUED,
                        'error': None,
                    },
                )

        self._tick_event.set()

    def _holds_locked(self, task_id: str) -> bool:
        """True if a lane has ``task_id`` queued or dispatched.

        Caller holds ``self._lock``.
        """
        return any(task_id in q for q in self._queues.values()) or any(
            task_id in r for r in self._running_tasks.values()
        )

    async def adopt_orphan(self, task_id: str, store_id: str | None) -> bool:
        """Put an orphaned task back in its lane, as a restart would.

        The same move ``_recover_from_db`` makes for every QUEUED row at
        boot — append to the lane and let ``_dispatch`` pick the
        launcher from the row — made for one row while the server runs.
        Re-checked under the lock against the lanes AND the launch
        holders (``app.task_owners``), so a task that is waiting its
        turn anywhere is never launched twice. Returns True when the
        task was adopted.
        """
        async with self._lock:
            if self._holds_locked(task_id) or task_owners.is_held(task_id):
                return False
            self._queues.setdefault(store_id, []).append(task_id)
        self._tick_event.set()
        return True

    async def cancel(self, task_id: str, store_id: str | None):
        """Remove a task from the queue (if still queued)."""
        async with self._lock:
            queue = self._queues.get(store_id, [])
            if task_id in queue:
                queue.remove(task_id)

    async def notify_task_complete(self, task_id: str, store_id: str | None):
        """Called when a task finishes (success or failure). Cleans up and signals tick."""
        async with self._lock:
            running = self._running_tasks.get(store_id, set())
            running.discard(task_id)

        # Update browser session tracking (store tasks only)
        if store_id:
            await self._update_session_tracking(store_id)

        self._tick_event.set()

    async def can_schedule(
        self, task_id: str, store_id: str | None
    ) -> ScheduleDecision:
        """Determine if a task can run now based on current store session state."""
        if not store_id:
            return ScheduleDecision.RUN

        if await self._serial_sibling_ahead(task_id):
            return ScheduleDecision.QUEUE

        running = self._running_tasks.get(store_id, set())
        if not running:
            return ScheduleDecision.RUN

        # Check session compatibility
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if not task:
                return ScheduleDecision.QUEUE

            result = await db.execute(
                select(BrowserSession).where(
                    BrowserSession.store_id == store_id
                )
            )
            session = result.scalar_one_or_none()

            # No platform/country on task = compatible with any session
            if not task.platform and not task.country:
                return ScheduleDecision.RUN_IN_NEW_TAB

            if not session or session.status != 'running':
                # No active browser session → no country
                # conflict possible, safe to run concurrently.
                return ScheduleDecision.RUN_IN_NEW_TAB

            task_platform = (task.platform or '').lower()
            task_country = (task.country or '').lower()
            session_platform = (session.current_platform or '').lower()
            session_country = (session.current_country or '').lower()

            if not session_platform and not session_country:
                return ScheduleDecision.RUN_IN_NEW_TAB

            # Different platform → concurrent (separate portals)
            if task_platform != session_platform:
                return ScheduleDecision.RUN_IN_NEW_TAB

            # Same platform, same country → concurrent
            # (CDPMuxProxy)
            if task_country == session_country:
                return ScheduleDecision.RUN_IN_NEW_TAB

            # Same platform, different country → queue
            # (Ziniao needs to switch country within the
            # platform profile)
            return ScheduleDecision.QUEUE

    async def _serial_sibling_ahead(self, task_id: str) -> bool:
        """True while this task must wait its turn in a serial batch.

        Two ways to have to wait:

        - **Any** sibling is running — earlier or later. An earlier child
          can come back after a later one started: WAITING and FAILED both
          release the line, and both return to the queue (a wake, an
          answered question, a retry). Checking only predecessors let that
          child run beside the later one.
        - An **earlier** sibling has not had its turn yet, so creation
          order is the order stores run in.

        Derived from the batch's rows on every tick, plus the dispatches
        this process has made but not yet seen reach RUNNING. So a
        restart needs no recovery: the RUNNING child is marked failed by
        ``_recover_from_db`` and the next one is free.

        WAITING does not hold the line. A child asking the user a
        question can sit there until the next fire cancels it — a month,
        for a monthly schedule — and it holds no agent while it waits.
        """
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if not task or not task.batch_id or not task.schedule_id:
                return False
            sched = await db.get(Schedule, task.schedule_id)
            if not sched or not sched.fanout_serial:
                return False
            earlier = (Task.created_at < task.created_at) | (
                (Task.created_at == task.created_at) & (Task.id < task.id)
            )
            siblings = (
                await db.execute(
                    select(Task.id).where(
                        Task.batch_id == task.batch_id,
                        Task.store_id.is_not(None),
                        Task.id != task.id,
                        Task.status.in_(_HOLDS_SERIAL_TURN)
                        | (earlier & Task.status.in_(_AHEAD_IN_SERIAL_LINE)),
                    )
                )
            ).all()
            if siblings:
                return True
            batch_ids = {
                tid
                for (tid,) in (
                    await db.execute(
                        select(Task.id).where(
                            Task.batch_id == task.batch_id,
                            Task.store_id.is_not(None),
                            Task.id != task.id,
                        )
                    )
                ).all()
            }
        async with self._lock:
            dispatched = set().union(*self._running_tasks.values())
        return bool(batch_ids & dispatched)

    async def _tick(self):
        """Process all store queues, dispatching tasks that can run."""
        if self._dispatch_paused:
            return
        async with self._lock:
            store_ids = list(self._queues.keys())

        for store_id in store_ids:
            async with self._lock:
                queue = self._queues.get(store_id, [])
                if not queue:
                    continue

            # Process queue: check head for scheduling eligibility
            while True:
                # Re-checked per task: a drain can begin at any await below.
                if self._dispatch_paused:
                    return
                async with self._lock:
                    queue = self._queues.get(store_id, [])
                    if not queue:
                        break
                    task_id = queue[0]

                decision = await self.can_schedule(task_id, store_id)

                if decision == ScheduleDecision.QUEUE:
                    # Head is blocked → entire store queue waits
                    break

                # RUN or RUN_IN_NEW_TAB → dispatch
                async with self._lock:
                    queue = self._queues.get(store_id, [])
                    if queue and queue[0] == task_id:
                        queue.pop(0)
                    else:
                        break
                    if store_id not in self._running_tasks:
                        self._running_tasks[store_id] = set()
                    self._running_tasks[store_id].add(task_id)

                await self._dispatch(task_id, store_id)

    async def _tick_loop(self):
        """Wait for signal or timeout, then run tick."""
        while True:
            try:
                await asyncio.wait_for(self._tick_event.wait(), timeout=10)
            except TimeoutError:
                pass
            self._tick_event.clear()
            try:
                await self._tick()
            except Exception:
                logger.exception('Error in task queue tick')

    async def _dispatch(self, task_id: str, store_id: str | None):
        """Start browser session if needed and launch task execution."""
        try:
            store = None
            is_wakeup = False

            async with async_session() as db:
                task = await db.get(Task, task_id)
                if task and task.wait_condition:
                    try:
                        cond = json.loads(task.wait_condition)
                        is_wakeup = 'woken_at' in cond
                    except (json.JSONDecodeError, TypeError):
                        pass

                if store_id:
                    store = await db.get(Store, store_id)
                    if not store:
                        logger.error(
                            'Store %s not found for task %s',
                            store_id,
                            task_id,
                        )
                        await self._mark_failed(task_id, 'Store not found')
                        async with self._lock:
                            self._running_tasks.get(store_id, set()).discard(
                                task_id
                            )
                        return
                    await browser_manager.write_browser_config_for_store(
                        store, db
                    )

            # Update session tracking with task's platform/country
            if store_id:
                await self._update_session_tracking_for_task(task_id, store_id)

            if is_wakeup:
                asyncio.create_task(
                    self._execute_woken_and_notify(task_id, store_id)
                )
            elif task and task.plan:
                asyncio.create_task(
                    self._execute_planned_and_notify(task_id, store_id)
                )
            else:
                asyncio.create_task(
                    self._auto_run_and_notify(task_id, store_id)
                )

        except Exception as e:
            logger.exception('Failed to dispatch task %s: %s', task_id, e)
            with PipelinePhase():
                await self._mark_failed(task_id, str(e))
            async with self._lock:
                self._running_tasks.get(store_id, set()).discard(task_id)
            self._tick_event.set()

    async def _auto_run_and_notify(self, task_id: str, store_id: str | None):
        """Run the full plan-then-execute pipeline."""
        try:
            async with async_session() as db:
                store = await db.get(Store, store_id) if store_id else None
            await auto_run_task(task_id, store)
            await self._submit_ads_tidy_if_due(task_id, store_id)
        except Exception:
            logger.exception('Task %s execution error', task_id)
        finally:
            await self.notify_task_complete(task_id, store_id)

    async def _submit_ads_tidy_if_due(
        self, task_id: str, store_id: str | None
    ) -> None:
        """Start the plain-tidy half an ads retraction pass queued.

        The pass's pipeline reserves the tidy's task id in the
        contract's marker BEFORE it runs and creates the tidy row as
        its run ends — this module, the one that may both import the
        runner and submit, starts it here, once the pass's coroutine
        (guard and restore included) has fully returned. Store-scope
        halves only: the global (L2) half is started by the fanout,
        after the night's store runs are over (its tidy reads every
        store's notes; a store that still owes its pass must retract
        first). Inert for every task that is not a retraction pass: no
        marker, or one naming a row that is not PENDING, returns
        without a submit.
        """
        try:
            scope = cleanup_scope(store_id)
            async with async_session() as db:
                tidy_id = await ads_notes_contract.tidy_task_id(db, scope)
            if not tidy_id or tidy_id == task_id:
                return
            async with async_session() as db:
                tidy = await db.get(Task, tidy_id)
                if tidy is None or tidy.status != TaskStatus.PENDING:
                    return
            if tidy.store_id is None:
                return
            logger.info('Starting ads-notes tidy %s (scope %s)', tidy_id, scope)
            await self.submit(tidy_id, store_id)
        except Exception:
            logger.warning(
                'Submitting the ads-notes tidy after %s failed',
                task_id,
                exc_info=True,
            )

    async def _execute_planned_and_notify(
        self, task_id: str, store_id: str | None
    ):
        """Execute a task that already has a plan."""
        try:
            async with async_session() as db:
                store = await db.get(Store, store_id) if store_id else None
            await execute_planned_task(task_id, store)
        except Exception:
            logger.exception('Planned task %s execution error', task_id)
        finally:
            await self.notify_task_complete(task_id, store_id)

    async def _execute_woken_and_notify(
        self, task_id: str, store_id: str | None
    ):
        """Execute a woken waiting task."""
        try:
            async with async_session() as db:
                store = await db.get(Store, store_id) if store_id else None
            await execute_woken_task(task_id, store)
        except Exception:
            logger.exception('Woken task %s execution error', task_id)
        finally:
            await self.notify_task_complete(task_id, store_id)

    async def _recover_from_db(self):
        """Rebuild state on startup: re-queue 'queued' tasks, mark 'running' as failed.

        Waiting tasks are left alone — the periodic checker will
        resume monitoring them once APScheduler starts.
        """
        async with async_session() as db:
            # Mark running/designing tasks as failed (agent gone
            # after restart). Do NOT touch waiting tasks — they
            # persist across restarts.
            result = await db.execute(
                select(Task).where(
                    Task.status.in_([
                        TaskStatus.RUNNING,
                        TaskStatus.DESIGNING,
                    ])
                )
            )
            for task in result.scalars().all():
                now_iso = datetime.now(UTC).isoformat()
                # An ACCEPTED deliverable means the work passed every
                # gate and was taken. The restart cut the transport, not
                # the job — so this is the same "stream drop, not a task
                # failure" case ``stall_reaper`` already distinguishes,
                # and it must be decided the same way here. The invariant
                # lived in one path only, so a restart recorded a
                # finished audit as a failure: a fully-drilled report,
                # accepted after 17 submissions, came back
                # status=failed / error_category=server_restart with its
                # accepted_result sitting intact in the same row. Told it
                # failed, the honest next move is to re-run hours of
                # browser work that is already done.
                if task.accepted_result:
                    logger.warning(
                        'Task %s was restarted after its deliverable was '
                        'accepted — marking COMPLETED (transport loss, '
                        'not a task failure)',
                        task.id,
                    )
                    task.status = TaskStatus.COMPLETED
                    if not task.result:
                        task.result = task.accepted_result
                    task.completed_at = now_iso
                else:
                    task.status = TaskStatus.FAILED
                    task.error = 'Server restarted while task was active'
                    task.error_category = 'server_restart'
                task.updated_at = now_iso

            # Re-queue tasks that were queued or pending
            # (pending tasks may have been left behind if server
            # restarted before auto_run_task picked them up)
            result = await db.execute(
                select(Task)
                .where(
                    Task.status.in_([
                        TaskStatus.QUEUED,
                        TaskStatus.PENDING,
                    ])
                )
                .order_by(Task.created_at)
            )
            for task in result.scalars().all():
                # store_id may be None — same reasoning as the PLANNED
                # recovery below: None is a valid lane key and _dispatch
                # handles a store-less task. Gating on store_id here
                # meant a no-store PENDING task had NO recovery path,
                # the third place (with create's defer_start and
                # /start) where "no store" silently meant "never runs".
                self._queues.setdefault(task.store_id, []).append(task.id)

            # Scheduled plan-mode tasks left in PLANNED (frozen plan
            # copied by the fanout/cron fire, awaiting a concurrency
            # slot) must ALSO resume — the dispatcher routes
            # PLANNED → execute_planned_task. Without this they were
            # ORPHANED across a restart: the in-memory queue is gone and
            # PLANNED wasn't otherwise recovered, so a scheduled task sat
            # at PLANNED forever. Only auto-executing SCHEDULED tasks
            # (schedule_id set) qualify; an interactive plan-mode task
            # (schedule_id NULL) is waiting for the user to press Run and
            # MUST stay PLANNED. A plan-only PLANNER at PLANNED (the
            # server died between saving its plan and handing it to
            # the schedule) must NOT be re-queued either: the dispatcher
            # would EXECUTE the plan it was only meant to write. The
            # plan reaper turns it into the schedule's proposal.
            planned = await db.execute(
                select(Task)
                .where(
                    Task.status == TaskStatus.PLANNED,
                    Task.schedule_id.is_not(None),
                    Task.is_plan_only.is_not(True),
                )
                .order_by(Task.created_at)
            )
            for task in planned.scalars().all():
                # store_id may be None (no-store / phase_mode='single'
                # schedule); the queue uses None as a valid lane key, so
                # append unconditionally — else a no-store scheduled task
                # is left orphaned at PLANNED across a restart.
                self._queues.setdefault(task.store_id, []).append(task.id)

            # Reset all browser sessions to idle
            result = await db.execute(select(BrowserSession))
            for session in result.scalars().all():
                session.status = 'idle'
                session.current_platform = None
                session.current_country = None
                session.active_tab_count = 0
                session.cdp_port = None
                session.chrome_pid = None
                session.updated_at = datetime.now(UTC).isoformat()

            await db.commit()

        queued_count = sum(len(q) for q in self._queues.values())
        if queued_count:
            logger.info(f'Recovered {queued_count} queued tasks from DB')
            self._tick_event.set()

    async def _update_session_tracking(self, store_id: str):
        """Update browser session tracking fields based on currently running tasks."""
        async with self._lock:
            running = self._running_tasks.get(store_id, set())

        async with async_session() as db:
            result = await db.execute(
                select(BrowserSession).where(
                    BrowserSession.store_id == store_id
                )
            )
            session = result.scalar_one_or_none()
            if not session:
                return

            if not running:
                session.current_platform = None
                session.current_country = None
                session.active_tab_count = 0
            else:
                session.active_tab_count = len(running)

            session.updated_at = datetime.now(UTC).isoformat()
            await db.commit()

    async def _update_session_tracking_for_task(
        self, task_id: str, store_id: str
    ):
        """Set session platform/country from the task being dispatched."""
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if not task:
                return

            result = await db.execute(
                select(BrowserSession).where(
                    BrowserSession.store_id == store_id
                )
            )
            session = result.scalar_one_or_none()
            if not session:
                return

            # Only set platform/country if the task specifies them and session has none
            if task.platform and not session.current_platform:
                session.current_platform = task.platform
            if task.country and not session.current_country:
                session.current_country = task.country

            async with self._lock:
                running = self._running_tasks.get(store_id, set())
            session.active_tab_count = len(running)
            session.updated_at = datetime.now(UTC).isoformat()
            await db.commit()

    async def _mark_failed(self, task_id: str, error: str):
        """Mark a task as failed."""
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if task:
                task.status = TaskStatus.FAILED
                task.error = error
                task.updated_at = datetime.now(UTC).isoformat()
                await db.commit()

        await event_bus.emit(
            'task_update',
            {
                'task_id': task_id,
                'status': TaskStatus.FAILED,
                'error': error,
            },
        )


# Singleton
task_queue_scheduler = TaskQueueScheduler()
