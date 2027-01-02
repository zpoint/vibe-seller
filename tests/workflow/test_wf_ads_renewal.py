"""Renewing a store's Amazon Ads authorization, through the routes.

The ads service is faked at :mod:`app.ads_client` (what is tested is what
this side does with its answers); the store's browser is a stand-in CDP
proxy speaking the few commands the consent tab sends. What these hold:

* the store sync carries each store's derived state, and the bar's
  endpoint lists the stores to renew (admins may renew; members are told
  to ask);
* a minted link is watched in the background until the service reports
  how its consent ended — through an outage, and across a restart — and
  forgotten when it does or when the link expires;
* stores waiting together share one look at the service, and each
  still hears of its own consent for as long as its link can be used;
* the consent tab opens in the store's browser, its moves are reported,
  and a return from Amazon makes the watcher look at once;
* an ad task on a store to renew is noted once.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace
import uuid

from aiohttp import web
import pytest
from sqlalchemy import select

from app import ads_client, ads_consent, ads_consent_tab
from app.events.bus import event_bus
from app.models.app_settings import AppSettings
from app.models.store import Store
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.sync import jobs as sync_jobs
from tests.workflow.conftest import real_sleep

pytestmark = pytest.mark.workflow

#: The product's own interval, before a test shortens it.
LOOK_EVERY = ads_consent.POLL_SECONDS


def _iso(days: float = 0.0) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


class FakeService:
    """The ads service's answers, steered by the test."""

    def __init__(self):
        self.rows: list[dict] = []
        self.failures = 0
        self.calls: list[str] = []
        #: Cleared by a test to keep the store list unanswered; an answer
        #: held back is still the one from when it was asked for.
        self.answering = asyncio.Event()
        self.answering.set()
        self.unanswered = 0

    def looks(self) -> int:
        """How many times the store list was asked for."""
        return self.calls.count('/me/stores')

    async def store_list(self) -> dict:
        answer = {'stores': list(self.rows)}
        self.unanswered += 1
        try:
            await self.answering.wait()
        finally:
            self.unanswered -= 1
        return answer

    def row(self, store_id: str, name: str, **kw) -> dict:
        base = {
            'local_id': store_id,
            'name': name,
            'marketplace': 'SA',
            'store_key': f'sk_{store_id[:6]}',
            'authorized': True,
            'last_consent': None,
            'authorized_at': _iso(-300),
            'expires_at': _iso(65),
            'lapsed': None,
        }
        return {**base, **kw}


@pytest.fixture
def service(monkeypatch):
    fake = FakeService()

    async def credentials(_session):
        return 'https://ads.example', 'vas_secret'

    async def call(
        _session, path, *, method='GET', params=None, json_body=None, **kw
    ):
        fake.calls.append(path)
        if path == '/me/stores':
            if fake.failures:
                fake.failures -= 1
                raise ads_client.AdsServiceError(
                    'Could not reach the ads service'
                )
            return await fake.store_list()
        if path == '/auth-url':
            return {
                'url': f'https://www.amazon.com/ap/oa?client_id=x&state={uuid.uuid4().hex[:8]}',
                'expires_in': 1800,
            }
        return {}

    monkeypatch.setattr(ads_client, '_credentials', credentials)
    monkeypatch.setattr(ads_client, 'call', call)
    monkeypatch.setattr(ads_consent, 'POLL_SECONDS', 0.05)
    return fake


@pytest.fixture
async def stores(override_async_session):
    async with override_async_session() as db:
        made = []
        for name in ('Shop A', 'Shop B'):
            store = Store(
                id=str(uuid.uuid4()),
                name=name,
                browser_backend='ziniao',
                created_at=_iso(),
                updated_at=_iso(),
            )
            db.add(store)
            made.append(store)
        await db.commit()
        return [(s.id, s.name) for s in made]


@pytest.fixture
def events():
    queue = event_bus.subscribe()
    yield queue
    event_bus.unsubscribe(queue)


async def _next(queue, kind: str, timeout: float = 3.0, **match) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        left = deadline - asyncio.get_running_loop().time()
        assert left > 0, f'no {kind} event'
        data = json.loads(await asyncio.wait_for(queue.get(), left))
        if data.get('type') == kind and all(
            data.get(k) == v for k, v in match.items()
        ):
            return data


async def _pending(maker) -> dict:
    async with maker() as db:
        row = await db.get(AppSettings, ads_consent.PENDING_KEY)
        return json.loads(row.value) if row else {}


class TestTheStateIsShown:
    async def test_the_sync_carries_each_stores_state(
        self, admin_client, service, stores
    ):
        (a, name_a), (b, name_b) = stores
        service.rows = [
            service.row(a, name_a, expires_at=_iso(25)),
            service.row(
                b,
                name_b,
                authorized=False,
                lapsed={'reason': 'revoked', 'at': _iso()},
            ),
        ]
        body = (await admin_client.post('/api/ads/stores/sync', json={})).json()

        assert body['auth'][a]['state'] == 'expiring'
        assert body['auth'][a]['days_left'] == 25
        assert body['auth'][b]['state'] == 'revoked'

    async def test_the_bar_lists_the_stores_to_renew_for_an_admin(
        self, admin_client, service, stores
    ):
        (a, name_a), (b, name_b) = stores
        service.rows = [
            service.row(a, name_a, expires_at=_iso(25)),
            service.row(
                b,
                name_b,
                authorized=False,
                lapsed={'reason': 'expired', 'at': _iso()},
            ),
        ]
        await admin_client.post('/api/ads/stores/sync', json={})

        body = (await admin_client.get('/api/ads/attention')).json()

        assert body['admin'] is True
        assert [(i['store_id'], i['state']) for i in body['items']] == [
            (b, 'expired'),
            (a, 'expiring'),
        ]

    async def test_a_member_learns_of_it_but_is_not_the_one_to_renew(
        self, admin_client, member_client, service, stores
    ):
        (a, name_a), _ = stores
        service.rows = [service.row(a, name_a, expires_at=_iso(10))]
        await admin_client.post('/api/ads/stores/sync', json={})

        body = (await member_client.get('/api/ads/attention')).json()

        assert body['admin'] is False
        assert [i['store_id'] for i in body['items']] == [a]

    @pytest.mark.parametrize(
        ('days', 'asked'), [(31, False), (30, True), (29, True), (28, True)]
    )
    async def test_the_bar_asks_from_thirty_days_before_the_end(
        self, admin_client, service, stores, days, asked
    ):
        (a, name_a), _ = stores
        # Half an hour short of the day, so the count reads exactly days.
        ends = _iso(days - 1 / 48)
        service.rows = [service.row(a, name_a, expires_at=ends)]
        body = (await admin_client.post('/api/ads/stores/sync', json={})).json()

        assert body['auth'][a]['days_left'] == days
        assert body['auth'][a]['state'] == ('expiring' if asked else 'ok')
        items = (await admin_client.get('/api/ads/attention')).json()['items']
        assert [i['store_id'] for i in items] == ([a] if asked else [])


class TestTheConsentIsWatched:
    async def test_the_outcome_is_found_without_a_click(
        self, admin_client, service, stores, events, override_async_session
    ):
        (a, name_a), (b, name_b) = stores
        service.rows = [service.row(a, name_a)]
        await admin_client.get(f'/api/ads/stores/{b}/auth-url')
        assert b in await _pending(override_async_session)

        service.rows = [
            service.row(a, name_a),
            service.row(
                b, name_b, last_consent={'result': 'bound', 'at': _iso(0.0001)}
            ),
        ]
        done = await _next(events, 'ads_auth', store_id=b)

        assert done['result'] == 'bound'
        async with override_async_session() as db:
            assert (await db.get(Store, b)).ads_authorized is True
        await _let_go(override_async_session, b)

    async def test_an_outage_is_waited_out(
        self, admin_client, service, stores, events
    ):
        (a, name_a), _ = stores
        service.rows = []
        await admin_client.get(f'/api/ads/stores/{a}/auth-url')
        service.failures = 3
        service.rows = [
            service.row(
                a,
                name_a,
                last_consent={'result': 'no_profiles', 'at': _iso(0.0001)},
            )
        ]

        done = await _next(events, 'ads_auth', store_id=a)

        assert done['result'] == 'no_profiles'
        assert service.failures == 0

    async def test_a_restart_keeps_waiting(
        self, admin_client, service, stores, events, override_async_session
    ):
        (a, name_a), _ = stores
        await admin_client.get(f'/api/ads/stores/{a}/auth-url')
        await ads_consent.stop_all()  # the server stopping
        assert a in await _pending(override_async_session)

        service.rows = [
            service.row(
                a, name_a, last_consent={'result': 'bound', 'at': _iso(0.0001)}
            )
        ]
        await ads_consent.resume_all()  # the server starting again

        assert (await _next(events, 'ads_auth', store_id=a))[
            'result'
        ] == 'bound'

    async def test_an_expired_link_is_let_go(
        self, admin_client, service, stores, override_async_session
    ):
        (a, _), _ = stores
        async with override_async_session() as db:
            await ads_consent.begin(db, a, 'https://www.amazon.com/ap/oa?x', 0)

        await _let_go(override_async_session, a)


async def _let_go(maker, store_id: str) -> None:
    """Wait for the watcher to drop the store's stored link. Not a fixed
    sleep: ``fast_polling`` cuts every ``asyncio.sleep`` to 10 ms."""

    async def gone() -> bool:
        return store_id not in await _pending(maker)

    await _until(gone)


async def _until(condition, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not await condition():
        assert asyncio.get_running_loop().time() < deadline
        await real_sleep(0.01)


class TestSeveralStoresWait:
    """Stores waiting for a consent at the same time."""

    @pytest.fixture
    async def shops(self, stores, override_async_session):
        """Four stores: enough that a look each stands out."""
        async with override_async_session() as db:
            more = [
                Store(
                    id=str(uuid.uuid4()),
                    name=name,
                    browser_backend='ziniao',
                    created_at=_iso(),
                    updated_at=_iso(),
                )
                for name in ('Shop C', 'Shop D')
            ]
            db.add_all(more)
            await db.commit()
            return [*stores, *((s.id, s.name) for s in more)]

    @pytest.fixture
    def clock(self, monkeypatch):
        """The links' clock, moved by the test."""
        clock = SimpleNamespace(now=datetime.now(UTC))
        monkeypatch.setattr(ads_consent, '_now', lambda: clock.now)
        return clock

    async def _mint(self, client, *shops) -> None:
        for store_id, _ in shops:
            answer = await client.get(f'/api/ads/stores/{store_id}/auth-url')
            assert answer.status_code == 200

    def _ended(self, service, shop, result='bound', at=None) -> dict:
        return service.row(
            *shop,
            authorized=result == 'bound',
            last_consent={'result': result, 'at': at or _iso(0.0001)},
        )

    # What the service is asked.

    async def test_more_stores_do_not_mean_more_looks(
        self, admin_client, service, shops
    ):
        await self._mint(admin_client, *shops, *shops)
        loop = asyncio.get_running_loop()
        before, start = service.looks(), loop.time()
        await real_sleep(20 * ads_consent.POLL_SECONDS)
        ticks = (loop.time() - start) / ads_consent.POLL_SECONDS

        assert 0 < service.looks() - before <= ticks + 1

    async def test_the_looks_end_with_the_last_link(
        self, admin_client, service, shops, clock, override_async_session
    ):
        a, b, *_ = shops
        await self._mint(admin_client, a)
        clock.now += timedelta(minutes=10)
        await self._mint(admin_client, b)
        clock.now += timedelta(minutes=20, seconds=1)

        async def only_b():
            return set(await _pending(override_async_session)) == {b[0]}

        await _until(only_b)
        clock.now += timedelta(minutes=10)

        async def none():
            return not await _pending(override_async_session)

        await _until(none)
        looks = service.looks()
        await real_sleep(5 * ads_consent.POLL_SECONDS)
        assert service.looks() == looks

    # What the page is told, and when.

    def test_a_finished_consent_is_looked_for_every_ten_seconds(self):
        assert LOOK_EVERY <= 10

    async def test_each_store_hears_of_its_own_consent(
        self, admin_client, service, shops, events, override_async_session
    ):
        a, b, c, _ = shops
        await self._mint(admin_client, a, b, c)

        service.rows = [self._ended(service, a)]
        assert (await _next(events, 'ads_auth', store_id=a[0]))[
            'result'
        ] == 'bound'
        # What the page reads on that event.
        body = (await admin_client.post('/api/ads/stores/sync', json={})).json()
        assert body['auth'][a[0]]['state'] == 'ok'
        assert body['auth'][b[0]]['state'] is None

        service.rows.append(self._ended(service, b, 'failed'))
        assert (await _next(events, 'ads_auth', store_id=b[0]))[
            'result'
        ] == 'failed'
        service.rows.append(self._ended(service, c, 'no_profiles'))
        assert (await _next(events, 'ads_auth', store_id=c[0]))[
            'result'
        ] == 'no_profiles'

        async def none():
            return not await _pending(override_async_session)

        await _until(none)

    async def test_a_return_from_amazon_is_looked_at_at_once(
        self, admin_client, service, shops, events, monkeypatch
    ):
        # No tick comes in this test: only the return makes it look.
        monkeypatch.setattr(ads_consent, 'POLL_SECONDS', 3600.0)
        await self._mint(admin_client, *shops)
        await real_sleep(0.05)
        for shop in shops:
            service.rows.append(self._ended(service, shop))
            ads_consent.poke(shop[0])
            await _next(events, 'ads_auth', store_id=shop[0])

    async def test_a_return_during_a_look_gets_a_look_of_its_own(
        self, admin_client, service, shops, events, monkeypatch
    ):
        monkeypatch.setattr(ads_consent, 'POLL_SECONDS', 3600.0)
        a, b, *_ = shops
        await self._mint(admin_client, a, b)
        await real_sleep(0.05)
        service.answering.clear()
        ads_consent.poke(a[0])

        async def asked():
            return service.unanswered > 0

        await _until(asked)
        # The consent ends after that look asked, so it cannot say so.
        service.rows = [self._ended(service, b)]
        ads_consent.poke(b[0])
        await real_sleep(0.05)
        service.answering.set()

        await _next(events, 'ads_auth', store_id=b[0])

    async def test_a_link_minted_late_is_waited_for_to_its_own_end(
        self, admin_client, service, shops, events, proxy, clock
    ):
        a, b, *_ = shops
        await self._mint(admin_client, a, b)
        clock.now += timedelta(minutes=25)
        await self._mint(admin_client, a)
        # Forty minutes after the first link, fifteen into this one.
        clock.now += timedelta(minutes=15)
        await real_sleep(5 * ads_consent.POLL_SECONDS)

        opened = await admin_client.post(f'/api/ads/stores/{a[0]}/open-consent')
        assert opened.json() == {'status': 'opened'}
        service.rows = [
            self._ended(service, a, at=clock.now.isoformat()),
        ]
        await _next(events, 'ads_auth', store_id=a[0], result='bound')

    async def test_a_consent_in_the_links_last_seconds_is_found(
        self, admin_client, service, shops, events, clock, monkeypatch
    ):
        monkeypatch.setattr(ads_consent, 'POLL_SECONDS', 3600.0)
        a, *_ = shops
        await self._mint(admin_client, a)
        await real_sleep(0.05)
        clock.now += timedelta(minutes=29, seconds=58)
        service.rows = [
            self._ended(service, a, at=clock.now.isoformat()),
        ]
        # The next look comes after the link's end.
        clock.now += timedelta(seconds=5)
        ads_consent.poke(a[0])

        await _next(events, 'ads_auth', store_id=a[0], result='bound')

    async def test_a_new_link_after_the_old_one_ended_is_waited_for(
        self,
        admin_client,
        service,
        shops,
        events,
        clock,
        override_async_session,
    ):
        a, *_ = shops
        await self._mint(admin_client, a)
        clock.now += timedelta(minutes=31)

        async def none():
            return not await _pending(override_async_session)

        await _until(none)
        await self._mint(admin_client, a)
        clock.now += timedelta(minutes=1)
        service.rows = [
            self._ended(service, a, at=clock.now.isoformat()),
        ]

        await _next(events, 'ads_auth', store_id=a[0], result='bound')

    # What must not stop the others.

    async def test_a_store_deleted_while_waiting_stops_only_it(
        self, admin_client, service, shops, events, override_async_session
    ):
        a, b, *_ = shops
        await self._mint(admin_client, a, b)
        async with override_async_session() as db:
            await db.delete(await db.get(Store, a[0]))
            await db.commit()
        service.rows = [self._ended(service, a), self._ended(service, b)]

        await _next(events, 'ads_auth', store_id=b[0])

    async def test_deleting_the_last_store_waited_for_ends_the_looks(
        self,
        admin_client,
        service,
        shops,
        mock_browser_wf,
        override_async_session,
    ):
        a, b, *_ = shops
        await self._mint(admin_client, a, b)

        for shop, left in ((a, {b[0]}), (b, set())):
            gone = await admin_client.delete(f'/api/stores/{shop[0]}')
            assert gone.status_code == 200
            # The stored copy too: a restart must not wait for it again.
            assert set(await _pending(override_async_session)) == left

        looks = service.looks()
        await real_sleep(5 * ads_consent.POLL_SECONDS)
        assert service.looks() == looks

    async def test_a_restart_resumes_every_link_still_usable(
        self,
        admin_client,
        service,
        shops,
        events,
        clock,
        override_async_session,
    ):
        a, b, c, _ = shops
        await self._mint(admin_client, a)
        clock.now += timedelta(minutes=20)
        await self._mint(admin_client, b, c)
        await ads_consent.stop_all()  # the server stopping
        clock.now += timedelta(minutes=11)
        await ads_consent.resume_all()  # the server starting again

        assert set(await _pending(override_async_session)) == {b[0], c[0]}
        for shop in (b, c):
            service.rows.append(
                self._ended(service, shop, at=clock.now.isoformat())
            )
            await _next(events, 'ads_auth', store_id=shop[0])


class FakeProxy:
    """The store's CDP proxy, as far as the consent tab talks to it."""

    def __init__(self):
        self.url = ''
        self.closed = False
        self.commands: list[str] = []
        self.client_paths: list[str] = []

    async def handler(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.client_paths.append(request.path)
        async for msg in ws:
            data = json.loads(msg.data)
            method = data['method']
            self.commands.append(method)
            if method == 'Target.createTarget':
                self.url = data['params']['url']
                result = {'targetId': 'T1'}
            elif method == 'Target.getTargetInfo':
                if self.closed:
                    await ws.send_json({
                        'id': data['id'],
                        'error': {'message': 'No target'},
                    })
                    continue
                result = {'targetInfo': {'targetId': 'T1', 'url': self.url}}
            else:
                result = {}
            await ws.send_json({'id': data['id'], 'result': result})
        return ws


@pytest.fixture
async def proxy(monkeypatch):
    fake = FakeProxy()
    app = web.Application()
    app.router.add_get('/{tail:.*}', fake.handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    async def start_session(store, db):
        return SimpleNamespace(proxy_port=port)

    monkeypatch.setattr(
        ads_consent_tab.browser_manager, 'start_session', start_session
    )
    monkeypatch.setattr(ads_consent_tab, 'WATCH_SECONDS', 0.05)
    yield fake
    # The tab first: a server waits out its timeout (25 s here) for a
    # connection that is still open.
    await ads_consent_tab.close_all()
    await runner.cleanup()


class TestTheConsentTab:
    async def test_it_opens_in_the_stores_browser_and_follows_it(
        self, admin_client, service, stores, proxy, events
    ):
        (a, name_a), _ = stores
        link = (await admin_client.get(f'/api/ads/stores/{a}/auth-url')).json()[
            'url'
        ]

        opened = await admin_client.post(f'/api/ads/stores/{a}/open-consent')

        assert opened.json() == {'status': 'opened'}
        assert proxy.url == link
        assert proxy.commands[:3] == [
            'Target.createTarget',
            'VibeMux.holdFront',
            'Target.activateTarget',
        ]
        assert proxy.client_paths == [f'/ads-consent-{a}']
        assert await _next(events, 'ads_consent', store_id=a, status='consent')

        proxy.url = (
            'https://listwizard.cloud/ads-api/ads-binding/callback?code=c'
        )
        service.rows = [
            service.row(
                a, name_a, last_consent={'result': 'bound', 'at': _iso(0.0001)}
            )
        ]
        await _next(events, 'ads_consent', store_id=a, status='returned')
        assert (await _next(events, 'ads_auth', store_id=a))[
            'result'
        ] == 'bound'

    async def test_opening_again_brings_the_same_tab_forward(
        self, admin_client, service, stores, proxy
    ):
        (a, _), _ = stores
        await admin_client.get(f'/api/ads/stores/{a}/auth-url')
        await admin_client.post(f'/api/ads/stores/{a}/open-consent')

        again = await admin_client.post(f'/api/ads/stores/{a}/open-consent')

        assert again.json() == {'status': 'focused'}
        assert proxy.commands.count('Target.createTarget') == 1

    async def test_a_closed_tab_is_said(
        self, admin_client, service, stores, proxy, events
    ):
        (a, _), _ = stores
        await admin_client.get(f'/api/ads/stores/{a}/auth-url')
        await admin_client.post(f'/api/ads/stores/{a}/open-consent')
        proxy.closed = True

        await _next(events, 'ads_consent', store_id=a, status='closed')

    async def test_with_no_link_waiting_it_says_why(
        self, admin_client, service, stores
    ):
        (a, _), _ = stores
        response = await admin_client.post(f'/api/ads/stores/{a}/open-consent')

        assert response.status_code == 409
        assert response.json()['detail'] == {'code': 'no_link'}

    async def test_a_windowless_store_chrome_is_not_opened(
        self, admin_client, service, stores, override_async_session
    ):
        (a, _), _ = stores
        async with override_async_session() as db:
            (await db.get(Store, a)).browser_backend = 'chrome'
            db.add(AppSettings(key='browser_headless', value='true'))
            await db.commit()
        await admin_client.get(f'/api/ads/stores/{a}/auth-url')

        response = await admin_client.post(f'/api/ads/stores/{a}/open-consent')

        assert response.status_code == 409
        assert response.json()['detail'] == {'code': 'headless'}

    async def test_a_member_cannot_open_it(
        self, member_client, service, stores
    ):
        (a, _), _ = stores
        response = await member_client.post(f'/api/ads/stores/{a}/open-consent')
        assert response.status_code == 403


class TestTheTaskIsNoted:
    async def _task(self, maker, store_id: str) -> str:
        async with maker() as db:
            task = Task(
                id=str(uuid.uuid4()),
                title='weekly ads check',
                store_id=store_id,
                status='running',
                created_by='admin',
                created_at=_iso(),
                updated_at=_iso(),
            )
            db.add(task)
            await db.commit()
            return task.id

    async def _notes(self, maker, task_id: str) -> list[dict]:
        async with maker() as db:
            rows = (
                await db.scalars(
                    select(TaskMessage).where(
                        TaskMessage.task_id == task_id,
                        TaskMessage.role == 'notice',
                    )
                )
            ).all()
        return [json.loads(r.content) for r in rows]

    async def test_an_ad_task_on_an_ending_store_is_noted_once(
        self, admin_client, service, stores, override_async_session
    ):
        (a, name_a), _ = stores
        service.rows = [service.row(a, name_a, expires_at=_iso(20))]
        await admin_client.post('/api/ads/stores/sync', json={})
        task_id = await self._task(override_async_session, a)

        for _ in range(2):
            await admin_client.post(
                '/api/ads/call',
                json={'path': '/facts/rollup', 'task_id': task_id},
            )

        assert await self._notes(override_async_session, task_id) == [
            {'kind': 'ads_auth', 'store_id': a}
        ]

    async def test_a_store_with_time_left_is_not_noted(
        self, admin_client, service, stores, override_async_session
    ):
        (a, name_a), _ = stores
        service.rows = [service.row(a, name_a, expires_at=_iso(200))]
        await admin_client.post('/api/ads/stores/sync', json={})
        task_id = await self._task(override_async_session, a)

        await admin_client.post(
            '/api/ads/call', json={'path': '/facts/rollup', 'task_id': task_id}
        )

        assert await self._notes(override_async_session, task_id) == []


def test_the_state_is_read_again_every_day():
    job = next(
        j for j in sync_jobs.core_jobs() if j.name == sync_jobs.ADS_AUTH_JOB
    )
    assert job.cadence == sync_jobs.Cadence.DAILY
