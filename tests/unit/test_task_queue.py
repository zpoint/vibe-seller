"""Unit tests for TaskQueueScheduler — submit, dispatch, recovery,
and can_schedule scheduling decisions."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.ai.claude_backend_manager import ClaudeCodeBackend
from app.models.base import Base
from app.models.browser_session import BrowserSession
from app.models.store import Store
from app.models.task import Task
from app.scheduler.task_queue import ScheduleDecision, TaskQueueScheduler
from app.task_finalize import stop_agents_for_shutdown
from app.task_states import TaskStatus

pytestmark = pytest.mark.unit


@pytest.fixture
async def db_session():
    """In-memory SQLite for isolated queue tests."""
    engine = create_async_engine(
        'sqlite+aiosqlite://',
        connect_args={'check_same_thread': False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    maker = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    yield maker

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
async def store_and_task(db_session):
    """Create a store + task for queue tests."""

    async def _create(
        task_id='task-1',
        status=TaskStatus.PENDING,
        plan_mode=False,
        plan=None,
        platform=None,
        country=None,
        schedule_id=None,
        store_id='store-1',
        is_plan_only=False,
        plan_approved_at=None,
    ):
        async with db_session() as db:
            # Only create store if it doesn't exist yet
            existing = await db.get(Store, 'store-1')
            if not existing:
                store = Store(
                    id='store-1',
                    name='Test Store',
                    browser_backend='chrome',
                    created_at=datetime.now(UTC).isoformat(),
                )
                db.add(store)
            else:
                store = existing
            task = Task(
                id=task_id,
                title='Test task',
                status=status,
                plan_mode=plan_mode,
                plan=plan,
                platform=platform,
                country=country,
                schedule_id=schedule_id,
                store_id=store_id,
                is_plan_only=is_plan_only,
                plan_approved_at=plan_approved_at,
                created_by='test-user',
                created_at=datetime.now(UTC).isoformat(),
                updated_at=datetime.now(UTC).isoformat(),
            )
            db.add(task)
            await db.commit()
            return store, task

    return _create


class TestSubmitStatus:
    """submit() only sets QUEUED from PENDING/WAITING."""

    async def test_submit_pending_becomes_queued(
        self, db_session, store_and_task
    ):
        await store_and_task(status=TaskStatus.PENDING)
        scheduler = TaskQueueScheduler()

        with (
            patch('app.scheduler.task_queue.async_session', db_session),
            patch('app.scheduler.task_queue.event_bus', new_callable=AsyncMock),
        ):
            await scheduler.submit('task-1', 'store-1')

        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            assert task.status == TaskStatus.QUEUED

    async def test_submit_failed_becomes_queued(
        self, db_session, store_and_task
    ):
        """Retry must actually re-enqueue. FAILED is in ``STARTABLE`` so
        ``POST /tasks/{id}/start`` accepts it, but while submit() left the
        row FAILED the spawn was silently dropped by ``_on_start`` (which
        only starts from PLANNED/QUEUED/RUNNING) — retry looked like it
        worked and did nothing."""
        await store_and_task(status=TaskStatus.FAILED)
        scheduler = TaskQueueScheduler()

        with (
            patch('app.scheduler.task_queue.async_session', db_session),
            patch('app.scheduler.task_queue.event_bus', new_callable=AsyncMock),
        ):
            await scheduler.submit('task-1', 'store-1')

        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            assert task.status == TaskStatus.QUEUED

    async def test_submit_clears_previous_run_error(
        self, db_session, store_and_task
    ):
        """A retry must not carry the last run's error forward.

        `task.error` is a terminal-run artifact but every consumer reads
        it as current — the detail panel renders a red banner from it
        with no status guard — so a retried task showed "运行中" and
        "任务已被用户停止。" simultaneously.
        """
        await store_and_task(status=TaskStatus.FAILED)
        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            task.error = 'Stopped by user'
            task.error_category = 'user_stop'
            await db.commit()

        scheduler = TaskQueueScheduler()
        with (
            patch('app.scheduler.task_queue.async_session', db_session),
            patch('app.scheduler.task_queue.event_bus', new_callable=AsyncMock),
        ):
            await scheduler.submit('task-1', 'store-1')

        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            assert task.status == TaskStatus.QUEUED
            assert task.error is None
            assert task.error_category is None

    async def test_submit_planned_stays_planned(
        self, db_session, store_and_task
    ):
        await store_and_task(
            status=TaskStatus.PLANNED,
            plan_mode=True,
            plan='## Plan',
        )
        scheduler = TaskQueueScheduler()

        with (
            patch('app.scheduler.task_queue.async_session', db_session),
            patch('app.scheduler.task_queue.event_bus', new_callable=AsyncMock),
        ):
            await scheduler.submit('task-1', 'store-1')

        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            assert task.status == TaskStatus.PLANNED

    async def test_submit_waiting_becomes_queued(
        self, db_session, store_and_task
    ):
        await store_and_task(status=TaskStatus.WAITING)
        scheduler = TaskQueueScheduler()

        with (
            patch('app.scheduler.task_queue.async_session', db_session),
            patch('app.scheduler.task_queue.event_bus', new_callable=AsyncMock),
        ):
            await scheduler.submit('task-1', 'store-1')

        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            assert task.status == TaskStatus.QUEUED

    async def test_submit_enqueues_regardless_of_status(
        self, db_session, store_and_task
    ):
        """Task is added to the in-memory queue even when
        status is not overwritten."""
        await store_and_task(
            status=TaskStatus.PLANNED,
            plan_mode=True,
            plan='## Plan',
        )
        scheduler = TaskQueueScheduler()

        with (
            patch('app.scheduler.task_queue.async_session', db_session),
            patch('app.scheduler.task_queue.event_bus', new_callable=AsyncMock),
        ):
            await scheduler.submit('task-1', 'store-1')

        assert 'task-1' in scheduler._queues.get('store-1', [])


class TestRecovery:
    """_recover_from_db marks active tasks failed and re-queues
    pending/queued."""

    async def test_running_marked_failed(self, db_session, store_and_task):
        await store_and_task(status=TaskStatus.RUNNING)
        scheduler = TaskQueueScheduler()

        with patch('app.scheduler.task_queue.async_session', db_session):
            await scheduler._recover_from_db()

        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            assert task.status == TaskStatus.FAILED
            assert task.error_category == 'server_restart'

    async def test_accepted_deliverable_survives_restart_as_completed(
        self, db_session, store_and_task
    ):
        """An accepted deliverable means the job finished, not failed.

        ``stall_reaper`` already draws this distinction ("stream drop, not
        a task failure") but boot recovery did not, so the invariant held
        in one path only. Live consequence: a fully-drilled ad audit,
        accepted after 17 submissions, came back from a restart as
        status=failed / error_category=server_restart with its
        accepted_result intact in the same row — which invites re-running
        hours of browser work that is already done.
        """
        await store_and_task(status=TaskStatus.RUNNING)
        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            task.accepted_result = '## Amazon SA\n**进度**: drilled 21/21'
            await db.commit()

        scheduler = TaskQueueScheduler()
        with patch('app.scheduler.task_queue.async_session', db_session):
            await scheduler._recover_from_db()

        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            assert task.status == TaskStatus.COMPLETED
            assert task.error_category != 'server_restart'
            # …and the deliverable is what the user sees.
            assert task.result == '## Amazon SA\n**进度**: drilled 21/21'
            assert task.completed_at

    async def test_accepted_deliverable_does_not_clobber_result(
        self, db_session, store_and_task
    ):
        # A result already written wins: accepted_result is the fallback,
        # not an overwrite.
        await store_and_task(status=TaskStatus.RUNNING)
        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            task.accepted_result = 'accepted copy'
            task.result = 'final narration the agent wrote'
            await db.commit()

        scheduler = TaskQueueScheduler()
        with patch('app.scheduler.task_queue.async_session', db_session):
            await scheduler._recover_from_db()

        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            assert task.status == TaskStatus.COMPLETED
            assert task.result == 'final narration the agent wrote'

    async def test_designing_marked_failed(self, db_session, store_and_task):
        await store_and_task(status=TaskStatus.DESIGNING)
        scheduler = TaskQueueScheduler()

        with patch('app.scheduler.task_queue.async_session', db_session):
            await scheduler._recover_from_db()

        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            assert task.status == TaskStatus.FAILED

    async def test_queued_re_enqueued(self, db_session, store_and_task):
        await store_and_task(status=TaskStatus.QUEUED)
        scheduler = TaskQueueScheduler()

        with patch('app.scheduler.task_queue.async_session', db_session):
            await scheduler._recover_from_db()

        assert 'task-1' in scheduler._queues.get('store-1', [])

    async def test_pending_re_enqueued(self, db_session, store_and_task):
        await store_and_task(status=TaskStatus.PENDING)
        scheduler = TaskQueueScheduler()

        with patch('app.scheduler.task_queue.async_session', db_session):
            await scheduler._recover_from_db()

        assert 'task-1' in scheduler._queues.get('store-1', [])

    @pytest.mark.parametrize('status', [TaskStatus.PENDING, TaskStatus.QUEUED])
    async def test_no_store_task_re_enqueued(
        self, db_session, store_and_task, status
    ):
        """A store-less task must also survive a restart.

        Recovery gated the re-queue on ``task.store_id``, so a no-store
        PENDING task had no recovery path — the third place (with
        create's ``defer_start`` and ``/start``) where "no store"
        silently meant "never runs". ``None`` is a valid queue lane and
        ``_dispatch`` already handles a store-less task, which is why the
        PLANNED recovery right below it enqueues unconditionally.
        """
        await store_and_task(status=status, store_id=None)
        scheduler = TaskQueueScheduler()

        with patch('app.scheduler.task_queue.async_session', db_session):
            await scheduler._recover_from_db()

        assert 'task-1' in scheduler._queues.get(None, [])

    async def test_planned_scheduled_re_enqueued(
        self, db_session, store_and_task
    ):
        # A scheduled plan-mode task left PLANNED (frozen plan, awaiting a
        # slot) must resume across a restart — else it's orphaned forever.
        await store_and_task(
            status=TaskStatus.PLANNED,
            plan_mode=True,
            plan='## frozen plan',
            plan_approved_at='2026-01-01T00:00:00+00:00',
            schedule_id='sched-1',
        )
        scheduler = TaskQueueScheduler()

        with patch('app.scheduler.task_queue.async_session', db_session):
            await scheduler._recover_from_db()

        assert 'task-1' in scheduler._queues.get('store-1', [])

    async def test_planned_planner_never_re_enqueued(
        self, db_session, store_and_task
    ):
        # A plan-only PLANNER left PLANNED (the server died between
        # saving its plan and handing it to the schedule) must NOT be
        # re-queued: the dispatcher would EXECUTE the plan it was only
        # meant to write. The plan reaper proposes it instead.
        await store_and_task(
            status=TaskStatus.PLANNED,
            plan_mode=True,
            plan='## written plan',
            schedule_id='sched-1',
            is_plan_only=True,
        )
        scheduler = TaskQueueScheduler()

        with patch('app.scheduler.task_queue.async_session', db_session):
            await scheduler._recover_from_db()

        assert 'task-1' not in scheduler._queues.get('store-1', [])

    async def test_planned_interactive_not_re_enqueued(
        self, db_session, store_and_task
    ):
        # An interactive (non-scheduled) plan-mode task waits for the user
        # to press Run — it must NOT auto-resume on restart.
        await store_and_task(
            status=TaskStatus.PLANNED,
            plan_mode=True,
            plan='## user plan',
            schedule_id=None,
        )
        scheduler = TaskQueueScheduler()

        with patch('app.scheduler.task_queue.async_session', db_session):
            await scheduler._recover_from_db()

        assert 'task-1' not in scheduler._queues.get('store-1', [])
        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            assert task.status == TaskStatus.PLANNED  # untouched

    async def test_planned_scheduled_no_store_re_enqueued(
        self, db_session, store_and_task
    ):
        # A no-store scheduled task (store_id=None, e.g. phase_mode
        # 'single') left PLANNED must also resume — the queue uses None
        # as a valid lane key, so it must not be skipped by a store guard.
        await store_and_task(
            status=TaskStatus.PLANNED,
            plan_mode=True,
            plan='## frozen plan',
            plan_approved_at='2026-01-01T00:00:00+00:00',
            schedule_id='sched-1',
            store_id=None,
        )
        scheduler = TaskQueueScheduler()

        with patch('app.scheduler.task_queue.async_session', db_session):
            await scheduler._recover_from_db()

        assert 'task-1' in scheduler._queues.get(None, [])


class TestCanSchedule:
    """can_schedule() scheduling decisions."""

    async def test_no_running_tasks_returns_run(
        self, db_session, store_and_task
    ):
        await store_and_task(platform='amazon', country='US')
        scheduler = TaskQueueScheduler()

        with patch('app.scheduler.task_queue.async_session', db_session):
            decision = await scheduler.can_schedule('task-1', 'store-1')
        assert decision == ScheduleDecision.RUN

    async def test_no_browser_session_returns_run_in_tab(
        self, db_session, store_and_task
    ):
        """When a task is running but no browser session exists
        (e.g. email-only task), new tasks should NOT be blocked.

        This was the bug: can_schedule fell through to QUEUE
        when no BrowserSession row existed."""
        await store_and_task(
            task_id='running-1',
            status=TaskStatus.RUNNING,
        )
        await store_and_task(
            task_id='new-1',
            platform='amazon',
            country='US',
        )
        scheduler = TaskQueueScheduler()
        scheduler._running_tasks['store-1'] = {'running-1'}

        with patch('app.scheduler.task_queue.async_session', db_session):
            decision = await scheduler.can_schedule('new-1', 'store-1')
        assert decision == ScheduleDecision.RUN_IN_NEW_TAB

    async def test_same_platform_same_country_concurrent(
        self, db_session, store_and_task
    ):
        """Same platform + same country → RUN_IN_NEW_TAB."""
        await store_and_task(
            task_id='running-1',
            status=TaskStatus.RUNNING,
            platform='amazon',
            country='US',
        )
        await store_and_task(
            task_id='new-1',
            platform='amazon',
            country='US',
        )
        # Create a browser session with matching platform/country
        async with db_session() as db:
            bs = BrowserSession(
                id='bs-1',
                store_id='store-1',
                status='running',
                current_platform='amazon',
                current_country='US',
            )
            db.add(bs)
            await db.commit()

        scheduler = TaskQueueScheduler()
        scheduler._running_tasks['store-1'] = {'running-1'}

        with patch('app.scheduler.task_queue.async_session', db_session):
            decision = await scheduler.can_schedule('new-1', 'store-1')
        assert decision == ScheduleDecision.RUN_IN_NEW_TAB

    async def test_same_platform_different_country_queued(
        self, db_session, store_and_task
    ):
        """Same platform + different country → QUEUE."""
        await store_and_task(
            task_id='running-1',
            status=TaskStatus.RUNNING,
            platform='amazon',
            country='US',
        )
        await store_and_task(
            task_id='new-1',
            platform='amazon',
            country='UK',
        )
        async with db_session() as db:
            bs = BrowserSession(
                id='bs-1',
                store_id='store-1',
                status='running',
                current_platform='amazon',
                current_country='US',
            )
            db.add(bs)
            await db.commit()

        scheduler = TaskQueueScheduler()
        scheduler._running_tasks['store-1'] = {'running-1'}

        with patch('app.scheduler.task_queue.async_session', db_session):
            decision = await scheduler.can_schedule('new-1', 'store-1')
        assert decision == ScheduleDecision.QUEUE


class TestGracefulShutdown:
    """A graceful stop records its cut before it stops the agents.

    Stopping an agent ends its run, and the run's own finalizer reads
    that as an agent error: without the restart recorded first, the
    task failed with no reason, or not, depending on which won the race
    with the process exit.
    """

    @staticmethod
    def _agent(db_session, task_id):
        async def stop():
            # The run's own end-writer, as the finalizers are: it
            # writes only over a task still RUNNING.
            async with db_session() as db:
                task = await db.get(Task, task_id)
                if task.status == TaskStatus.RUNNING:
                    task.status = TaskStatus.FAILED
                    task.error = 'Agent exited with error'
                    task.error_category = None
                    await db.commit()

        session = AsyncMock()
        session.running = True
        session.stop = stop
        return session

    async def _shutdown(self, db_session, task_ids):
        mgr = ClaudeCodeBackend()
        mgr._sessions = {t: self._agent(db_session, t) for t in task_ids}
        with (
            patch('app.task_finalize.async_session', db_session),
            patch('app.task_finalize.agent_manager', mgr),
        ):
            await stop_agents_for_shutdown()

    async def test_a_running_task_says_the_restart_cut_it(
        self, db_session, store_and_task
    ):
        await store_and_task(status=TaskStatus.RUNNING)
        await self._shutdown(db_session, ['task-1'])
        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            assert task.status == TaskStatus.FAILED
            assert task.error_category == 'server_restart'

    async def test_an_accepted_deliverable_completes(
        self, db_session, store_and_task
    ):
        await store_and_task(status=TaskStatus.RUNNING)
        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            task.accepted_result = 'the accepted report'
            await db.commit()
        await self._shutdown(db_session, ['task-1'])
        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            assert task.status == TaskStatus.COMPLETED
            assert task.result == 'the accepted report'

    async def test_a_waiting_task_is_left_alone(
        self, db_session, store_and_task
    ):
        await store_and_task(status=TaskStatus.WAITING)
        await self._shutdown(db_session, ['task-1'])
        async with db_session() as db:
            task = await db.get(Task, 'task-1')
            assert task.status == TaskStatus.WAITING
            assert task.error_category is None
