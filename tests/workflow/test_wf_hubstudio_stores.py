"""The HubStudio store flows through the generic vendor surface.

A ``CARDINALITY_SINGLE`` vendor WITH machine credentials (the APP ID /
APP Secret / team-code triple): the credentials route stores them, the
picker lists the team's environments from the client, and the store
binds by the environment id (``browser_oauth``). The client's
behaviour is faked at the class level for the route tests; the
auto-login path runs against a fake local API serving the recorded
shapes (logged-out list → login → recovered list), proving the
injected ``hubstudio_<field>`` keys drive the real login flow.
"""

import json
from unittest import mock

import pytest

from app.browser.adapters.hubstudio import HubStudioClient
from app.browser.inject.client import StoreRef
from app.browser.inject.errors import LoginRequired
from app.browser.manager import inject_vendor_store_config
from app.models.store import Store

pytestmark = pytest.mark.workflow

_CREDS = {
    'app_key': '202611300000000000000000000',
    'app_secret': 'demo-secret-canary',
    'group_code': '10000001',
}


def _patch_platform(monkeypatch, platform='windows'):
    monkeypatch.setattr(
        'app.routers.browser_vendors.get_platform', lambda: platform
    )


def _fake_client_behavior(*, stores=None, logged_out=False):
    HubStudioClient.ensure_running = mock.AsyncMock(return_value=None)
    HubStudioClient.ensure_logged_in = mock.AsyncMock(
        side_effect=LoginRequired() if logged_out else None
    )
    HubStudioClient.list_stores = mock.AsyncMock(return_value=stores or [])


@pytest.fixture(autouse=True)
def _restore_client_methods():
    saved = {
        name: getattr(HubStudioClient, name)
        for name in ('ensure_running', 'ensure_logged_in', 'list_stores')
    }
    yield
    for name, attr in saved.items():
        setattr(HubStudioClient, name, attr)


async def test_hubstudio_lists_environments(admin_client, monkeypatch):
    _patch_platform(monkeypatch)
    _fake_client_behavior(
        stores=[
            StoreRef(
                ref='100000000001',
                name='demo-store-one',
                remote_env='#1 demo-store-one',
                platform='Facebook',
            ),
            StoreRef(
                ref='100000000002',
                name='demo-store-two',
                remote_env='#2 demo-store-two',
            ),
        ]
    )
    r = await admin_client.get('/api/browser-vendors/hubstudio/stores')
    assert r.status_code == 200
    body = r.json()
    assert [s['ref'] for s in body] == ['100000000001', '100000000002']
    assert body[0]['remote_env'] == '#1 demo-store-one'


async def test_hubstudio_store_binds_by_environment_id(admin_client):
    r = await admin_client.post(
        '/api/stores',
        json={
            'name': 'hub-store',
            'browser_backend': 'hubstudio',
            'browser_oauth': '100000000001',
        },
    )
    assert r.status_code == 200
    created = r.json()
    assert created['browser_backend'] == 'hubstudio'
    assert created['browser_oauth'] == '100000000001'
    listing = (await admin_client.get('/api/stores')).json()
    mine = next(s for s in listing if s['name'] == 'hub-store')
    assert mine['browser_oauth'] == '100000000001'


async def test_hubstudio_logged_out_is_the_structured_status(
    admin_client, monkeypatch
):
    _patch_platform(monkeypatch)
    _fake_client_behavior(logged_out=True)
    r = await admin_client.get('/api/browser-vendors/hubstudio/stores')
    assert r.status_code == 502
    assert json.loads(r.json()['detail'])['status'] == 'login_required'


async def test_hubstudio_credentials_roundtrip_masks_the_secret(
    admin_client,
):
    r = await admin_client.post(
        '/api/browser-vendors/hubstudio/credentials', json=_CREDS
    )
    assert r.status_code == 200, r.text
    r = await admin_client.get('/api/browser-vendors/hubstudio/credentials')
    assert r.status_code == 200
    body = r.json()
    assert body['configured'] is True
    assert body['app_key'] == _CREDS['app_key']
    assert body['group_code'] == _CREDS['group_code']
    # The secret is never returned.
    assert 'app_secret' not in body


async def test_hubstudio_store_config_secrets_are_masked_in_responses(
    admin_client,
):
    r = await admin_client.post(
        '/api/stores',
        json={
            'name': 'Hubstudio Config Canary',
            'browser_backend': 'hubstudio',
            'browser_oauth': '100000000001',
            'browser_config': {
                'hubstudio_app_key': _CREDS['app_key'],
                'hubstudio_app_secret': _CREDS['app_secret'],
                'hubstudio_group_code': _CREDS['group_code'],
            },
        },
    )
    assert r.status_code == 200, r.text
    assert _CREDS['app_secret'] not in r.text
    cfg = r.json()['browser_config']
    assert cfg['hubstudio_app_key'] == _CREDS['app_key']


async def test_injected_credentials_drive_the_auto_login(
    admin_client, override_async_session, monkeypatch
):
    """Store → inject_vendor_config → the real client logs itself in.

    The fake local API serves the recorded shapes: the first list
    answers the logged-out body, the login endpoint accepts the
    documented triple, and the second list answers the rows — the
    exact round trip verified live against client 3.61.
    """
    r = await admin_client.post(
        '/api/stores',
        json={
            'name': 'Hubstudio Login Canary',
            'browser_backend': 'hubstudio',
            'browser_oauth': '100000000001',
            'browser_config': {
                'hubstudio_app_key': _CREDS['app_key'],
                'hubstudio_app_secret': _CREDS['app_secret'],
                'hubstudio_group_code': _CREDS['group_code'],
            },
        },
    )
    assert r.status_code == 200, r.text
    store_id = r.json()['id']
    monkeypatch.setattr(HubStudioClient, 'min_interval_s', 0.0)

    rows = [
        {
            'containerCode': 100000000001,
            'serialNumber': 1,
            'containerName': 'demo-store-one',
            'accounts': None,
        }
    ]
    calls = {'list': 0}

    async def _list(request):
        calls['list'] += 1
        if calls['list'] == 1:
            return 200, {'code': 'E010009', 'msg': '登录已过期，请重新登录'}
        return 200, {
            'code': 0,
            'msg': 'Success',
            'data': {'list': rows, 'total': 1},
        }

    async def _login(request):
        body = await request.json()
        assert body == {
            'appKey': _CREDS['app_key'],
            'appSecret': _CREDS['app_secret'],
            'loginGroupCode': int(_CREDS['group_code']),
        }
        return 200, {'code': 0, 'msg': 'Success', 'data': None}

    from aiohttp import web  # noqa: PLC0415  (test-local fake)

    app = web.Application()

    async def serve(request):
        if request.path == '/api/v1/env/list':
            status, payload = await _list(request)
        elif request.path == '/api/v1/user/login':
            status, payload = await _login(request)
        else:
            status, payload = 200, {'code': 0, 'msg': 'Success'}
        return web.json_response(payload, status=status)

    app.router.add_route('*', '/{tail:.*}', serve)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = runner.addresses[0][1]
    try:
        async with override_async_session() as db:
            store = await db.get(Store, store_id)
            cfg = json.loads(store.browser_config)
            await inject_vendor_store_config(cfg, store, db)
        client = HubStudioClient({'api_port': port, **cfg})
        await client.ensure_logged_in()
        refs = await client.list_stores()
        assert [ref.name for ref in refs] == ['demo-store-one']
        # logged-out probe → (login) → logged-in verify → the real list
        assert calls['list'] == 3
    finally:
        await runner.cleanup()
