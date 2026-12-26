"""Only an approved plan runs, whatever asks for the run.

A plan-mode task's row may hold a plan nobody approved (it waits for
review) or one that was approved on its schedule (a fire). The Run
button, a restart and the orphan reconciler all launch "a task with a
plan": each must tell the two apart. Driven through the real routes,
queue and orchestrators.
"""

import asyncio

import pytest
from sqlalchemy import select, update

from app import database as _db, task_owners
from app.models.task import Task
from app.scheduler.queue_reconciler import reconcile_orphaned_tasks
from app.scheduler.task_queue import TaskQueueScheduler
from app.task_states import TaskStatus
from tests.workflow.conftest import real_sleep, wait_for_task
from tests.workflow.schedule_review_helpers import approve_when_proposed

pytestmark = pytest.mark.workflow

LONG_AGO = '2026-01-01T00:00:00+00:00'


async def _row(task_id) -> Task:
    async with _db.async_session() as db:
        return await db.get(Task, task_id)


def _runs(fake, task_id):
    return [
        (c.mode, c.auto_approve_plan)
        for c in fake.calls
        if c.task_id == task_id and c.action == 'run'
    ]


async def _store_id(client, with_store) -> str | None:
    if not with_store:
        return None
    r = await client.post('/api/stores', json={'name': 'Plan Store'})
    assert r.status_code in (200, 201), r.text
    return r.json()['id']


async def _stop(client, task_id):
    r = await client.post(f'/api/tasks/{task_id}/agent/stop')
    assert r.status_code == 200, r.text
    assert (await _row(task_id)).status == TaskStatus.FAILED


async def _start(client, task_id):
    r = await client.post(f'/api/tasks/{task_id}/start')
    assert r.status_code == 200, r.text


async def _message(client, task_id, content):
    r = await client.post(
        f'/api/tasks/{task_id}/messages', json={'content': content}
    )
    assert r.status_code == 200, r.text


async def _unreviewed_task(client, store_id) -> str:
    """A plan-mode task whose plan waits for review."""
    r = await client.post(
        '/api/tasks',
        json={
            'title': 'widget-006 check',
            'store_id': store_id,
            'plan_mode': True,
        },
    )
    assert r.status_code in (200, 201), r.text
    task_id = r.json()['id']
    data = await wait_for_task(client, task_id, target=('planned', 'failed'))
    assert data['status'] == 'planned', data.get('error')
    return task_id


async def _queued_fire(client, store_id) -> str:
    """A fire of an approved review schedule, not started yet."""
    r = await client.post(
        '/api/schedules',
        json={
            'title': 'widget-006 weekly',
            'store_id': store_id,
            'phase_mode': None if store_id else 'single',
            'schedule_type': 'weekly',
            'schedule_day': 1,
            'plan_mode': True,
        },
    )
    assert r.status_code == 201, r.text
    schedule_id = r.json()['id']
    await approve_when_proposed(client, schedule_id)
    r = await client.post(f'/api/schedules/{schedule_id}/trigger')
    assert r.status_code == 200, r.text
    for _ in range(100):
        async with _db.async_session() as db:
            task = (
                await db.execute(
                    select(Task).where(
                        Task.schedule_id == schedule_id,
                        Task.is_plan_only.is_(False),
                    )
                )
            ).scalar_one_or_none()
        if task and task.status == TaskStatus.PLANNED:
            return task.id
        await real_sleep(0.02)
    raise AssertionError('the fire never appeared')


async def _revised_fire(client, store_id) -> str:
    """A queued fire whose user asked for changes: the revision waits."""
    task_id = await _queued_fire(client, store_id)
    await _message(client, task_id, 'skip step two')
    data = await wait_for_task(client, task_id, target=('planned', 'failed'))
    assert data['status'] == 'planned', data.get('error')
    return task_id


async def _restart(monkeypatch) -> TaskQueueScheduler:
    """A new process's queue, recovering from the database."""
    scheduler = TaskQueueScheduler()
    for site in ('app.routers.tasks', 'app.scheduler.queue_reconciler'):
        monkeypatch.setattr(f'{site}.task_queue_scheduler', scheduler)
    await scheduler.start()
    return scheduler


async def _settle():
    for _ in range(25):
        await real_sleep(0.02)


@pytest.mark.parametrize('with_store', [False, True])
async def test_run_on_a_stopped_unreviewed_task_plans_again(
    admin_client, install_fake_agent, live_queue, with_store
):
    store_id = await _store_id(admin_client, with_store)
    task_id = await _unreviewed_task(admin_client, store_id)
    await _stop(admin_client, task_id)

    await _start(admin_client, task_id)

    data = await wait_for_task(
        admin_client, task_id, target=('planned', 'completed')
    )
    assert (
        _runs(install_fake_agent, task_id) == [('plan_then_execute', False)] * 2
    )
    assert data['status'] == 'planned'
    assert (await _row(task_id)).started_at is None


@pytest.mark.parametrize('with_store', [False, True])
async def test_run_on_a_fire_stopped_before_it_started_executes_it(
    admin_client, install_fake_agent, monkeypatch, with_store
):
    store_id = await _store_id(admin_client, with_store)
    task_id = await _queued_fire(admin_client, store_id)
    await _stop(admin_client, task_id)
    scheduler = await _restart(monkeypatch)
    try:
        await _start(admin_client, task_id)
        await wait_for_task(admin_client, task_id, target='completed')
    finally:
        await scheduler.stop()
    assert [m for m, _ in _runs(install_fake_agent, task_id)] == ['execute']


async def test_run_after_approval_executes_the_approved_plan(
    admin_client, install_fake_agent, live_queue
):
    """Approved, then stopped before its turn came."""
    store_id = await _store_id(admin_client, True)
    task_id = await _unreviewed_task(admin_client, store_id)
    live_queue._dispatch_paused = True
    r = await admin_client.post(f'/api/tasks/{task_id}/execute-plan')
    assert r.status_code == 200, r.text
    await _stop(admin_client, task_id)
    live_queue._dispatch_paused = False

    await _start(admin_client, task_id)

    await wait_for_task(admin_client, task_id, target='completed')
    assert [m for m, _ in _runs(install_fake_agent, task_id)] == [
        'plan_then_execute',
        'execute',
    ]


@pytest.mark.parametrize('with_store', [False, True])
async def test_a_restart_leaves_a_plan_awaiting_review(
    admin_client, install_fake_agent, monkeypatch, with_store
):
    store_id = await _store_id(admin_client, with_store)
    task_id = await _revised_fire(admin_client, store_id)
    before = _runs(install_fake_agent, task_id)

    scheduler = await _restart(monkeypatch)
    try:
        await _settle()
    finally:
        await scheduler.stop()

    assert _runs(install_fake_agent, task_id) == before
    assert (await _row(task_id)).status == TaskStatus.PLANNED


@pytest.mark.parametrize('with_store', [False, True])
async def test_the_reconciler_leaves_a_plan_awaiting_review(
    admin_client, install_fake_agent, live_queue, with_store
):
    store_id = await _store_id(admin_client, with_store)
    task_id = await _revised_fire(admin_client, store_id)
    before = _runs(install_fake_agent, task_id)
    async with _db.async_session() as db:
        await db.execute(
            update(Task).where(Task.id == task_id).values(updated_at=LONG_AGO)
        )
        await db.commit()
    # The waiting session parks: the plan waits with no agent.
    await install_fake_agent.stop(task_id)
    for _ in range(250):
        if not task_owners.is_held(task_id):
            break
        await real_sleep(0.02)

    assert await reconcile_orphaned_tasks() == 0
    await _settle()

    assert _runs(install_fake_agent, task_id) == before
    assert (await _row(task_id)).status == TaskStatus.PLANNED


@pytest.mark.parametrize('with_store', [False, True])
async def test_a_restart_runs_a_queued_fire(
    admin_client, install_fake_agent, monkeypatch, with_store
):
    store_id = await _store_id(admin_client, with_store)
    task_id = await _queued_fire(admin_client, store_id)

    scheduler = await _restart(monkeypatch)
    try:
        await wait_for_task(admin_client, task_id, target='completed')
    finally:
        await scheduler.stop()
    assert [m for m, _ in _runs(install_fake_agent, task_id)] == ['execute']


async def test_a_plan_awaiting_review_is_listed_for_the_user(
    admin_client, install_fake_agent
):
    task_id = await _revised_fire(admin_client, None)

    r = await admin_client.get('/api/tasks/attention')

    assert [(i['task_id'], i['kind']) for i in r.json()['waiting_tasks']] == [
        (task_id, 'plan')
    ]


async def test_retry_discards_the_approval(
    admin_client, install_fake_agent, live_queue
):
    """A retried task plans afresh, and Run does not act on that plan."""
    task_id = await _unreviewed_task(admin_client, None)
    r = await admin_client.post(f'/api/tasks/{task_id}/execute-plan')
    assert r.status_code == 200, r.text
    await wait_for_task(admin_client, task_id, target='completed')
    await asyncio.wait_for(
        install_fake_agent.wait_until_gone(task_id), timeout=5
    )
    r = await admin_client.post(f'/api/tasks/{task_id}/retry')
    assert r.status_code == 200, r.text
    await wait_for_task(admin_client, task_id, target='planned')
    await _stop(admin_client, task_id)

    await _start(admin_client, task_id)

    await wait_for_task(admin_client, task_id, target=('planned', 'completed'))
    assert _runs(install_fake_agent, task_id)[-1] == (
        'plan_then_execute',
        False,
    )
    assert (await _row(task_id)).status == TaskStatus.PLANNED


async def test_switching_a_waiting_fire_to_auto_runs_it(
    admin_client, install_fake_agent, live_queue
):
    """Its plan waits for review; Auto means run without one."""
    task_id = await _revised_fire(admin_client, None)
    await install_fake_agent.stop(task_id)

    r = await admin_client.patch(
        f'/api/tasks/{task_id}/review-plan', json={'plan_mode': False}
    )
    assert r.status_code == 200, r.text

    await wait_for_task(admin_client, task_id, target='completed')
    assert _runs(install_fake_agent, task_id)[-1][0] == 'auto'


async def test_a_reply_to_a_fire_stopped_before_it_started_does_not_replan(
    admin_client, install_fake_agent
):
    task_id = await _queued_fire(admin_client, None)
    await _stop(admin_client, task_id)

    await _message(admin_client, task_id, 'go ahead')

    await wait_for_task(admin_client, task_id, target='completed')
    assert [m for m, _ in _runs(install_fake_agent, task_id)] == ['auto']
