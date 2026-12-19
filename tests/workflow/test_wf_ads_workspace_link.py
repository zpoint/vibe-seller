"""Opening the hosted ads workspace from vibe-seller.

``POST /api/ads/workspace-link`` mints a one-time console link with the
installation's key, which never leaves the server. The ads service here
is the e2e stand-in served over real HTTP, so the whole client path
runs: the request body, the error envelope and the network path.
"""

from __future__ import annotations

import socket

import pytest

from app import ads_client, ads_skill, ads_workspace_state
from app.models.app_settings import AppSettings
from app.utils.crypto import encrypt_password
from tests.e2e import fake_ads_service

pytestmark = pytest.mark.workflow


@pytest.fixture(autouse=True)
def skill_home(tmp_path, monkeypatch):
    """Never touch the developer's real installed skill."""
    root = tmp_path / 'skills' / ads_skill.SKILL_NAME
    monkeypatch.setattr(ads_skill, 'skill_dir', lambda: root)
    return root


@pytest.fixture
async def service(monkeypatch, async_db_session):
    """The fake ads service over HTTP, with this install's key stored."""
    server = fake_ads_service.serve(port=0)
    monkeypatch.setattr(
        ads_client, 'SERVICE_URL', fake_ads_service.url_of(server)
    )
    async_db_session.add(
        AppSettings(
            key=ads_client.KEY_KEY,
            value=encrypt_password(fake_ads_service.INSTALLATION_KEY),
        )
    )
    await async_db_session.commit()
    yield server
    server.shutdown()
    server.server_close()


def _upload(service, name: str, local_id: str = 'store-1') -> None:
    service.uploaded = [{'local_id': local_id, 'name': name}]


class TestWorkspaceLink:
    async def test_any_signed_in_user_gets_a_one_time_link(
        self, authenticated_client, test_user, service
    ):
        """Not an admin-only door: the route acts as whoever is signed in."""
        assert test_user.role != 'admin'
        _upload(service, 'acme-api-store')

        response = await authenticated_client.post('/api/ads/workspace-link')

        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {'url'}
        assert body['url'].startswith(fake_ads_service.url_of(service))
        assert '/console/#t=' in body['url']
        assert body['url'].endswith('&chrome=none')
        # The store id is null (every authorized store is in scope) and
        # chrome none: the core pages without the product sidebar.
        assert service.console_sessions == [
            {'store_id': None, 'chrome': 'none'}
        ]
        # The installation key never reaches the browser.
        assert fake_ads_service.INSTALLATION_KEY not in response.text

    async def test_no_authorized_store_is_409_ads_workspace_unavailable(
        self, authenticated_client, service
    ):
        _upload(service, 'acme-plain')

        response = await authenticated_client.post('/api/ads/workspace-link')

        assert response.status_code == 409, response.text
        detail = response.json()['detail']
        assert detail['code'] == 'ads_workspace_unavailable'
        assert detail['message']

    async def test_a_failing_service_is_503_ads_service_unavailable(
        self, authenticated_client, service
    ):
        _upload(service, 'acme-api-store')
        service.failing = True

        response = await authenticated_client.post('/api/ads/workspace-link')

        assert response.status_code == 503, response.text
        detail = response.json()['detail']
        assert detail['code'] == 'ads_service_unavailable'

    async def test_an_unreachable_service_is_503_ads_service_unavailable(
        self, authenticated_client, service, monkeypatch
    ):
        _upload(service, 'acme-api-store')
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        dead_port = sock.getsockname()[1]
        sock.close()
        monkeypatch.setattr(
            ads_client, 'SERVICE_URL', f'http://127.0.0.1:{dead_port}'
        )

        response = await authenticated_client.post('/api/ads/workspace-link')

        assert response.status_code == 503, response.text
        detail = response.json()['detail']
        assert detail['code'] == 'ads_service_unavailable'
        assert detail['message']


class TestAgentCannotMintTheLink:
    async def test_console_session_is_not_for_the_agent_pass_through(
        self, authenticated_client, test_task, service
    ):
        response = await authenticated_client.post(
            '/api/ads/call',
            json={
                'path': '/console/session',
                'method': 'POST',
                'task_id': test_task.id,
            },
        )
        assert response.status_code == 403
        assert service.console_sessions == []


class TestWorkspaceAvailability:
    """The persisted `workspace.available` the UI reads (GET /api/ads/workspace).

    The value is the ads service's own answer (its `workspace.available`,
    sticky once unlocked), recorded on the store sync and kept locally —
    never derived from which stores are authorized on this side.
    """

    async def test_any_signed_in_user_can_read_availability(
        self, authenticated_client
    ):
        """Not an admin-only door: the sidebar entry is read by everyone."""
        response = await authenticated_client.get('/api/ads/workspace')
        assert response.status_code == 200, response.text
        assert response.json() == {'available': False}

    async def test_sync_records_the_services_workspace_available(
        self,
        authenticated_client,
        async_db_session,
        test_user,
        test_store,
        service,
    ):
        test_user.role = 'admin'
        async_db_session.add(test_user)
        await async_db_session.commit()

        async def available() -> bool:
            response = await authenticated_client.get('/api/ads/workspace')
            assert response.status_code == 200, response.text
            return response.json()['available']

        # Never authorized: the service says not available.
        _upload(service, 'acme-plain', test_store.id)
        await authenticated_client.post('/api/ads/stores/sync')
        assert await available() is False

        # Authorized: the service unlocks the workspace; the flag records it.
        _upload(service, 'acme-api-store', test_store.id)
        await authenticated_client.post('/api/ads/stores/sync')
        assert await available() is True
        assert service.workspace_unlocked is True

        # Revoked: the service's answer stays true (once visible, forever)
        # and the persisted flag stays true with it.
        _upload(service, 'acme-plain', test_store.id)
        await authenticated_client.post('/api/ads/stores/sync')
        assert service.workspace_unlocked is True
        assert await available() is True

    async def test_availability_survives_an_unreachable_service(
        self,
        authenticated_client,
        async_db_session,
        test_user,
        test_store,
        service,
        monkeypatch,
    ):
        test_user.role = 'admin'
        async_db_session.add(test_user)
        await async_db_session.commit()
        _upload(service, 'acme-plain', test_store.id)
        await authenticated_client.post('/api/ads/stores/sync')
        _upload(service, 'acme-api-store', test_store.id)
        await authenticated_client.post('/api/ads/stores/sync')
        first = await authenticated_client.get('/api/ads/workspace')
        assert first.json()['available'] is True

        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        dead_port = sock.getsockname()[1]
        sock.close()
        monkeypatch.setattr(
            ads_client, 'SERVICE_URL', f'http://127.0.0.1:{dead_port}'
        )

        await authenticated_client.post('/api/ads/stores/sync')
        still = await authenticated_client.get('/api/ads/workspace')
        assert still.status_code == 200
        assert still.json()['available'] is True
        # And the entry's click fails as a 503, not a crash.
        link = await authenticated_client.post('/api/ads/workspace-link')
        assert link.status_code == 503

    async def test_never_authorized_stays_false_after_a_refused_link(
        self, authenticated_client, service, test_store
    ):
        _upload(service, 'acme-plain', test_store.id)
        response = await authenticated_client.post('/api/ads/workspace-link')
        assert response.status_code == 409, response.text
        state = await authenticated_client.get('/api/ads/workspace')
        assert state.json()['available'] is False

    async def test_a_409_from_the_service_records_unavailable(
        self, authenticated_client, async_db_session, service, test_store
    ):
        async_db_session.add(
            AppSettings(key=ads_workspace_state.WORKSPACE_KEY, value='true')
        )
        await async_db_session.commit()
        _upload(service, 'acme-plain', test_store.id)

        response = await authenticated_client.post('/api/ads/workspace-link')

        assert response.status_code == 409, response.text
        state = await authenticated_client.get('/api/ads/workspace')
        assert state.json()['available'] is False
