"""A reply to a task that is still planning never lets it act unreviewed.

A plan-mode task (or a schedule's planner) parks on a question. The
reply wakes it, and every path that delivers a reply — a chat message,
an answered question, a restart that finds it queued — must run another
PLANNING turn: a run outside the plan phase has full permissions.
Driven through the real routes, queue and orchestrators.
"""

import json
import uuid

import pytest
from sqlalchemy import select

from app import database as _db
from app.models.schedule import Schedule
from app.models.task import Task
from app.scheduler.task_queue import TaskQueueScheduler
from app.task_states import TaskStatus
from tests.workflow.conftest import real_sleep, wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario
from tests.workflow.schedule_review_helpers import wait_plan_status

pytestmark = pytest.mark.workflow

QUESTION = {
    'request_id': 'rid-site',
    'questions': [{'question': 'Which site?', 'options': []}],
}
DRAFT = '## Draft the user never approved'


def _wake(**extra) -> str:
    return json.dumps({
        'woken_by': 'user',
        'woken_at': '2026-01-01T00:00:00+00:00',
        'trigger_data': 'US please',
        **extra,
    })


PARKED = json.dumps({
    'reason': 'asked a question',
    'pending_question': QUESTION,
})


async def _seed(admin_user, **fields) -> str:
    task_id = str(uuid.uuid4())
    async with _db.async_session() as db:
        db.add(
            Task(
                id=task_id,
                created_by=admin_user.id,
                title='widget-006 check',
                session_id='sess-1',
                **{
                    'status': TaskStatus.WAITING,
                    'plan_mode': True,
                    'wait_condition': PARKED,
                    **fields,
                },
            )
        )
        await db.commit()
    return task_id


async def _row(task_id) -> Task:
    async with _db.async_session() as db:
        return await db.get(Task, task_id)


async def _ran(fake, task_id):
    for _ in range(250):
        runs = [
            c for c in fake.calls if c.task_id == task_id and c.action == 'run'
        ]
        if runs:
            return runs
        await real_sleep(0.02)
    raise AssertionError('no agent run was launched')


async def _message(client, task_id):
    r = await client.post(
        f'/api/tasks/{task_id}/messages', json={'content': 'US please'}
    )
    assert r.status_code == 200, r.text


async def _answer(client, task_id):
    r = await client.post(
        f'/api/tasks/{task_id}/questions/answer',
        json={'request_id': 'rid-site', 'answers': {'Which site?': 'US'}},
    )
    assert r.status_code == 200, r.text


async def _store_id(client) -> str:
    r = await client.post('/api/stores', json={'name': 'Plan Store'})
    assert r.status_code in (200, 201), r.text
    return r.json()['id']


async def _assert_planned(client, fake, task_id):
    """One planning turn that carried the reply, then the review."""
    data = await wait_for_task(
        client, task_id, target=('planned', 'completed', 'failed')
    )
    runs = await _ran(fake, task_id)
    assert [(c.mode, c.auto_approve_plan) for c in runs] == [
        ('plan_then_execute', False)
    ]
    assert 'US' in runs[0].prompt
    assert data['status'] == 'planned', data.get('error')
    assert (await _row(task_id)).started_at is None


@pytest.mark.parametrize('with_store', [False, True])
@pytest.mark.parametrize(
    'reply,plan',
    [(_message, None), (_message, DRAFT), (_answer, None), (_answer, DRAFT)],
)
async def test_a_reply_to_a_planning_task_plans(
    admin_client,
    admin_user,
    install_fake_agent,
    live_queue,
    reply,
    plan,
    with_store,
):
    store_id = await _store_id(admin_client) if with_store else None
    task_id = await _seed(admin_user, plan=plan, store_id=store_id)
    await reply(admin_client, task_id)
    await _assert_planned(admin_client, install_fake_agent, task_id)


@pytest.mark.parametrize('reply', [_message, _answer])
async def test_a_woken_planner_hands_its_plan_over(
    admin_client, admin_user, install_fake_agent, live_queue, reply
):
    """A rejected draft on the row is not a plan to execute."""
    schedule_id = str(uuid.uuid4())
    task_id = await _seed(
        admin_user, is_plan_only=True, plan=DRAFT, schedule_id=schedule_id
    )
    async with _db.async_session() as db:
        db.add(
            Schedule(
                id=schedule_id,
                created_by=admin_user.id,
                title='weekly widget check',
                schedule_type='weekly',
                schedule_time='09:00',
                plan_mode=True,
                plan_status='planning',
                current_planning_task_id=task_id,
            )
        )
        await db.commit()
    await reply(admin_client, task_id)
    await wait_plan_status(schedule_id, 'pending_approval')
    runs = await _ran(install_fake_agent, task_id)
    assert [c.mode for c in runs] == ['plan_then_execute']
    assert (await _row(task_id)).started_at is None


async def test_a_queued_follow_up_still_plans_after_a_restart(
    admin_client, admin_user, install_fake_agent
):
    """The row a restart finds: queued, carrying the message."""
    task_id = await _seed(
        admin_user, status=TaskStatus.QUEUED, wait_condition=_wake()
    )
    scheduler = TaskQueueScheduler()
    await scheduler.start()
    try:
        await _assert_planned(admin_client, install_fake_agent, task_id)
    finally:
        await scheduler.stop()


async def test_a_follow_up_that_executes_still_does_after_a_restart(
    admin_client, admin_user, install_fake_agent, monkeypatch
):
    """A task that skipped planning and completed is past it: a restart
    must deliver its follow-up the way it would have run."""
    task_id = await _seed(
        admin_user,
        status=TaskStatus.COMPLETED,
        completed_at='2026-01-01T00:00:00+00:00',
        wait_condition=None,
    )
    run = install_fake_agent.run

    async def never_started(*args, **kwargs):
        await real_sleep(3600)

    monkeypatch.setattr(install_fake_agent, 'run', never_started)
    await _message(admin_client, task_id)
    monkeypatch.setattr(install_fake_agent, 'run', run)

    scheduler = TaskQueueScheduler()
    await scheduler.start()
    try:
        runs = await _ran(install_fake_agent, task_id)
    finally:
        await scheduler.stop()
    assert runs[0].mode == 'execute'


async def test_a_reply_after_approval_keeps_executing(
    admin_client, admin_user, install_fake_agent, live_queue
):
    install_fake_agent.default_scenario = FakeAgentScenario(result='done')
    task_id = await _seed(
        admin_user, plan=DRAFT, started_at='2026-01-01T00:00:00+00:00'
    )
    await _message(admin_client, task_id)
    await wait_for_task(admin_client, task_id, timeout=10)
    runs = await _ran(install_fake_agent, task_id)
    assert [c.mode for c in runs] == ['execute']


async def test_an_unreviewed_parent_woken_by_sub_tasks_summarises_once(
    admin_client, admin_user, install_fake_agent, live_queue
):
    install_fake_agent.default_scenario = FakeAgentScenario(
        skip_plan=True, result='summary'
    )
    parent_id = await _seed(
        admin_user,
        wait_condition=_wake(
            woken_by='children', strategy='children', trigger_data=None
        ),
        status=TaskStatus.QUEUED,
    )
    await _seed(
        admin_user,
        parent_task_id=parent_id,
        plan_mode=False,
        status=TaskStatus.COMPLETED,
        result='child says 3 widgets',
        wait_condition=None,
    )
    await live_queue.submit(parent_id, None)
    await wait_for_task(admin_client, parent_id, timeout=10)
    await real_sleep(0.3)
    runs = await _ran(install_fake_agent, parent_id)
    assert [c.mode for c in runs] == ['plan_then_execute']
    assert 'child says 3 widgets' in runs[0].prompt
    async with _db.async_session() as db:
        parent = (
            await db.execute(select(Task).where(Task.id == parent_id))
        ).scalar_one()
    assert parent.children_snapshot and parent.wait_condition is None
