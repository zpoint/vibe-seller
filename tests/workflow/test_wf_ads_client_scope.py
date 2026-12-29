"""The client names the store a task acts for; the service does the rest.

The ads service is the e2e stand-in served over real HTTP
(``tests/e2e/fake_ads_service.py``), so the whole client path runs.

- A call from a store's task carries ``X-Acting-Store`` and no
  ``store_key``; ``marketplace`` / ``platform`` go as query parameters.
  Which data, and whether another store's plan or workspace may be
  touched, is the service's answer, relayed as it came.
- Only a service that says ``acting_store: true`` is called.
- ``vibe_seller_ads_upload`` is a courier: allowlisted local files,
  their size and sha256, sent to the service's grants; every rule and
  refusal is the service's.
- The words a task hears about ads (a store's note and label, the note
  for every store) and the skills it loads are served.
"""

from __future__ import annotations

import hashlib
import uuid

import pytest

from app import (
    ads_client,
    ads_routing,
    ads_skill,
    ads_stores,
    ads_workspace_state,
    task_runner_context,
)
from app.config import DEFAULT_USER_ID
import app.database as _db
from app.models.app_settings import AppSettings
from app.models.store import Store
from app.models.task import Task
from app.models.user import User
from app.task_states import TaskStatus
from app.utils.crypto import encrypt_password
from tests.e2e import fake_ads_service

pytestmark = pytest.mark.workflow

#: The route behind the workspace tool.
WS = 'workspace-call'


@pytest.fixture(autouse=True)
def skill_home(tmp_path, monkeypatch):
    """Never touch the developer's real installed skill."""
    root = tmp_path / 'skills' / ads_skill.SKILL_NAME
    monkeypatch.setattr(ads_skill, 'skill_dir', lambda: root)
    return root


@pytest.fixture
async def service(monkeypatch, override_async_session):
    server = fake_ads_service.serve(port=0)
    monkeypatch.setattr(
        ads_client, 'SERVICE_URL', fake_ads_service.url_of(server)
    )
    async with override_async_session() as db:
        db.add(
            AppSettings(
                key=ads_client.KEY_KEY,
                value=encrypt_password(fake_ads_service.INSTALLATION_KEY),
            )
        )
        await ads_workspace_state.set_enabled(db, True)
        await db.commit()
    yield server
    server.shutdown()
    server.server_close()


async def _store(name: str) -> Store:
    async with _db.async_session() as db:
        row = Store(
            id=str(uuid.uuid4()),
            name=name,
            slug=name,
            browser_backend='chrome',
            browser_config='{}',
            platforms='["amazon"]',
            countries='["SA"]',
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return row


async def _synced(row: Store) -> Store:
    async with _db.async_session() as db:
        await ads_stores.refresh(db)
        return await db.get(Store, row.id)


@pytest.fixture
async def store(override_async_session, service) -> Store:
    """Authorized on the stand-in (its name carries the mark), synced."""
    row = await _store(f'acme{fake_ads_service.AUTHORIZED_MARK}sa')
    return await _synced(row)


@pytest.fixture
async def other(override_async_session, store) -> Store:
    """Not authorized: the service works it in its own agent's mode."""
    return await _synced(await _store('other'))


async def _task(admin_user, store: Store | None) -> str:
    task_id = str(uuid.uuid4())
    async with _db.async_session() as db:
        db.add(
            Task(
                id=task_id,
                store_id=store.id if store else None,
                created_by=admin_user.id,
                title='ads',
                status=TaskStatus.RUNNING,
            )
        )
        await db.commit()
    return task_id


async def _call(
    client,
    task_id,
    path,
    method='GET',
    body=None,
    tool='call',
    **extra,
):
    return await client.post(
        f'/api/ads/{tool}',
        json={
            'path': path,
            'method': method,
            'body': body,
            'task_id': task_id,
            **extra,
        },
    )


async def _sync(client) -> None:
    r = await client.post('/api/ads/stores/sync')
    assert r.status_code == 200, r.text


class TestActingStore:
    async def test_a_store_task_names_its_store_and_never_a_key(
        self, admin_client, admin_user, store, other, service
    ):
        task_id = await _task(admin_user, store)

        r = await _call(admin_client, task_id, '/facts/rollup')

        assert r.status_code == 200, r.text
        # The client sent the store's local id and no store_key; the
        # service chose the store's data itself.
        assert service.runs.acting[-1] == ('/facts/rollup', store.id, None)
        rollup = r.json()['result']
        assert rollup['store_key'] == fake_ads_service.store_key(store.id)

    async def test_marketplace_and_platform_are_the_services_to_read(
        self, admin_client, admin_user, other, service
    ):
        """A store holding data for two marketplaces: the service asks
        which one, and takes the answer as a query parameter."""
        for market in ('SA', 'AE'):
            service.runs.scope_for(other.id, 'noon', market)
        task_id = await _task(admin_user, other)

        unnamed = await _call(admin_client, task_id, '/facts/rollup', tool=WS)
        named = await _call(
            admin_client,
            task_id,
            '/facts/rollup',
            tool=WS,
            marketplace='AE',
            platform='noon',
        )

        assert unnamed.status_code == 400
        assert 'name_marketplace' in unnamed.json()['detail']
        assert named.status_code == 200, named.text
        assert named.json()['result']['store_key'] == 'up_2'

    async def test_a_task_for_every_store_acts_for_the_store_it_names(
        self, admin_client, admin_user, store, service
    ):
        task_id = await _task(admin_user, None)

        r = await _call(
            admin_client, task_id, '/facts/rollup', store=store.name
        )

        assert r.status_code == 200, r.text
        assert service.runs.acting[-1][:2] == ('/facts/rollup', store.id)

    async def test_an_older_service_gets_the_stores_key_as_before(
        self, admin_client, admin_user, store, service
    ):
        service.runs.serve_new_fields = False
        await _sync(admin_client)
        task_id = await _task(admin_user, store)

        r = await _call(admin_client, task_id, '/facts/rollup')

        assert r.status_code == 200, r.text
        assert r.json()['result']['store_key']

    @pytest.mark.parametrize('on', [False, True])
    async def test_the_workspace_is_its_own_module(
        self, admin_client, admin_user, other, service, on
    ):
        """No grant: the Ads API is refused either way; the workspace is
        relayed only while it is on."""
        async with _db.async_session() as db:
            await ads_workspace_state.set_enabled(db, on)
            await db.commit()
        task_id = await _task(admin_user, other)

        workspace = await admin_client.post(
            '/api/ads/workspace-call',
            json={
                'path': '/stand-in/reviews',
                'method': 'POST',
                'body': {'title': 'x'},
                'task_id': task_id,
            },
        )
        live = await _call(admin_client, task_id, '/live/campaigns')

        assert workspace.status_code == (200 if on else 409)
        assert live.status_code == 409
        assert live.json()['detail']['code'] == 'ads_api_unavailable'


class TestStoreScoped:
    """Another store's plan or workspace is the service's refusal."""

    async def test_opening_a_workspace_sends_the_agents_body_as_is(
        self, admin_client, admin_user, store, service
    ):
        task_id = await _task(admin_user, store)
        body = {'platform': 'amazon', 'marketplaces': ['SA'], 'title': 'x'}

        r = await _call(
            admin_client, task_id, '/stand-in/reviews', 'POST', body, WS
        )

        assert r.status_code == 200, r.text
        ws = r.json()['result']['workspace']
        # The service filled the store from the header.
        assert ws['store_id'] == store.id

    async def test_another_stores_workspace_is_refused_by_the_service(
        self, admin_client, admin_user, store, other, service
    ):
        theirs = await _task(admin_user, other)
        opened = await _call(
            admin_client,
            theirs,
            '/stand-in/reviews',
            'POST',
            {'title': 'x'},
            WS,
        )
        ws_id = opened.json()['result']['workspace']['id']
        mine = await _task(admin_user, store)
        index = service.log_index()

        r = await _call(
            admin_client, mine, f'/stand-in/reviews/{ws_id}', tool=WS
        )

        assert r.status_code == 400
        assert 'other_store' in r.json()['detail']
        # One request: the client read no owner of its own first.
        assert [p for _m, p, _q in service.calls_since(index)] == [
            f'/stand-in/reviews/{ws_id}'
        ]


class TestUpload:
    """``vibe_seller_ads_upload`` carries files; the service decides."""

    REPORT = b'date\tclicks\n2026-12-01\t3\n'

    def _report(self, store_folder, name='TARGETS.tsv') -> str:
        store_folder.mkdir(parents=True, exist_ok=True)
        path = store_folder / name
        path.write_bytes(self.REPORT)
        return str(path)

    async def test_files_go_by_grant_and_no_url_reaches_the_agent(
        self, admin_client, admin_user, other, service, tmp_path, monkeypatch
    ):
        monkeypatch.setattr('app.ads_uploads.DOWNLOADS_DIR', tmp_path)
        report = self._report(tmp_path / other.slug)
        task_id = await _task(admin_user, other)
        fields = {'platform': 'noon', 'marketplace': 'SA', 'dry_run': True}

        r = await admin_client.post(
            '/api/ads/upload',
            json={'files': [report], 'fields': fields, 'task_id': task_id},
        )

        assert r.status_code == 200, r.text
        [grant] = service.runs.grants.values()
        data = self.REPORT
        assert (grant['size'], grant['sha256']) == (
            len(data),
            hashlib.sha256(data).hexdigest(),
        )
        assert grant['scope']['store'] == other.id  # from the header
        assert service.runs.blobs['fr_1'] == data
        [sent] = service.runs.uploads
        assert sent['file_refs'] == 'fr_1'
        assert (sent['platform'], sent['dry_run']) == ('noon', 'true')
        # The answer names the file, never a grant's URL.
        assert r.json()['result']['files'][0]['filename'] == 'TARGETS.tsv'
        assert '/stand-in/reports/blob/' not in r.text

    async def test_a_file_outside_the_stores_folders_is_not_sent(
        self, admin_client, admin_user, other, service, tmp_path
    ):
        stray = tmp_path / 'elsewhere.tsv'
        stray.write_text('x\n', encoding='utf-8')
        task_id = await _task(admin_user, other)

        r = await admin_client.post(
            '/api/ads/upload',
            json={
                'files': [str(stray)],
                'fields': {'platform': 'noon', 'marketplace': 'SA'},
                'task_id': task_id,
            },
        )

        assert r.status_code == 400
        assert 'outside' in r.json()['detail']
        assert service.runs.grants == {}

    async def test_the_rules_are_the_services(
        self, admin_client, admin_user, other, service
    ):
        """No files: the service's own refusal, not a client rule."""
        task_id = await _task(admin_user, other)

        r = await admin_client.post(
            '/api/ads/upload',
            json={'files': [], 'fields': {}, 'task_id': task_id},
        )

        assert r.status_code == 400
        assert r.json()['detail']['error']['code'] == 'no_files'

    async def test_the_pass_through_does_not_carry_uploads(
        self, admin_client, admin_user, other, service
    ):
        task_id = await _task(admin_user, other)
        for path in ('/stand-in/reports/url', '/stand-in/reports'):
            r = await _call(admin_client, task_id, path, 'POST', {}, WS)
            assert r.status_code == 400
            assert 'vibe_seller_ads_upload' in r.json()['detail']
        assert service.runs.grants == {}


class TestServedTexts:
    @pytest.fixture(autouse=True)
    async def _workspace_off(self, service):
        async with _db.async_session() as db:
            await ads_workspace_state.set_enabled(db, False)
            await db.commit()

    async def test_the_store_note_is_the_services_in_the_admins_language(
        self, admin_client, store, service
    ):
        async with _db.async_session() as db:
            admin = await db.get(User, DEFAULT_USER_ID)
            if admin is None:
                admin = User(
                    id=DEFAULT_USER_ID,
                    username='install-admin',
                    password_hash='x',
                    role='admin',
                )
                db.add(admin)
            admin.ui_language = 'zh'
            await db.commit()
        await _sync(admin_client)

        async with _db.async_session() as db:
            own = await db.get(Store, store.id)
        served = fake_ads_service.SERVED['hosted']['note']['zh']
        assert await task_runner_context.ads_store_note(own) == served

    async def test_every_store_task_hears_the_label_and_the_overview(
        self, admin_client, store, other, service
    ):
        await _sync(admin_client)

        async with _db.async_session() as db:
            body = await task_runner_context.build_all_stores_context(db)
        hosted = fake_ads_service.SERVED['hosted']['label']['en']
        own = fake_ads_service.SERVED['own_agent']['label']['en']
        [line] = [ln for ln in body.splitlines() if f'"{store.name}"' in ln]
        assert line.endswith(f'— {hosted}')
        [line] = [ln for ln in body.splitlines() if '"other"' in ln]
        assert line.endswith(f'— {own}')
        assert fake_ads_service.OVERVIEW_NOTE['en'] in body

    async def test_an_older_service_leaves_the_clients_note(
        self, admin_client, store, service
    ):
        service.runs.serve_new_fields = False
        await _sync(admin_client)

        async with _db.async_session() as db:
            own = await db.get(Store, store.id)
            body = await task_runner_context.build_all_stores_context(db)
        note = await task_runner_context.ads_store_note(own)
        assert note == ads_routing.store_note(True)
        assert ads_routing.label(True) in body

    async def test_the_served_skills_route_the_store(
        self, admin_client, admin_user, store, other, service, monkeypatch
    ):
        monkeypatch.setattr(ads_routing, 'async_session', _db.async_session)
        await _sync(admin_client)
        mine = await _task(admin_user, store)
        theirs = await _task(admin_user, other)

        assert ads_routing.API_SKILL not in await ads_routing.task_exclusions(
            mine, no_store=False
        )
        assert ads_routing.API_SKILL in await ads_routing.task_exclusions(
            theirs, no_store=False
        )


async def test_the_page_reports_its_language_as_it_is(admin_client):
    """The tag is kept as sent; the service reads it."""
    for tag in ('zh-CN', 'pt-BR'):
        r = await admin_client.patch(
            '/api/auth/me/language', json={'language': tag}
        )
        assert r.json() == {'ok': True, 'language': tag}
    empty = await admin_client.patch(
        '/api/auth/me/language', json={'language': ' '}
    )
    assert empty.status_code == 400
