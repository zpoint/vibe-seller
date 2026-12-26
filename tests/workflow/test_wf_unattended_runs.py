"""Nobody is watching a scheduled run, or anything it delegates.

Every shape of run a schedule can start, directly or through a
sub-task, must have its questions declined; a run a person started must
still ask. Driven through the real routes and orchestrator.
"""

import uuid

import pytest
from sqlalchemy import select

from app import database as _db
from app.models.store import Store
from app.models.task import Task
from tests.workflow.conftest import real_sleep, wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = pytest.mark.workflow

QUESTION = {
    'request_id': 'ask-1',
    'questions': [
        {'question': 'Which box?', 'header': 'Box', 'options': [{'label': 'A'}]}
    ],
}


async def _store_id() -> str:
    async with _db.async_session() as db:
        store = Store(name='acme', slug=f'acme-{uuid.uuid4().hex[:8]}')
        db.add(store)
        await db.commit()
        return store.id


async def _parent(client, store_id, *, scheduled: bool) -> str:
    body = {'title': 'weekly check', 'defer_start': True, 'store_id': store_id}
    if scheduled:
        r = await client.post(
            '/api/schedules',
            json={
                'title': 'weekly check',
                'store_id': store_id,
                'schedule_type': 'weekly',
                'schedule_day': 1,
            },
        )
        assert r.status_code == 201, r.text
        body['schedule_id'] = r.json()['id']
    r = await client.post('/api/tasks', json=body)
    assert r.status_code == 200, r.text
    return r.json()['id']


@pytest.mark.parametrize('delegated', [False, True], ids=['run', 'sub-task'])
@pytest.mark.parametrize('scheduled', [True, False], ids=['fire', 'manual'])
async def test_a_question_is_asked_only_where_someone_can_answer(
    admin_client, ai_bot_client, install_fake_agent, scheduled, delegated
):
    install_fake_agent.default_scenario = FakeAgentScenario(
        ask_question=QUESTION, result='done'
    )
    store_id = await _store_id()
    task_id = await _parent(admin_client, store_id, scheduled=scheduled)
    if delegated:
        r = await ai_bot_client.post(
            '/api/tasks',
            json={
                'title': 'store part',
                'store_id': store_id,
                'parent_task_id': task_id,
            },
        )
        assert r.status_code == 200, r.text
        task_id = r.json()['id']
    else:
        r = await admin_client.post(f'/api/tasks/{task_id}/start')
        assert r.status_code == 200, r.text

    if scheduled:
        data = await wait_for_task(admin_client, task_id, 'completed')
        assert data['result'] == 'done (question declined)'
        return
    # A person's run holds the question open for them.
    for _ in range(200):
        if install_fake_agent.get_pending_questions(task_id):
            break
        await real_sleep(0.02)
    pending = install_fake_agent.get_pending_questions(task_id)
    assert pending and pending['request_id'] == 'ask-1'
    await install_fake_agent.stop(task_id)


async def test_the_flag_is_stored_with_the_sub_task(
    admin_client, ai_bot_client
):
    """A retry reads the row, so the delegation's flag survives it."""
    store_id = await _store_id()
    parent_id = await _parent(admin_client, store_id, scheduled=True)
    r = await ai_bot_client.post(
        '/api/tasks',
        json={
            'title': 'store part',
            'store_id': store_id,
            'parent_task_id': parent_id,
            'defer_start': True,
        },
    )
    assert r.status_code == 200, r.text
    async with _db.async_session() as db:
        child = (
            await db.execute(select(Task).where(Task.id == r.json()['id']))
        ).scalar_one()
    assert child.parent_unattended is True
