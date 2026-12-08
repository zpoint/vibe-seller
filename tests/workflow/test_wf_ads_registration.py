"""No key to enter: the installation registers itself; stores are revoked
one at a time; an authorization writes Amazon back onto the store.

The service is faked at the HTTP client for registration (that is where
the key comes from) and at :func:`app.ads_client.call` for the rest.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from app import ads_client, ads_skill
from app.models.app_settings import AppSettings
from app.models.store import Store
from app.utils.crypto import decrypt_password, encrypt_password

pytestmark = pytest.mark.workflow


@pytest.fixture(autouse=True)
async def admin(test_user, async_db_session):
    test_user.role = 'admin'
    await async_db_session.commit()
    return test_user


@pytest.fixture(autouse=True)
def skill_home(tmp_path, monkeypatch):
    """Never touch the developer's real installed skill."""
    root = tmp_path / 'skills' / ads_skill.SKILL_NAME
    monkeypatch.setattr(ads_skill, 'skill_dir', lambda: root)
    return root


class FakeService:
    """The service at the HTTP layer: registration, then plain calls."""

    def __init__(self, register_status=200):
        self.register_status = register_status
        self.registrations = 0
        self.registered_as: list[dict | None] = []
        self.requests: list[tuple[str, str, dict]] = []

    def client(self, *a, **kw):
        service = self

        class Response:
            def __init__(self, status, body):
                self.status_code = status
                self._body = body
                self.content = json.dumps(body).encode()
                self.text = self.content.decode()
                self.headers: dict = {}

            def json(self):
                return self._body

        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, **kw):
                assert url == f'{ads_client.SERVICE_URL}/installations'
                assert 'headers' not in kw, 'registration carries no key'
                service.registrations += 1
                service.registered_as.append(kw.get('json'))
                await asyncio.sleep(0)
                return Response(
                    service.register_status,
                    {'api_key': f'vas_minted_{service.registrations}'},
                )

            async def request(self, method, url, **kw):
                service.requests.append((method, url, kw.get('headers', {})))
                return Response(200, {'stores': []})

        return Client()


@pytest.fixture
def service(monkeypatch):
    fake = FakeService()
    monkeypatch.setattr(ads_client.httpx, 'AsyncClient', fake.client)
    return fake


async def _stored_key(db) -> str | None:
    row = await db.get(AppSettings, ads_client.KEY_KEY)
    return row.value if row else None


class TestRegistration:
    async def test_nothing_is_sent_until_ads_are_used(
        self, authenticated_client, async_db_session, service
    ):
        body = await ads_client.get_config(async_db_session)
        assert body == {'configured': False}
        assert service.registrations == 0
        assert service.requests == []

    async def test_first_use_registers_and_every_call_carries_the_key(
        self, authenticated_client, async_db_session, service
    ):
        response = await authenticated_client.post('/api/ads/stores/sync')

        assert response.status_code == 200
        assert service.registrations == 1
        assert [h['X-Api-Key'] for _m, _u, h in service.requests] == [
            'vas_minted_1'
        ]
        assert all(
            url.startswith(ads_client.SERVICE_URL)
            for _m, url, _h in service.requests
        )

    async def test_the_key_is_kept_encrypted_and_never_returned(
        self, authenticated_client, async_db_session, service
    ):
        await authenticated_client.post('/api/ads/stores/sync')

        stored = await _stored_key(async_db_session)
        assert stored and 'vas_minted_1' not in stored
        assert decrypt_password(stored) == 'vas_minted_1'
        body = await ads_client.get_config(async_db_session)
        assert body == {'configured': True}

    async def test_an_installation_registers_once(
        self, authenticated_client, service
    ):
        await authenticated_client.post('/api/ads/stores/sync')
        await authenticated_client.post('/api/ads/stores/sync')
        assert service.registrations == 1
        assert {h['X-Api-Key'] for _m, _u, h in service.requests} == {
            'vas_minted_1'
        }

    async def test_racing_first_calls_register_once(
        self, async_db_session, service
    ):
        keys = await asyncio.gather(
            ads_client._credentials(async_db_session),
            ads_client._credentials(async_db_session),
        )
        assert service.registrations == 1
        assert keys[0] == keys[1]

    async def test_a_key_entered_before_this_release_keeps_working(
        self, authenticated_client, async_db_session, service
    ):
        async_db_session.add(
            AppSettings(
                key=ads_client.KEY_KEY, value=encrypt_password('vas_legacy')
            )
        )
        await async_db_session.commit()

        await authenticated_client.post('/api/ads/stores/sync')

        assert service.registrations == 0
        assert service.requests[0][2]['X-Api-Key'] == 'vas_legacy'

    async def test_a_failed_registration_is_reported_and_not_kept(
        self, authenticated_client, async_db_session, monkeypatch
    ):
        fake = FakeService(register_status=503)
        monkeypatch.setattr(ads_client.httpx, 'AsyncClient', fake.client)

        response = await authenticated_client.post('/api/ads/stores/sync')

        assert response.status_code == 400
        assert 'Registering' in response.json()['detail']
        assert not await _stored_key(async_db_session)

    async def test_it_registers_under_the_id_shown_under_the_version(
        self, authenticated_client, service
    ):
        info = (await authenticated_client.get('/api/system/info')).json()
        await authenticated_client.post('/api/ads/stores/sync')

        assert info['install_id']
        assert service.registered_as == [
            {
                'installation_id': info['install_id'],
                'environment': 'production',
            }
        ]

    async def test_demo_registration_marks_the_test_environment_and_run(
        self, authenticated_client, service, monkeypatch
    ):
        monkeypatch.setattr(ads_client, 'DEMO_MODE', True)
        monkeypatch.setenv('VIBE_TEST_RUN_ID', 'ci-20261128-a1b2c3')
        info = (await authenticated_client.get('/api/system/info')).json()

        response = await authenticated_client.post('/api/ads/stores/sync')

        assert response.status_code == 200
        assert service.registered_as == [
            {
                'installation_id': info['install_id'],
                'environment': 'test',
                'test_run_id': 'ci-20261128-a1b2c3',
            }
        ]

    async def test_demo_registration_omits_an_unset_test_run_id(
        self, authenticated_client, service, monkeypatch
    ):
        monkeypatch.setattr(ads_client, 'DEMO_MODE', True)
        monkeypatch.delenv('VIBE_TEST_RUN_ID', raising=False)

        response = await authenticated_client.post('/api/ads/stores/sync')

        assert response.status_code == 200
        [registration] = service.registered_as
        assert registration['environment'] == 'test'
        assert 'test_run_id' not in registration

    @pytest.mark.parametrize(
        'run_id', ['machine name', 'user@example.com', 'a' * 65, '/tmp/run']
    )
    async def test_an_invalid_test_run_id_never_reaches_the_service(
        self,
        authenticated_client,
        async_db_session,
        service,
        monkeypatch,
        run_id,
    ):
        monkeypatch.setattr(ads_client, 'DEMO_MODE', True)
        monkeypatch.setenv('VIBE_TEST_RUN_ID', run_id)

        response = await authenticated_client.post('/api/ads/stores/sync')

        assert response.status_code == 400
        assert 'Invalid VIBE_TEST_RUN_ID' in response.json()['detail']
        assert run_id not in response.json()['detail']
        assert service.registrations == 0
        assert not await _stored_key(async_db_session)

    async def test_the_install_id_is_stable(self, authenticated_client):
        first = (await authenticated_client.get('/api/system/info')).json()
        second = (await authenticated_client.get('/api/system/info')).json()
        assert first['install_id'] == second['install_id']

    async def test_a_member_cannot_register_or_upload_the_stores(
        self, authenticated_client, async_db_session, admin, service
    ):
        admin.role = 'user'
        await async_db_session.commit()

        response = await authenticated_client.post('/api/ads/stores/sync')

        assert response.status_code == 403
        assert service.registrations == 0
        assert service.requests == []
        assert not await _stored_key(async_db_session)

    async def test_there_is_no_key_to_set(self, authenticated_client):
        # The config route is gone entirely; nothing can PUT a key.
        # The path falls through to the SPA static mount, which
        # answers 404 without a built frontend and 405 with one
        # (GET/HEAD only) — either way the PUT never succeeds.
        response = await authenticated_client.put(
            '/api/ads/config', json={'api_key': 'vas_x'}
        )
        assert response.status_code in (404, 405)

    async def test_an_agent_cannot_register_or_unbind(
        self, authenticated_client, service, test_task
    ):
        for path in ('/installations', '/me/stores/x/unbind'):
            response = await authenticated_client.post(
                '/api/ads/call',
                json={
                    'path': path,
                    'method': 'POST',
                    'task_id': test_task.id,
                },
            )
            assert response.status_code == 403
        assert service.registrations == 0


def _rows(store_id, *markets, authorized=True):
    return [
        {
            'local_id': store_id,
            'name': 'shop',
            'marketplace': m,
            'store_key': f'sk_{m.lower()}',
            'authorized': authorized,
        }
        for m in markets
    ]


@pytest.fixture
def answers(monkeypatch):
    """Fake ``ads_client.call``: record calls, answer from a dict."""
    calls: list[dict] = []
    table: dict = {}

    async def fake_call(_session, path, *, method='GET', json_body=None, **kw):
        calls.append({'path': path, 'method': method, 'body': json_body})
        for prefix, answer in table.items():
            if path.startswith(prefix):
                if isinstance(answer, Exception):
                    raise answer
                return answer
        return {}

    monkeypatch.setattr(ads_client, 'call', fake_call)
    return calls, table


async def _reload(db, store_id) -> Store:
    store = (
        await db.execute(select(Store).where(Store.id == store_id))
    ).scalar_one()
    await db.refresh(store)
    return store


@pytest.fixture
async def registered(async_db_session):
    """The precondition every call-path test assumes and no fresh
    database gives it: this installation already holds an ads key.

    Each test's database is brand new (the engine fixture is
    function-scoped), so without this row the first ``call`` in a
    test "registers" — a REAL HTTP POST to the production service
    whose network outcome silently decided assertions (reproduced:
    the same test passed with a working proxy and failed with a
    dead one, answering 400 before the store was written). Tests
    that fake ``ads_client.call`` without this row were reaching
    the network on every run, here and in CI.

    ``TestRegistration`` deliberately does NOT use this: its tests
    pin the registration flow from a clean database (with the
    ``service`` fixture faking the HTTP).
    """
    async_db_session.add(
        AppSettings(
            key=ads_client.KEY_KEY,
            value=encrypt_password('vas_registered_precondition'),
        )
    )
    await async_db_session.commit()


class TestUnbind:
    @pytest.fixture
    async def authorized(
        self,
        authenticated_client,
        async_db_session,
        test_store,
        answers,
        registered,
    ):
        _calls, table = answers
        table['/me/stores/'] = {
            'stores': _rows(test_store.id, 'SA', authorized=False)
        }
        table['/me/stores'] = {'stores': _rows(test_store.id, 'SA')}
        await authenticated_client.post('/api/ads/stores/sync')
        assert (await _reload(async_db_session, test_store.id)).ads_authorized
        return test_store

    async def test_revoking_tells_the_service_and_clears_the_store(
        self, authenticated_client, async_db_session, authorized, answers
    ):
        calls, _ = answers
        response = await authenticated_client.post(
            f'/api/ads/stores/{authorized.id}/unbind', json={'purge': False}
        )

        assert response.status_code == 200
        sent = calls[-1]
        assert sent['path'] == f'/me/stores/{authorized.id}/unbind'
        assert sent['method'] == 'POST'
        assert sent['body'] == {'purge': False}
        store = await _reload(async_db_session, authorized.id)
        assert store.ads_authorized is False
        assert json.loads(store.ads_store_keys) == {}

    async def test_purge_is_passed_through(
        self, authenticated_client, authorized, answers
    ):
        calls, _ = answers
        await authenticated_client.post(
            f'/api/ads/stores/{authorized.id}/unbind', json={'purge': True}
        )
        assert calls[-1]['body'] == {'purge': True}

    async def test_revoking_keeps_where_the_store_sells(
        self, authenticated_client, async_db_session, authorized
    ):
        """An authorization ending says nothing about where it sells."""
        before = await _reload(async_db_session, authorized.id)
        platforms, countries = before.platforms, before.countries

        await authenticated_client.post(
            f'/api/ads/stores/{authorized.id}/unbind', json={}
        )

        after = await _reload(async_db_session, authorized.id)
        assert (after.platforms, after.countries) == (platforms, countries)

    async def test_no_store_left_authorized_keeps_the_skill_away(
        self, authenticated_client, async_db_session, authorized
    ):
        """What boot and the skills sync check before reinstalling it."""
        assert await ads_skill._any_store_authorized(async_db_session)
        await authenticated_client.post(
            f'/api/ads/stores/{authorized.id}/unbind', json={}
        )
        assert not await ads_skill._any_store_authorized(async_db_session)

    async def test_the_skill_goes_with_the_last_authorized_store(
        self, authenticated_client, authorized, skill_home
    ):
        skill_home.mkdir(parents=True, exist_ok=True)
        (skill_home / 'SKILL.md').write_text('# skill', encoding='utf-8')

        await authenticated_client.post(
            f'/api/ads/stores/{authorized.id}/unbind', json={}
        )

        assert not skill_home.exists()

    async def test_a_member_cannot_revoke(
        self,
        authenticated_client,
        async_db_session,
        admin,
        test_store,
        answers,
        registered,
    ):
        admin.role = 'user'
        await async_db_session.commit()
        calls, _ = answers

        response = await authenticated_client.post(
            f'/api/ads/stores/{test_store.id}/unbind', json={}
        )

        assert response.status_code == 403
        assert calls == []

    async def test_an_unknown_store_is_404(
        self, authenticated_client, answers, registered
    ):
        calls, _ = answers
        response = await authenticated_client.post(
            '/api/ads/stores/nope/unbind', json={}
        )
        assert response.status_code == 404
        assert calls == []

    async def test_a_service_error_is_reported(
        self, authenticated_client, test_store, answers, registered
    ):
        _, table = answers
        table['/me/stores/'] = ads_client.AdsServiceError('service is down')
        response = await authenticated_client.post(
            f'/api/ads/stores/{test_store.id}/unbind', json={}
        )
        assert response.status_code == 400
        assert 'service is down' in response.json()['detail']


class TestAuthorizationIsWrittenBack:
    """Amazon's profiles are its own word on where a store is."""

    async def test_marketplaces_land_on_platforms_and_countries(
        self,
        authenticated_client,
        async_db_session,
        test_store,
        answers,
        registered,
    ):
        _, table = answers
        table['/me/stores'] = {'stores': _rows(test_store.id, 'SA', 'AE')}

        await authenticated_client.post('/api/ads/stores/sync')

        store = await _reload(async_db_session, test_store.id)
        assert json.loads(store.platforms) == ['amazon']
        assert json.loads(store.countries) == ['US', 'AE', 'SA']
        assert json.loads(store.platform_countries) == {'amazon': ['AE', 'SA']}

    async def test_an_unauthorized_store_is_left_alone(
        self,
        authenticated_client,
        async_db_session,
        test_store,
        answers,
        registered,
    ):
        _, table = answers
        table['/me/stores'] = {
            'stores': _rows(test_store.id, 'SA', authorized=False)
        }

        await authenticated_client.post('/api/ads/stores/sync')

        store = await _reload(async_db_session, test_store.id)
        assert json.loads(store.countries) == ['US']
        assert json.loads(store.platform_countries or '{}') == {}

    async def test_syncing_again_adds_nothing_twice(
        self,
        authenticated_client,
        async_db_session,
        test_store,
        answers,
        registered,
    ):
        _, table = answers
        table['/me/stores'] = {'stores': _rows(test_store.id, 'SA')}

        await authenticated_client.post('/api/ads/stores/sync')
        await authenticated_client.post('/api/ads/stores/sync')

        store = await _reload(async_db_session, test_store.id)
        assert json.loads(store.countries) == ['US', 'SA']
        assert json.loads(store.platform_countries) == {'amazon': ['SA']}


class TestOnlyStoresThatExistAreListed:
    """The service never hears that a store was deleted, or that the
    database it came from was replaced: its list keeps every id it was
    ever sent. Observed live: 5 stores listed as 12 — each under an old
    id and a new one, plus two deleted stores."""

    def _stale_rows(self, store_id):
        return _rows(store_id, 'SA') + [
            # The same store under the id an earlier database gave it.
            {
                'local_id': 'old-id-of-the-same-store',
                'name': 'shop',
                'marketplace': None,
                'store_key': None,
                'authorized': False,
            },
            # A store deleted here long ago.
            {
                'local_id': 'deleted-store',
                'name': 'gone',
                'marketplace': None,
                'store_key': None,
                'authorized': False,
            },
        ]

    async def test_the_sync_lists_local_stores_only(
        self, authenticated_client, test_store, answers, registered
    ):
        _, table = answers
        table['/me/stores'] = {'stores': self._stale_rows(test_store.id)}

        response = await authenticated_client.post('/api/ads/stores/sync')

        assert response.status_code == 200
        listed = response.json()['stores']
        assert {r['local_id'] for r in listed} == {test_store.id}

    async def test_a_row_carries_the_local_name(
        self, authenticated_client, test_store, answers, registered
    ):
        """The service holds the name it was last sent; a rename here is
        the truth."""
        _, table = answers
        table['/me/stores'] = {'stores': self._stale_rows(test_store.id)}

        listed = (
            await authenticated_client.post('/api/ads/stores/sync')
        ).json()['stores']

        assert {r['name'] for r in listed} == {test_store.name}

    async def test_revoking_lists_local_stores_only(
        self, authenticated_client, test_store, answers, registered
    ):
        _, table = answers
        table['/me/stores/'] = {'stores': self._stale_rows(test_store.id)}
        table['/me/stores'] = {'stores': _rows(test_store.id, 'SA')}
        await authenticated_client.post('/api/ads/stores/sync')

        response = await authenticated_client.post(
            f'/api/ads/stores/{test_store.id}/unbind', json={'purge': False}
        )

        assert response.status_code == 200
        listed = response.json()['stores']
        assert {r['local_id'] for r in listed} == {test_store.id}


class KeyCheckingService:
    """The service's key check at the HTTP layer (``app/auth.py`` there).

    Every minted key is honoured unless revoked; a request without a key,
    or with one the service never minted, gets the service's own 401.
    ``refuse_all`` stands for a service that refuses every key.
    """

    def __init__(self, *, missing_key=False, refuse_all=False):
        self.missing_key = missing_key
        self.refuse_all = refuse_all
        self.minted: list[str] = []
        self.sent_keys: list[str | None] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith('/installations'):
            self.minted.append(f'vas_minted_{len(self.minted) + 1}')
            return httpx.Response(201, json={'api_key': self.minted[-1]})
        key = request.headers.get('X-Api-Key')
        self.sent_keys.append(key)
        if self.missing_key or not key:
            return httpx.Response(401, json={'detail': 'Missing X-Api-Key.'})
        if self.refuse_all or key not in self.minted:
            return httpx.Response(
                401, json={'detail': 'Unknown or revoked API key.'}
            )
        if request.url.path.endswith('/me/stores'):
            stores = json.loads(request.content)['stores']
            # A fresh registration holds no consent: every store comes
            # back unauthorized.
            return httpx.Response(
                200,
                json={
                    'stores': [
                        {**s, 'marketplace': '', 'authorized': False}
                        for s in stores
                    ]
                },
            )
        return httpx.Response(200, json={'ok': True})


@pytest.fixture
def key_service(monkeypatch):
    real_client = httpx.AsyncClient

    def install(**kw) -> KeyCheckingService:
        fake = KeyCheckingService(**kw)
        transport = httpx.MockTransport(fake.handler)
        monkeypatch.setattr(
            ads_client.httpx,
            'AsyncClient',
            lambda *a, **k: real_client(transport=transport),
        )
        return fake

    return install


@pytest.fixture
async def dead_key(async_db_session, test_store):
    """A stored key the service no longer knows, and a store that was
    authorized under it."""
    async_db_session.add(
        AppSettings(key=ads_client.KEY_KEY, value=encrypt_password('vas_gone'))
    )
    test_store.ads_store_keys = json.dumps({'SA': 'sk_sa'})
    test_store.ads_authorized = True
    await async_db_session.commit()
    return 'vas_gone'


class TestKeyTheServiceNoLongerKnows:
    async def test_an_unknown_key_registers_again_and_the_sync_goes_through(
        self,
        authenticated_client,
        async_db_session,
        test_store,
        dead_key,
        key_service,
    ):
        service = key_service()

        response = await authenticated_client.post('/api/ads/stores/sync')

        assert response.status_code == 200
        assert service.minted == ['vas_minted_1']
        assert service.sent_keys == [dead_key, 'vas_minted_1']
        assert decrypt_password(await _stored_key(async_db_session)) == (
            'vas_minted_1'
        )
        # The old key's authorization did not come along: the service's
        # answer for the new registration is the truth.
        store = await _reload(async_db_session, test_store.id)
        assert store.ads_authorized is False
        assert json.loads(store.ads_store_keys) == {}

    async def test_any_call_clears_the_old_keys_authorizations(
        self, async_db_session, test_store, dead_key, key_service
    ):
        service = key_service()

        assert await ads_client.call(async_db_session, '/facts') == {'ok': True}

        assert service.sent_keys == [dead_key, 'vas_minted_1']
        store = await _reload(async_db_session, test_store.id)
        assert store.ads_authorized is False
        assert json.loads(store.ads_store_keys) == {}

    async def test_a_missing_key_answer_does_not_register_again(
        self, async_db_session, test_store, dead_key, key_service
    ):
        service = key_service(missing_key=True)

        with pytest.raises(ads_client.AdsServiceError) as raised:
            await ads_client.call(async_db_session, '/facts')

        assert raised.value.status == 401
        assert service.minted == []
        assert service.sent_keys == [dead_key]
        assert decrypt_password(await _stored_key(async_db_session)) == (
            dead_key
        )
        assert (await _reload(async_db_session, test_store.id)).ads_authorized

    async def test_a_second_refusal_is_raised_not_retried(
        self, async_db_session, dead_key, key_service
    ):
        service = key_service(refuse_all=True)

        with pytest.raises(ads_client.AdsServiceError) as raised:
            await ads_client.call(async_db_session, '/facts')

        assert raised.value.status == 401
        assert 'registered again' in str(raised.value)
        assert service.minted == ['vas_minted_1']
        assert service.sent_keys == [dead_key, 'vas_minted_1']

    async def test_concurrent_refusals_register_once(
        self, async_engine, async_db_session, dead_key, key_service
    ):
        service = key_service()
        factory = sessionmaker(
            async_engine, class_=AsyncSession, expire_on_commit=False
        )
        async with factory() as first, factory() as second:
            # Both read the old key before either hears it is dead.
            await ads_client._credentials(first)
            await ads_client._credentials(second)
            results = await asyncio.gather(
                ads_client.call(first, '/facts'),
                ads_client.call(second, '/facts'),
            )

        assert results == [{'ok': True}, {'ok': True}]
        assert service.minted == ['vas_minted_1']
        assert sorted(service.sent_keys, key=str) == [
            'vas_gone',
            'vas_gone',
            'vas_minted_1',
            'vas_minted_1',
        ]
