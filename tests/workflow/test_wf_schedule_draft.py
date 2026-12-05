"""A chat becomes a schedule the user saves (app/routers/schedule_drafts.py).

The agent drafts; the user saves through the ordinary create route. Pins:
the draft is persisted on the task and pushed to the UI; its scope is
stated and a store task cannot reach past its store; a draft is in one
state and becomes at most one schedule; closing the form dismisses it;
what the user did reaches the agent's next turn once; the schedule and
its task link both ways; the schedule's context reaches every run.
"""

import asyncio
import json
import uuid

import pytest
from sqlalchemy import func, select

from app import database as _db
from app.events.bus import event_bus
from app.models.schedule import Schedule
from app.models.store import Store
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.routers.schedule_drafts import CONTEXT_MAX_CHARS, DRAFT_ROLE
from app.task_runner import build_system_extra
from app.task_states import TaskStatus
from tests.workflow.conftest import wait_for_task

pytestmark = pytest.mark.workflow

DRAFT = {
    'title': 'Daily sales summary',
    'prompt': 'Export yesterday sales, total by SKU, send to the group.',
    'context': '## Path\nReports > Business Reports > By SKU',
    'scope': 'all_stores',
}
STORE_DRAFT = {**DRAFT, 'scope': 'store'}


async def _task(
    admin_user, *, store_id=None, parent_task_id=None, status=None
) -> str:
    task_id = str(uuid.uuid4())
    async with _db.async_session() as db:
        db.add(
            Task(
                id=task_id,
                store_id=store_id,
                parent_task_id=parent_task_id,
                created_by=admin_user.id,
                title='chat',
                status=status or TaskStatus.COMPLETED,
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


async def _drafts(task_id: str) -> list[dict]:
    async with _db.async_session() as db:
        rows = (
            await db.execute(
                select(TaskMessage)
                .where(
                    TaskMessage.task_id == task_id,
                    TaskMessage.role == DRAFT_ROLE,
                )
                .order_by(TaskMessage.seq)
            )
        ).scalars()
        return [json.loads(r.content) for r in rows]


async def _schedule_count() -> int:
    async with _db.async_session() as db:
        return await db.scalar(select(func.count()).select_from(Schedule))


def _drain(queue) -> list[dict]:
    out = []
    while not queue.empty():
        out.append(json.loads(queue.get_nowait()))
    return out


async def _draft(client, task_id, body=None) -> str:
    r = await client.post(
        f'/api/tasks/{task_id}/schedule-draft', json=body or DRAFT
    )
    assert r.status_code == 200, r.text
    return r.json()['draft_id']


def _save_body(task_id, draft_id, **extra) -> dict:
    return {
        'title': DRAFT['title'],
        'description': DRAFT['prompt'],
        'context': DRAFT['context'],
        'schedule_type': 'weekly',
        'schedule_day': 1,
        'schedule_time': '09:00',
        'draft': {'task_id': task_id, 'draft_id': draft_id},
        **extra,
    }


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
        [stored] = await _drafts(task_id)
        assert stored['draft_id'] == body['draft_id']
        assert stored['prompt'] == DRAFT['prompt']
        assert stored['context'] == DRAFT['context']
        assert stored['schedule_time'] == '08:30'
        assert (stored['status'], stored['schedule_id']) == ('open', None)
        pushed = [e for e in events if e['type'] == 'schedule_draft']
        assert pushed and pushed[0]['task_id'] == task_id
        assert pushed[0]['draft_id'] == body['draft_id']

    async def test_scope_must_be_stated(self, admin_client, admin_user):
        task_id = await _task(admin_user)
        body = {k: v for k, v in DRAFT.items() if k != 'scope'}
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft', json=body
        )
        assert r.status_code == 422
        assert await _drafts(task_id) == []

    async def test_a_store_task_drafts_for_its_own_store(
        self, admin_client, admin_user
    ):
        store_id = await _store()
        task_id = await _task(admin_user, store_id=store_id)
        await _draft(admin_client, task_id, STORE_DRAFT)
        await _draft(
            admin_client, task_id, {**STORE_DRAFT, 'store_id': store_id}
        )
        stored = await _drafts(task_id)
        assert [d['store_id'] for d in stored] == [store_id, store_id]
        assert stored[-1]['store_name'] == 'acme'
        assert stored[-1]['store_locked'] is True

    @pytest.mark.parametrize(
        'wider',
        [
            {'scope': 'all_stores'},
            {'scope': 'each_store'},
            {'scope': 'store', 'store_id': 'OTHER'},
        ],
    )
    async def test_a_store_task_refuses_a_wider_scope_by_name(
        self, admin_client, admin_user, wider
    ):
        store_id = await _store()
        other = await _store('other')
        task_id = await _task(admin_user, store_id=store_id)
        if wider.get('store_id') == 'OTHER':
            wider = {**wider, 'store_id': other}
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft', json={**DRAFT, **wider}
        )
        assert r.status_code == 400, r.text
        detail = r.json()['detail']
        assert detail['code'] == 'schedule_scope_outside_store'
        assert 'acme' in detail['message']
        assert 'All Stores' in detail['message']
        assert await _drafts(task_id) == []

    async def test_an_all_stores_task_states_its_target(
        self, admin_client, admin_user
    ):
        store_id = await _store()
        task_id = await _task(admin_user)
        await _draft(
            admin_client, task_id, {**STORE_DRAFT, 'store_id': store_id}
        )
        await _draft(admin_client, task_id, DRAFT)
        await _draft(admin_client, task_id, {**DRAFT, 'scope': 'each_store'})
        one, every, each = await _drafts(task_id)
        assert (one['store_id'], one['per_store']) == (store_id, False)
        assert (every['store_id'], every['per_store']) == (None, False)
        assert (each['store_id'], each['per_store']) == (None, True)
        assert not any(d['store_locked'] for d in (one, every, each))

    @pytest.mark.parametrize(
        'body,status',
        [
            ({'scope': 'store'}, 400),  # which store?
            ({'scope': 'all_stores', 'store_id': 'x'}, 400),
            ({'scope': 'store', 'store_id': 'no-such-store'}, 404),
        ],
    )
    async def test_an_all_stores_task_target_must_be_coherent(
        self, admin_client, admin_user, body, status
    ):
        task_id = await _task(admin_user)
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft', json={**DRAFT, **body}
        )
        assert r.status_code == status, r.text
        assert await _drafts(task_id) == []

    async def test_a_sub_task_does_not_draft(self, admin_client, admin_user):
        parent = await _task(admin_user)
        child = await _task(
            admin_user, store_id=await _store(), parent_task_id=parent
        )
        r = await admin_client.post(
            f'/api/tasks/{child}/schedule-draft', json=STORE_DRAFT
        )
        assert r.status_code == 400
        assert await _drafts(child) == []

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

    async def test_a_new_draft_replaces_the_unsaved_ones(
        self, admin_client, admin_user
    ):
        task_id = await _task(admin_user)
        saved = await _draft(admin_client, task_id)
        r = await admin_client.post(
            '/api/schedules', json=_save_body(task_id, saved)
        )
        assert r.status_code == 201, r.text
        dismissed = await _draft(admin_client, task_id)
        await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft/{dismissed}/dismiss'
        )
        queue = event_bus.subscribe()
        try:
            waiting = await _draft(admin_client, task_id)
            newest = await _draft(admin_client, task_id)
            events = _drain(queue)
        finally:
            event_bus.unsubscribe(queue)
        states = {d['draft_id']: d['status'] for d in await _drafts(task_id)}
        assert states == {
            saved: 'saved',
            dismissed: 'superseded',
            waiting: 'superseded',
            newest: 'open',
        }
        updated = {
            e['draft_id']
            for e in events
            if e['type'] == 'schedule_draft_updated'
            and e['status'] == 'superseded'
        }
        assert updated == {dismissed, waiting}


class TestSaveFromDraft:
    async def test_saving_links_the_draft_and_the_task(
        self, admin_client, admin_user
    ):
        task_id = await _task(admin_user)
        draft_id = await _draft(admin_client, task_id)
        queue = event_bus.subscribe()
        try:
            r = await admin_client.post(
                '/api/schedules', json=_save_body(task_id, draft_id)
            )
            events = _drain(queue)
        finally:
            event_bus.unsubscribe(queue)
        assert r.status_code == 201, r.text
        schedule = r.json()
        assert schedule['context'] == DRAFT['context']
        assert schedule['source_task_id'] == task_id
        assert schedule['source_task_title'] == 'chat'
        [stored] = await _drafts(task_id)
        assert (stored['status'], stored['schedule_id']) == (
            'saved',
            schedule['id'],
        )
        pushed = [
            e
            for e in events
            if e['type'] == 'schedule_draft_updated' and e['status'] == 'saved'
        ]
        assert pushed and pushed[0]['schedule_id'] == schedule['id']
        listed = await admin_client.get('/api/schedules')
        [row] = [s for s in listed.json() if s['id'] == schedule['id']]
        assert row['source_task_id'] == task_id

    async def test_a_draft_becomes_one_schedule(self, admin_client, admin_user):
        task_id = await _task(admin_user)
        draft_id = await _draft(admin_client, task_id)
        first = await admin_client.post(
            '/api/schedules', json=_save_body(task_id, draft_id)
        )
        again = await admin_client.post(
            '/api/schedules', json=_save_body(task_id, draft_id)
        )
        assert first.status_code == 201
        assert again.status_code == 409, again.text
        detail = again.json()['detail']
        assert detail['code'] == 'schedule_draft_saved'
        assert detail['schedule_id'] == first.json()['id']
        assert await _schedule_count() == 1

    async def test_a_replaced_draft_cannot_be_saved(
        self, admin_client, admin_user
    ):
        task_id = await _task(admin_user)
        old = await _draft(admin_client, task_id)
        await _draft(admin_client, task_id)
        r = await admin_client.post(
            '/api/schedules', json=_save_body(task_id, old)
        )
        assert r.status_code == 409
        assert r.json()['detail']['code'] == 'schedule_draft_superseded'
        assert await _schedule_count() == 0

    async def test_a_dismissed_draft_can_still_be_saved(
        self, admin_client, admin_user
    ):
        task_id = await _task(admin_user)
        draft_id = await _draft(admin_client, task_id)
        await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft/{draft_id}/dismiss'
        )
        r = await admin_client.post(
            '/api/schedules', json=_save_body(task_id, draft_id)
        )
        assert r.status_code == 201, r.text
        [stored] = await _drafts(task_id)
        assert stored['status'] == 'saved'

    @pytest.mark.parametrize('target', ['other', None])
    async def test_a_store_draft_saves_for_its_store_only(
        self, admin_client, admin_user, target
    ):
        store_id = await _store()
        other = await _store('other')
        task_id = await _task(admin_user, store_id=store_id)
        draft_id = await _draft(admin_client, task_id, STORE_DRAFT)
        r = await admin_client.post(
            '/api/schedules',
            json=_save_body(
                task_id, draft_id, store_id=other if target else None
            ),
        )
        assert r.status_code == 400, r.text
        assert r.json()['detail']['code'] == 'schedule_scope_outside_store'
        assert await _schedule_count() == 0
        [stored] = await _drafts(task_id)
        assert stored['status'] == 'open'

    async def test_an_all_stores_draft_saves_where_the_user_picks(
        self, admin_client, admin_user
    ):
        store_id = await _store()
        task_id = await _task(admin_user)
        draft_id = await _draft(admin_client, task_id)
        r = await admin_client.post(
            '/api/schedules',
            json=_save_body(task_id, draft_id, store_id=store_id),
        )
        assert r.status_code == 201, r.text
        assert r.json()['store_id'] == store_id

    async def test_the_saved_card_shows_where_it_was_saved(
        self, admin_client, admin_user
    ):
        store_id = await _store()
        task_id = await _task(admin_user)
        draft_id = await _draft(
            admin_client, task_id, {**DRAFT, 'scope': 'each_store'}
        )
        r = await admin_client.post(
            '/api/schedules',
            json=_save_body(task_id, draft_id, store_id=store_id),
        )
        assert r.status_code == 201, r.text
        [stored] = await _drafts(task_id)
        assert (
            stored['store_id'],
            stored['store_name'],
            stored['per_store'],
        ) == (
            store_id,
            'acme',
            False,
        )

    async def test_drafting_after_an_unheard_save_says_so(
        self, admin_client, admin_user
    ):
        task_id = await _task(admin_user)
        first = await _draft(admin_client, task_id)
        await admin_client.post(
            '/api/schedules', json=_save_body(task_id, first)
        )
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft', json=DRAFT
        )
        assert r.status_code == 200, r.text
        assert 'SECOND schedule' in r.json()['next']
        saved, _ = await _drafts(task_id)
        assert (saved['status'], saved['outcome_told']) == ('saved', True)
        # Told once: the next draft says nothing more about it.
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft', json=DRAFT
        )
        assert 'SECOND schedule' not in r.json()['next']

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
        assert await _schedule_count() == 0

    async def test_deleting_the_task_keeps_the_schedule(
        self, admin_client, admin_user
    ):
        task_id = await _task(admin_user)
        draft_id = await _draft(admin_client, task_id)
        r = await admin_client.post(
            '/api/schedules', json=_save_body(task_id, draft_id)
        )
        sid = r.json()['id']
        d = await admin_client.delete(f'/api/tasks/{task_id}')
        assert d.status_code in (200, 204), d.text
        r = await admin_client.get(f'/api/schedules/{sid}')
        assert r.status_code == 200
        assert r.json()['source_task_id'] == task_id
        assert r.json()['source_task_title'] is None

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


class TestDismiss:
    async def test_closing_the_form_dismisses_the_draft(
        self, admin_client, admin_user
    ):
        task_id = await _task(admin_user)
        draft_id = await _draft(admin_client, task_id)
        url = f'/api/tasks/{task_id}/schedule-draft/{draft_id}/dismiss'
        queue = event_bus.subscribe()
        try:
            r = await admin_client.post(url)
            events = _drain(queue)
        finally:
            event_bus.unsubscribe(queue)
        assert r.status_code == 200
        assert r.json()['status'] == 'dismissed'
        assert any(
            e['type'] == 'schedule_draft_updated' and e['status'] == 'dismissed'
            for e in events
        )
        again = await admin_client.post(url)
        assert again.status_code == 200
        assert again.json()['status'] == 'dismissed'
        assert await _schedule_count() == 0

    async def test_a_saved_draft_is_not_dismissed(
        self, admin_client, admin_user
    ):
        task_id = await _task(admin_user)
        draft_id = await _draft(admin_client, task_id)
        await admin_client.post(
            '/api/schedules', json=_save_body(task_id, draft_id)
        )
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft/{draft_id}/dismiss'
        )
        assert r.status_code == 409
        [stored] = await _drafts(task_id)
        assert stored['status'] == 'saved'

    async def test_an_unknown_draft_is_404(self, admin_client, admin_user):
        task_id = await _task(admin_user)
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft/nope/dismiss'
        )
        assert r.status_code == 404


def _turns(fake, task_id) -> list[str]:
    return [
        call.prompt if call.action == 'run' else call.message
        for call in fake.get_calls(task_id=task_id)
    ]


async def _delivered(fake, task_id, count=1) -> list[str]:
    """What reached the agent, per turn: a run's prompt or a message.

    A follow-up starts off the request path; wait for ``count`` turns.
    """
    for _ in range(100):
        if len(_turns(fake, task_id)) >= count:
            break
        await asyncio.sleep(0.05)
    return _turns(fake, task_id)


class TestTheAgentHearsWhatTheUserDid:
    """The agent is never held on the form; its next turn says what the
    user did with the draft, once — on every route a turn can take."""

    async def _closed(self, client, admin_user, **task_kw):
        task_id = await _task(admin_user, **task_kw)
        draft_id = await _draft(client, task_id)
        await client.post(
            f'/api/tasks/{task_id}/schedule-draft/{draft_id}/dismiss'
        )
        return task_id

    async def test_a_finished_task_resumes_knowing_it_was_cancelled(
        self, admin_client, admin_user, install_fake_agent
    ):
        task_id = await self._closed(admin_client, admin_user)
        r = await admin_client.post(
            f'/api/tasks/{task_id}/messages',
            json={'content': 'ok, just send me the table then'},
        )
        assert r.status_code == 200, r.text
        [turn] = await _delivered(install_fake_agent, task_id)
        assert 'without saving it' in turn
        assert turn.rstrip().endswith('ok, just send me the table then')

    async def test_told_once(
        self, admin_client, admin_user, install_fake_agent
    ):
        task_id = await self._closed(admin_client, admin_user)
        for n, text in enumerate(('first', 'second'), start=1):
            await admin_client.post(
                f'/api/tasks/{task_id}/messages', json={'content': text}
            )
            await _delivered(install_fake_agent, task_id, n)
            await wait_for_task(admin_client, task_id, 'completed')
        first, second = (await _delivered(install_fake_agent, task_id, 2))[-2:]
        assert 'without saving it' in first
        assert 'without saving it' not in second
        [stored] = await _drafts(task_id)
        assert stored['outcome_told'] is True

    async def test_a_running_agent_hears_it_with_the_next_message(
        self, admin_client, admin_user, install_fake_agent
    ):
        task_id = await self._closed(
            admin_client, admin_user, status=TaskStatus.RUNNING
        )
        install_fake_agent._running[task_id] = True
        await admin_client.post(
            f'/api/tasks/{task_id}/messages', json={'content': 'go on'}
        )
        [msg] = install_fake_agent.get_calls(
            task_id=task_id, action='send_message'
        )
        assert 'without saving it' in msg.message

    async def test_a_waiting_task_is_woken_with_it(
        self, admin_client, admin_user, install_fake_agent
    ):
        task_id = await self._closed(
            admin_client, admin_user, status=TaskStatus.WAITING
        )
        await admin_client.post(
            f'/api/tasks/{task_id}/messages', json={'content': 'carry on'}
        )
        async with _db.async_session() as db:
            task = await db.get(Task, task_id)
        trigger = json.loads(task.wait_condition)['trigger_data']
        assert 'without saving it' in trigger
        assert trigger.rstrip().endswith('carry on')

    async def test_a_saved_draft_is_reported_too(
        self, admin_client, admin_user, install_fake_agent
    ):
        task_id = await _task(admin_user)
        draft_id = await _draft(admin_client, task_id)
        await admin_client.post(
            '/api/schedules', json=_save_body(task_id, draft_id)
        )
        await admin_client.post(
            f'/api/tasks/{task_id}/messages', json={'content': 'thanks'}
        )
        [turn] = await _delivered(install_fake_agent, task_id)
        assert 'saved your schedule draft' in turn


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
