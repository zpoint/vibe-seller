"""A store's Amazon Ads authorization stops working: this side follows.

The ads service is a stand-in behind ``httpx.MockTransport`` (the real
client, :func:`app.ads_client.call`, talks to it), so the typed code on
its dead-grant refusal — ``X-Error-Code: authorization_lapsed`` —
reaches the code that acts on it. What these hold:

* the first typed dead-grant answer an agent's call gets moves the store
  off the API at once: not authorized, reads revoked, the task is noted,
  open pages hear it, and the agent is answered typed (no raw 502) —
  whether this very call found the lapse or the service's own check
  found it before;
* the next task on that store is told its ads go through the browser;
* a store a person revoked in Settings is answered typed without a call
  to the service, its task is noted the authorization was removed, and
  its next task is told the browser path; a lapsed store unbound in
  Settings leaves the bar;
* re-authorizing (the Settings sync reads it) brings the API back.

Every value is invented.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
import uuid

import httpx
import pytest
from sqlalchemy import select

from app import ads_client, ads_routing, task_runner_context
from app.events.bus import event_bus
from app.models.store import Store
from app.models.task import Task
from app.models.task_message import TaskMessage

pytestmark = pytest.mark.workflow


def _iso(days: float = 0.0) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


class Service:
    """The ads service's store rows and its answers, steered by the test."""

    def __init__(self) -> None:
        #: local_id -> 'authorized' | 'revoked_unnoticed' | 'lapsed'
        self.grant: dict[str, str] = {}
        self.names: dict[str, str] = {}
        self.calls: list[str] = []

    def _rows(self) -> list[dict]:
        rows = []
        for local_id, name in self.names.items():
            state = self.grant.get(local_id)
            lapsed = state == 'lapsed'
            live = state in ('authorized', 'revoked_unnoticed')
            rows.append({
                'local_id': local_id,
                'name': name,
                'marketplace': 'SA' if state else None,
                'store_key': f'sk_{local_id[:6]}' if state else None,
                'authorized': live,
                'authorized_at': _iso(-1) if state else None,
                'expires_at': _iso(364) if state else None,
                'lapsed': (
                    {'reason': 'revoked', 'at': _iso()} if lapsed else None
                ),
            })
        return rows

    def _key_of(self, request: httpx.Request) -> str | None:
        key = request.url.params.get('store_key', '')
        return next(
            (
                local_id
                for local_id in self.names
                if key == f'sk_{local_id[:6]}'
            ),
            None,
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if path.startswith('/me/stores/') and path.endswith('/unbind'):
            self.grant.pop(path.split('/')[3], None)
            return self._answer(200, {'stores': self._rows()})
        if path == '/me/stores':
            if request.method == 'POST':
                for s in json.loads(request.content)['stores']:
                    self.names[s['local_id']] = s['name']
            return self._answer(200, {'stores': self._rows()})
        local_id = self._key_of(request)
        state = self.grant.get(local_id or '')
        if path.startswith('/live/') and state == 'revoked_unnoticed':
            # The token refresh this live call makes is what finds it.
            self.grant[local_id] = 'lapsed'
            state = 'lapsed'
        if state == 'lapsed':
            # Found now, or by the service's own check before: every
            # call for the store is refused the same typed way.
            return self._answer(
                502,
                {
                    'detail': (
                        'The authorization for store '
                        f'{self.names[local_id]!r} no longer refreshes. '
                        'A person must re-authorize the store in '
                        'Settings; nothing the caller sends can fix it.'
                    )
                },
                code='authorization_lapsed',
            )
        if path.startswith('/live/'):
            return self._answer(200, {'campaigns': []})
        return self._answer(200, {'rows': []})

    def _answer(
        self, status: int, body: dict, code: str | None = None
    ) -> httpx.Response:
        headers = {}
        if code:
            headers['X-Error-Code'] = code
        return httpx.Response(status, json=body, headers=headers)


@pytest.fixture
def service(monkeypatch):
    fake = Service()

    async def credentials(_session):
        return 'https://ads.example', 'vas_secret'

    async def client(*_sources):
        return httpx.AsyncClient(transport=httpx.MockTransport(fake.handle))

    monkeypatch.setattr(ads_client, '_credentials', credentials)
    monkeypatch.setattr(ads_client, 'release_client', client)
    monkeypatch.setattr(ads_client, '_refuse_production', lambda host: None)
    return fake


@pytest.fixture
async def store(override_async_session, service):
    async with override_async_session() as db:
        made = Store(
            id=str(uuid.uuid4()),
            name='acme',
            browser_backend='ziniao',
            created_at=_iso(),
            updated_at=_iso(),
        )
        db.add(made)
        await db.commit()
    service.grant[made.id] = 'authorized'
    return made.id


@pytest.fixture
def events():
    queue = event_bus.subscribe()
    yield queue
    event_bus.unsubscribe(queue)


async def _synced(admin_client) -> None:
    response = await admin_client.post('/api/ads/stores/sync', json={})
    assert response.status_code == 200, response.text


async def _task(maker, store_id: str) -> str:
    async with maker() as db:
        task = Task(
            id=str(uuid.uuid4()),
            title='check the ads',
            store_id=store_id,
            status='running',
            created_by='admin',
            created_at=_iso(),
            updated_at=_iso(),
        )
        db.add(task)
        await db.commit()
        return task.id


async def _store(maker, store_id: str) -> Store:
    async with maker() as db:
        return await db.get(Store, store_id)


async def _notes(maker, task_id: str) -> list[dict]:
    async with maker() as db:
        rows = (
            await db.execute(
                select(TaskMessage.content).where(
                    TaskMessage.task_id == task_id,
                    TaskMessage.role == 'notice',
                )
            )
        ).scalars()
        return [json.loads(c) for c in rows]


class TestTheFirstDeadGrantAnswer:
    async def test_flips_the_store_and_answers_the_agent_typed(
        self, admin_client, service, store, override_async_session, events
    ):
        await _synced(admin_client)
        assert (await _store(override_async_session, store)).ads_authorized
        task_id = await _task(override_async_session, store)
        service.grant[store] = 'revoked_unnoticed'

        response = await admin_client.post(
            '/api/ads/call',
            json={'path': '/live/campaigns', 'task_id': task_id},
        )

        # Typed for the agent: carry on in the browser; no raw 502.
        assert response.status_code == 409, response.text
        detail = response.json()['detail']
        assert detail['code'] == 'ads_api_unavailable'
        assert detail['state'] == 'revoked'
        assert 'browser' in detail['message']
        assert '502' not in detail['message']
        # The store left the API at once, and reads revoked.
        row = await _store(override_async_session, store)
        assert row.ads_authorized is False
        assert row.ads_lapse_reason == 'revoked'
        # The task page shows the re-authorize note; the bar lists it.
        assert await _notes(override_async_session, task_id) == [
            {'kind': 'ads_auth', 'store_id': store}
        ]
        attention = (await admin_client.get('/api/ads/attention')).json()
        assert [(i['store_id'], i['state']) for i in attention['items']] == [
            (store, 'revoked')
        ]
        seen = []
        while not events.empty():
            seen.append(json.loads(events.get_nowait()).get('type'))
        assert 'ads_auth' in seen

    async def test_the_next_task_is_told_the_browser_path(
        self, admin_client, service, store, override_async_session
    ):
        await _synced(admin_client)
        first = await _task(override_async_session, store)
        hosted = await task_runner_context.ads_store_note(
            await _store(override_async_session, store)
        )
        service.grant[store] = 'revoked_unnoticed'
        await admin_client.post(
            '/api/ads/call', json={'path': '/live/campaigns', 'task_id': first}
        )

        note = await task_runner_context.ads_store_note(
            await _store(override_async_session, store)
        )

        assert hosted == ads_routing.store_note(True)
        # The next task's prompt says its ads go the browser's way (an
        # empty note is the same: no store is bound any more).
        assert note in ('', ads_routing.store_note(False))

        # And if its agent asks anyway, it is told the same, typed, with
        # no call to the service at all.
        second = await _task(override_async_session, store)
        before = len(service.calls)
        response = await admin_client.post(
            '/api/ads/call', json={'path': '/live/campaigns', 'task_id': second}
        )
        assert response.status_code == 409, response.text
        assert response.json()['detail']['code'] == 'ads_api_unavailable'
        assert service.calls[before:] == []
        assert await _notes(override_async_session, second) == [
            {'kind': 'ads_auth', 'store_id': store}
        ]


class TestALapseTheServiceFoundFirst:
    async def test_the_first_call_flips_the_store_at_once(
        self, admin_client, service, store, override_async_session
    ):
        """The service's own grant check marked it before any call of
        ours failed; the agent's first read — of synced data, no token
        needed — is refused typed, and that is enough."""
        await _synced(admin_client)
        task_id = await _task(override_async_session, store)
        service.grant[store] = 'lapsed'

        response = await admin_client.post(
            '/api/ads/call', json={'path': '/facts/rollup', 'task_id': task_id}
        )

        assert response.status_code == 409, response.text
        assert response.json()['detail']['code'] == 'ads_api_unavailable'
        row = await _store(override_async_session, store)
        assert row.ads_lapse_reason == 'revoked'
        assert not row.ads_authorized
        assert await _notes(override_async_session, task_id) == [
            {'kind': 'ads_auth', 'store_id': store}
        ]


class TestReauthorizing:
    async def test_re_authorizing_brings_the_api_back(
        self, admin_client, service, store, override_async_session
    ):
        await _synced(admin_client)
        task_id = await _task(override_async_session, store)
        service.grant[store] = 'revoked_unnoticed'
        await admin_client.post(
            '/api/ads/call',
            json={'path': '/live/campaigns', 'task_id': task_id},
        )
        assert not (await _store(override_async_session, store)).ads_authorized

        service.grant[store] = 'authorized'
        # The consent finished: Settings reads the stores (its sync).
        await _synced(admin_client)
        again = await _task(override_async_session, store)
        response = await admin_client.post(
            '/api/ads/call', json={'path': '/facts/rollup', 'task_id': again}
        )

        assert response.status_code == 200, response.text

        async def hosted() -> bool:
            row = await _store(override_async_session, store)
            return bool(row.ads_authorized) and row.ads_lapse_reason is None

        assert await hosted()
        note = await task_runner_context.ads_store_note(
            await _store(override_async_session, store)
        )
        assert note == ads_routing.store_note(True)


class TestRevokedInSettings:
    async def test_the_agent_is_told_without_a_call(
        self, admin_client, service, store, override_async_session
    ):
        await _synced(admin_client)
        task_id = await _task(override_async_session, store)
        unbound = await admin_client.post(
            f'/api/ads/stores/{store}/unbind', json={}
        )
        assert unbound.status_code == 200, unbound.text
        before = len(service.calls)

        response = await admin_client.post(
            '/api/ads/call', json={'path': '/facts/rollup', 'task_id': task_id}
        )

        # Typed, as for a lapse: its ads go through the browser now.
        assert response.status_code == 409, response.text
        detail = response.json()['detail']
        assert detail['code'] == 'ads_api_unavailable'
        assert detail['state'] == 'not_authorized'
        assert 'browser' in detail['message']
        assert 'Settings' in detail['message']
        assert service.calls[before:] == []
        # The task page says the authorization was removed — once.
        again = await admin_client.post(
            '/api/ads/call', json={'path': '/facts/rollup', 'task_id': task_id}
        )
        assert again.status_code == 409, again.text
        assert await _notes(override_async_session, task_id) == [
            {'kind': 'ads_auth', 'store_id': store, 'removed': True}
        ]
        note = await task_runner_context.ads_store_note(
            await _store(override_async_session, store)
        )
        assert note in ('', ads_routing.store_note(False))

    async def test_a_lapsed_store_unbound_leaves_the_bar(
        self, admin_client, service, store, override_async_session, events
    ):
        await _synced(admin_client)
        task_id = await _task(override_async_session, store)
        service.grant[store] = 'revoked_unnoticed'
        await admin_client.post(
            '/api/ads/call',
            json={'path': '/live/campaigns', 'task_id': task_id},
        )
        attention = (await admin_client.get('/api/ads/attention')).json()
        assert [i['store_id'] for i in attention['items']] == [store]
        while not events.empty():
            events.get_nowait()

        unbound = await admin_client.post(
            f'/api/ads/stores/{store}/unbind', json={}
        )

        assert unbound.status_code == 200, unbound.text
        # The settings row reads it from the answer; open pages hear it.
        assert unbound.json()['auth'][store]['state'] is None
        seen = []
        while not events.empty():
            seen.append(json.loads(events.get_nowait()).get('type'))
        assert 'ads_auth' in seen
        row = await _store(override_async_session, store)
        assert row.ads_lapse_reason is None
        assert not row.ads_authorized
        attention = (await admin_client.get('/api/ads/attention')).json()
        assert attention['items'] == []
