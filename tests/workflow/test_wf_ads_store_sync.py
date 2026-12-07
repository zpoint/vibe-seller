"""The store list is uploaded when it changed, and otherwise read.

Opening the ads settings uploaded every store, every time — it was the
only way the panel had to ask which stores are authorized — so looking
at a status wrote to the ads service on every visit and every "I've
authorized it" click. The panel's check now reads (GET /me/stores) and
uploads (POST) only when the list differs from the last one uploaded
under the current key.
"""

from __future__ import annotations

import json

import httpx
import pytest

from app import ads_client, ads_skill
from app.models.app_settings import AppSettings
from app.utils.crypto import encrypt_password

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


class StoreService:
    """The service's store routes: POST records, GET reads.

    ``reads`` False stands for a service from before GET /me/stores:
    FastAPI answers 405 for the path it only serves as POST.
    """

    def __init__(self, *, reads: bool | str = True):
        self.reads = reads
        self.minted: list[str] = []
        self.revoked: set[str] = set()
        self.held: dict[str, list[dict]] = {}
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith('/installations'):
            self.minted.append(f'vas_minted_{len(self.minted) + 1}')
            return httpx.Response(201, json={'api_key': self.minted[-1]})
        key = request.headers.get('X-Api-Key')
        if key not in self.minted or key in self.revoked:
            return httpx.Response(
                401, json={'detail': 'Unknown or revoked API key.'}
            )
        if not request.url.path.endswith('/me/stores'):
            return httpx.Response(200, json={'ok': True})
        self.calls.append(request.method)
        if request.method == 'POST':
            self.held[key] = [
                {**s, 'marketplace': 'SA', 'authorized': True}
                for s in json.loads(request.content)['stores']
            ]
        elif self.reads == 'other404':
            return httpx.Response(404, json={'detail': 'no such path'})
        elif self.reads == 'down':
            return httpx.Response(503, json={'detail': 'busy'})
        elif not self.reads:
            return httpx.Response(405, json={'detail': 'Method Not Allowed'})
        return httpx.Response(200, json={'stores': self.held.get(key, [])})


@pytest.fixture
def stores_service(monkeypatch):
    real_client = httpx.AsyncClient

    def install(**kw) -> StoreService:
        fake = StoreService(**kw)
        transport = httpx.MockTransport(fake.handler)
        monkeypatch.setattr(
            ads_client.httpx,
            'AsyncClient',
            lambda *a, **k: real_client(transport=transport),
        )
        return fake

    return install


async def _check(client):
    response = await client.post('/api/ads/stores/sync')
    assert response.status_code == 200, response.text
    return response.json()['stores']


async def test_an_unchanged_list_is_read_not_uploaded(
    authenticated_client, test_store, stores_service
):
    service = stores_service()
    first = await _check(authenticated_client)
    second = await _check(authenticated_client)
    third = await _check(authenticated_client)
    assert service.calls == ['POST', 'GET', 'GET']
    assert first == second == third
    assert [r['local_id'] for r in third] == [test_store.id]


async def test_a_renamed_store_is_uploaded_again(
    authenticated_client, async_db_session, test_store, stores_service
):
    service = stores_service()
    await _check(authenticated_client)
    test_store.name = 'acme-renamed'
    await async_db_session.commit()
    rows = await _check(authenticated_client)
    assert service.calls == ['POST', 'POST']
    assert rows[0]['name'] == 'acme-renamed'


async def test_a_service_without_the_read_gets_the_upload(
    authenticated_client, test_store, stores_service
):
    service = stores_service(reads=False)
    await _check(authenticated_client)
    rows = await _check(authenticated_client)
    assert service.calls == ['POST', 'GET', 'POST']
    assert [r['local_id'] for r in rows] == [test_store.id]


async def test_a_replaced_key_uploads_to_the_new_registration(
    authenticated_client, async_db_session, test_store, stores_service
):
    """The read finds the key dead; the new registration holds no stores,
    so the list goes up again rather than reading an empty answer."""
    service = stores_service()
    await _check(authenticated_client)
    # The service no longer knows this installation's key.
    service.revoked.update(service.minted)
    rows = await _check(authenticated_client)
    assert service.calls[-1] == 'POST'
    assert [r['local_id'] for r in rows] == [test_store.id]


async def test_a_key_from_before_this_release_uploads_once(
    authenticated_client, async_db_session, test_store, stores_service
):
    """An installation that never recorded an upload uploads first."""
    service = stores_service()
    service.minted.append('vas_existing')
    async_db_session.add(
        AppSettings(
            key=ads_client.KEY_KEY, value=encrypt_password('vas_existing')
        )
    )
    await async_db_session.commit()
    await _check(authenticated_client)
    await _check(authenticated_client)
    assert service.calls == ['POST', 'GET']


@pytest.mark.parametrize('answer', ['other404', 'down'])
async def test_a_failed_read_never_makes_the_panel_worse_than_uploading(
    authenticated_client, test_store, stores_service, answer
):
    """The read only saves an upload. A service that refuses it in words
    we did not foresee, or fails it just now, still gets the upload, and
    the panel shows the stores as it did before the read existed."""
    service = stores_service()
    await _check(authenticated_client)
    service.reads = answer
    rows = await _check(authenticated_client)
    assert service.calls == ['POST', 'GET', 'POST']
    assert [r['local_id'] for r in rows] == [test_store.id]
