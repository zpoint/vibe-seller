"""Workflow: a stop ends the task — queued, planned, woken or mid-spawn.

The stop used to be a no-op for PENDING/QUEUED tasks (STOPPABLE
excluded them), so a queued task a user stopped still ran when the
queue dispatched it. And the launch paths that bypass
``auto_run_task``'s status guard (follow-ups call ``run()``
directly; the queue dispatches planned/woken tasks to their own
executors) never re-read the status — a stop landing between the
spawn being scheduled and executed spawned anyway.

Three guards now hold the line: the stop route marks a queued task
FAILED and removes it from the queue; the executors refuse a task
whose status a stop already ended; and ``_launch`` itself re-reads
the row before spawning — a FAILED/COMPLETED task never gets an
agent, whatever path called it.
"""

import asyncio

import pytest

from app.ai.claude_backend_manager import ClaudeCodeBackend
from app.models.task import Task
from app.scheduler.task_queue import task_queue_scheduler
from app.task_runner_auto import auto_run_task
from app.task_runner_exec import execute_planned_task, execute_woken_task
from app.task_states import TaskStatus

pytestmark = [pytest.mark.workflow]


async def _task_row(admin_client, maker, *, status, plan=None):
    """A store-bound task parked at *status* with no agent running."""
    resp = await admin_client.post(
        '/api/stores', json={'name': f'sq-{status}-{id(maker) % 10000}'}
    )
    resp.raise_for_status()
    store = resp.json()
    resp = await admin_client.post(
        '/api/tasks',
        json={'title': 't', 'store_id': store['id']},
    )
    resp.raise_for_status()
    async with maker() as db:
        task = await db.get(Task, resp.json()['id'])
        task.status = TaskStatus(status)
        if plan is not None:
            task.plan = plan
        await db.commit()
        return task


class TestAQueuedStopEndsTheTask:
    async def test_stop_marks_failed_and_pulls_it_from_the_queue(
        self, admin_client, override_async_session, monkeypatch
    ):
        """STOPPABLE includes PENDING/QUEUED: the stop writes FAILED
        ('Stopped by user') and removes the queue entry — without the
        removal, dispatch would still hand the (now FAILED) task to a
        launcher."""
        maker = override_async_session
        task = await _task_row(admin_client, maker, status='queued')
        cancelled = []

        async def _record_cancel(task_id, store_id):
            cancelled.append((task_id, store_id))

        monkeypatch.setattr(task_queue_scheduler, 'cancel', _record_cancel)

        resp = await admin_client.post(f'/api/tasks/{task.id}/agent/stop')
        assert resp.status_code == 200, resp.text
        async with maker() as db:
            row = await db.get(Task, task.id)
            assert row.status == TaskStatus.FAILED
            assert row.error_category == 'stopped_by_user'
        assert cancelled == [(task.id, task.store_id)]

    async def test_the_stopped_queued_task_never_launches(
        self, admin_client, override_async_session, install_fake_agent
    ):
        """The launcher's guard reads the FAILED row and returns
        without spawning — the task a user stopped does not run."""
        maker = override_async_session
        task = await _task_row(admin_client, maker, status='queued')
        resp = await admin_client.post(f'/api/tasks/{task.id}/agent/stop')
        assert resp.status_code == 200

        await auto_run_task(task.id, None)
        assert install_fake_agent.get_session(task.id) is None


class TestTheExecutorsRefuseAStoppedTask:
    async def test_a_stopped_planned_task_does_not_execute(
        self, admin_client, override_async_session, install_fake_agent
    ):
        """The queue dispatches by plan presence; a stop while QUEUED
        leaves FAILED, and execute_planned_task refuses it before any
        session is spawned."""
        maker = override_async_session
        task = await _task_row(
            admin_client, maker, status='queued', plan='# The plan'
        )
        resp = await admin_client.post(f'/api/tasks/{task.id}/agent/stop')
        assert resp.status_code == 200

        await execute_planned_task(task.id, None)
        assert install_fake_agent.get_session(task.id) is None

    async def test_a_stopped_woken_task_does_not_resume(
        self, admin_client, override_async_session, install_fake_agent
    ):
        maker = override_async_session
        task = await _task_row(admin_client, maker, status='queued')
        async with maker() as db:
            row = await db.get(Task, task.id)
            row.wait_condition = '{"woken_at": "2026-12-16T00:00:00"}'
            await db.commit()
        resp = await admin_client.post(f'/api/tasks/{task.id}/agent/stop')
        assert resp.status_code == 200

        await execute_woken_task(task.id, None)
        assert install_fake_agent.get_session(task.id) is None


class TestLaunchRefusesAnEndedTask:
    async def test_a_stopped_follow_up_never_spawns(
        self, admin_client, override_async_session
    ):
        """Follow-ups call run() directly, past auto_run_task's guard.
        A stop that landed while the spawn waited (the per-task lock,
        a dying session) has already written FAILED — _launch re-reads
        the row and refuses before spawning anything."""
        maker = override_async_session
        task = await _task_row(admin_client, maker, status='failed')

        backend = ClaudeCodeBackend()
        started = await backend.run(task.id, 'the follow-up prompt')
        assert started is False

    async def test_a_live_task_still_launches_past_the_guard(
        self, admin_client, override_async_session, monkeypatch
    ):
        """The guard refuses only terminal rows: an active task must
        reach the launch machinery (here: stop at the slot wait, so no
        real CLI is ever spawned)."""
        maker = override_async_session
        task = await _task_row(admin_client, maker, status='running')

        backend = ClaudeCodeBackend()
        gate = asyncio.Event()
        calls = []

        async def _fake_launch(*args, **kwargs):
            calls.append(True)
            # Park inside the launch (slot wait) — the guard already
            # ran by the time _launch is entered.
            await gate.wait()
            return True

        monkeypatch.setattr(backend, '_launch', _fake_launch)
        runner = asyncio.create_task(backend.run(task.id, 'p'))
        await asyncio.sleep(0.2)
        assert calls, 'the launch was reached'
        gate.set()
        assert await runner is True
