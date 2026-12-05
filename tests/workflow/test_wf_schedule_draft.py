"""A chat becomes a schedule the user saves (app/routers/schedule_drafts.py).

The agent drafts; the user saves through the ordinary create route. Pins:
the draft is persisted on the task and pushed to the UI; the store is the
task's, not the agent's pick; saving records which schedule the draft
became; the schedule's context reaches every run's system prompt.
"""

import json
import uuid

import pytest

from app import database as _db
from app.events.bus import event_bus
from app.models.schedule import Schedule
from app.models.store import Store
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.routers.schedule_drafts import CONTEXT_MAX_CHARS, DRAFT_ROLE
from app.task_runner import build_system_extra
from app.task_states import TaskStatus

pytestmark = pytest.mark.workflow

DRAFT = {
    'title': 'Daily sales summary',
    'prompt': 'Export yesterday sales, total by SKU, send to the group.',
    'context': '## Path\nReports > Business Reports > By SKU',
}


async def _task(admin_user, *, store_id=None, parent_task_id=None) -> str:
    task_id = str(uuid.uuid4())
    async with _db.async_session() as db:
        db.add(
            Task(
                id=task_id,
                store_id=store_id,
                parent_task_id=parent_task_id,
                created_by=admin_user.id,
                title='chat',
                status=TaskStatus.COMPLETED,
            )
        )
        await db.commit()
    return task_id


async def _store(name='acme') -> str:
    async with _db.async_session() as db:
        store = Store(name=name, browser_backend='chrome')
        db.add(store)
        await db.commit()
        return store.id


async def _draft_messages(task_id: str) -> list[dict]:
    async with _db.async_session() as db:
        rows = (
            await db.execute(
                TaskMessage.__table__.select().where(
                    TaskMessage.task_id == task_id,
                    TaskMessage.role == DRAFT_ROLE,
                )
            )
        ).all()
    return [json.loads(r.content) for r in rows]


def _drain(queue) -> list[dict]:
    out = []
    while not queue.empty():
        out.append(json.loads(queue.get_nowait()))
    return out


class TestDraft:
    async def test_draft_is_kept_on_the_task_and_pushed(
        self, admin_client, admin_user
    ):
        task_id = await _task(admin_user)
        queue = event_bus.subscribe()
        try:
            r = await admin_client.post(
                f'/api/tasks/{task_id}/schedule-draft',
                json={
                    **DRAFT,
                    'schedule_type': 'days',
                    'schedule_time': '08:30',
                },
            )
            events = _drain(queue)
        finally:
            event_bus.unsubscribe(queue)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body['status'] == 'shown_to_user'
        [stored] = await _draft_messages(task_id)
        assert stored['draft_id'] == body['draft_id']
        assert stored['prompt'] == DRAFT['prompt']
        assert stored['context'] == DRAFT['context']
        assert stored['schedule_time'] == '08:30'
        assert stored['schedule_id'] is None
        pushed = [e for e in events if e['type'] == 'schedule_draft']
        assert pushed and pushed[0]['task_id'] == task_id
        assert pushed[0]['draft_id'] == body['draft_id']

    async def test_a_store_task_drafts_for_its_own_store(
        self, admin_client, admin_user
    ):
        store_id = await _store()
        other = await _store('other')
        task_id = await _task(admin_user, store_id=store_id)
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft', json=DRAFT
        )
        assert r.status_code == 200, r.text
        [stored] = await _draft_messages(task_id)
        assert stored['store_id'] == store_id
        assert stored['store_name'] == 'acme'
        for extra in ({'store_id': other}, {'per_store': True}):
            r = await admin_client.post(
                f'/api/tasks/{task_id}/schedule-draft',
                json={**DRAFT, **extra},
            )
            assert r.status_code == 400, r.text

    async def test_an_all_stores_task_may_target_one_store_or_each(
        self, admin_client, admin_user
    ):
        store_id = await _store()
        task_id = await _task(admin_user)
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft',
            json={**DRAFT, 'store_id': store_id},
        )
        assert r.status_code == 200, r.text
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft',
            json={**DRAFT, 'per_store': True},
        )
        assert r.status_code == 200, r.text
        one, each = await _draft_messages(task_id)
        assert (one['store_id'], one['per_store']) == (store_id, False)
        assert (each['store_id'], each['per_store']) == (None, True)

    async def test_a_sub_task_does_not_draft(self, admin_client, admin_user):
        parent = await _task(admin_user)
        child = await _task(
            admin_user, store_id=await _store(), parent_task_id=parent
        )
        r = await admin_client.post(
            f'/api/tasks/{child}/schedule-draft', json=DRAFT
        )
        assert r.status_code == 400
        assert await _draft_messages(child) == []

    @pytest.mark.parametrize(
        'timing',
        [
            {'schedule_type': 'weekly'},  # no day
            {'schedule_type': 'fortnightly'},
            {'schedule_time': '25:00'},
            {'schedule_day': 3},  # day without a type
        ],
    )
    async def test_bad_timing_is_refused(
        self, admin_client, admin_user, timing
    ):
        task_id = await _task(admin_user)
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft', json={**DRAFT, **timing}
        )
        assert r.status_code == 400, r.text

    async def test_oversized_context_is_refused(self, admin_client, admin_user):
        task_id = await _task(admin_user)
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft',
            json={**DRAFT, 'context': 'x' * (CONTEXT_MAX_CHARS + 1)},
        )
        assert r.status_code == 400
        assert 'limit' in r.json()['detail']


class TestSaveFromDraft:
    async def test_saving_links_the_draft_to_its_schedule(
        self, admin_client, admin_user
    ):
        task_id = await _task(admin_user)
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft', json=DRAFT
        )
        draft_id = r.json()['draft_id']
        queue = event_bus.subscribe()
        try:
            r = await admin_client.post(
                '/api/schedules',
                json={
                    'title': DRAFT['title'],
                    'description': DRAFT['prompt'],
                    'context': DRAFT['context'],
                    'schedule_type': 'weekly',
                    'schedule_day': 1,
                    'schedule_time': '09:00',
                    'draft': {'task_id': task_id, 'draft_id': draft_id},
                },
            )
            events = _drain(queue)
        finally:
            event_bus.unsubscribe(queue)
        assert r.status_code == 201, r.text
        schedule = r.json()
        assert schedule['context'] == DRAFT['context']
        [stored] = await _draft_messages(task_id)
        assert stored['schedule_id'] == schedule['id']
        saved = [e for e in events if e['type'] == 'schedule_draft_saved']
        assert saved and saved[0]['schedule_id'] == schedule['id']

    async def test_an_unknown_draft_creates_nothing(
        self, admin_client, admin_user
    ):
        task_id = await _task(admin_user)
        r = await admin_client.post(
            '/api/schedules',
            json={
                'description': 'x',
                'schedule_type': 'days',
                'draft': {'task_id': task_id, 'draft_id': 'nope'},
            },
        )
        assert r.status_code == 404
        async with _db.async_session() as db:
            assert (await db.execute(Schedule.__table__.select())).all() == []

    async def test_context_is_edited_and_removed(self, admin_client):
        r = await admin_client.post(
            '/api/schedules',
            json={
                'description': 'x',
                'schedule_type': 'days',
                'context': 'notes',
            },
        )
        sid = r.json()['id']
        r = await admin_client.put(
            f'/api/schedules/{sid}', json={'context': 'new notes'}
        )
        assert r.json()['context'] == 'new notes'
        r = await admin_client.put(
            f'/api/schedules/{sid}', json={'context': ''}
        )
        assert r.json()['context'] is None
        r = await admin_client.put(
            f'/api/schedules/{sid}',
            json={'context': 'x' * (CONTEXT_MAX_CHARS + 1)},
        )
        assert r.status_code == 400


class TestRunsReadTheContext:
    async def test_every_run_gets_the_context_in_its_prompt(
        self, admin_client, admin_user
    ):
        r = await admin_client.post(
            '/api/schedules',
            json={
                'description': DRAFT['prompt'],
                'schedule_type': 'days',
                'context': DRAFT['context'],
            },
        )
        sid = r.json()['id']
        task = Task(
            id=str(uuid.uuid4()),
            schedule_id=sid,
            created_by=admin_user.id,
            title='run',
            description=DRAFT['prompt'],
            status=TaskStatus.PENDING,
        )
        bundle = await build_system_extra(task, None)
        assert DRAFT['context'] in bundle.system_extra
        assert '## Schedule background' in bundle.system_extra

        bare = await admin_client.post(
            '/api/schedules',
            json={'description': 'plain', 'schedule_type': 'days'},
        )
        task.schedule_id = bare.json()['id']
        bundle = await build_system_extra(task, None)
        assert '## Schedule background' not in bundle.system_extra
