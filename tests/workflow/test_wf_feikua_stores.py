"""The 飞跨 (Feikua) store flows through the generic vendor surface.

A ``CARDINALITY_SINGLE`` vendor with a three-field sign-in: the
credentials route stores it, the picker lists what the signed-in
member can see, and the store binds by the shop id. The client itself
is a fake local API serving the recorded shapes.
"""

import json

from aiohttp import web
import pytest

from app.browser.adapters import (
    feikua as fk,
    feikua_login as login,
    feikua_process as process,
)
from app.browser.manager import inject_vendor_store_config
from app.models.store import Store

pytestmark = pytest.mark.workflow

_CREDS = {
    'team_name': 'demo-team',
    'username': 'demo-user',
    'password': 'demo-password-canary',
}
_ROW = {
    'shop_id': 'f0000000001',
    'shop_name': 'demo-store-one',
    'status': 'idle',
}


@pytest.fixture
async def client_api(monkeypatch):
    """A running 飞跨 client; ``signed_in`` is what its lists show."""
    state = {'signed_in': True, 'port': 0}

    async def serve(request):
        if request.path.endswith('/stores'):
            data = {'stores': [_ROW] if state['signed_in'] else []}
        else:
            accounts = [{'account_id': 'a'}] if state['signed_in'] else []
            data = {'accounts': accounts}
        return web.json_response({'code': 0, 'data': data, 'msg': 'success'})

    app = web.Application()
    app.router.add_route('*', '/{tail:.*}', serve)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, '127.0.0.1', 0).start()
    state['port'] = port = runner.addresses[0][1]
    monkeypatch.setattr(process, 'DEFAULT_PORT', port)
    monkeypatch.setattr(process, 'API_PORTS', (port,))
    monkeypatch.setattr(fk, '_SESSION_POLL_DELAY_S', 0.0)
    monkeypatch.setattr(
        'app.routers.browser_vendors.get_platform', lambda: 'windows'
    )
    yield state
    await runner.cleanup()


async def test_the_picker_lists_the_members_stores(admin_client, client_api):
    r = await admin_client.get('/api/browser-vendors/feikua/stores')
    assert r.status_code == 200, r.text
    assert [(s['ref'], s['name']) for s in r.json()] == [
        ('f0000000001', 'demo-store-one')
    ]


async def test_signed_out_is_the_structured_status(admin_client, client_api):
    """No saved account: the form gets the sign-in state, not a 500."""
    client_api['signed_in'] = False
    r = await admin_client.get('/api/browser-vendors/feikua/stores')
    assert r.status_code == 502
    assert json.loads(r.json()['detail'])['status'] == 'login_required'


async def test_a_refused_password_reaches_the_form_as_login_required(
    admin_client, client_api, monkeypatch
):
    client_api['signed_in'] = False
    seen = []

    async def refuse(creds, state, profile, signed_in):
        seen.append(creds)
        raise login.LoginRequired(
            login.WRONG_CREDENTIALS_HINT.format(msg='密码错误')
        )

    monkeypatch.setattr(login, 'auto_login', refuse)
    r = await admin_client.post(
        '/api/browser-vendors/feikua/credentials', json=_CREDS
    )
    assert r.status_code == 200, r.text
    r = await admin_client.get('/api/browser-vendors/feikua/stores')
    assert r.status_code == 502
    assert json.loads(r.json()['detail'])['status'] == 'login_required'
    assert seen == [login.Credentials(**_CREDS)]


async def test_credentials_roundtrip_never_returns_the_password(admin_client):
    r = await admin_client.post(
        '/api/browser-vendors/feikua/credentials', json=_CREDS
    )
    assert r.status_code == 200, r.text
    r = await admin_client.get('/api/browser-vendors/feikua/credentials')
    body = r.json()
    assert body['configured'] is True
    assert body['team_name'] == 'demo-team'
    assert body['username'] == 'demo-user'
    assert _CREDS['password'] not in r.text


async def test_a_bound_store_lists_through_its_injected_config(
    admin_client, override_async_session, client_api
):
    r = await admin_client.post(
        '/api/stores',
        json={
            'name': 'Feikua Canary',
            'browser_backend': 'feikua',
            'browser_oauth': 'f0000000001',
            'browser_config': {f'feikua_{k}': v for k, v in _CREDS.items()},
        },
    )
    assert r.status_code == 200, r.text
    assert _CREDS['password'] not in r.text
    assert r.json()['browser_oauth'] == 'f0000000001'
    async with override_async_session() as db:
        store = await db.get(Store, r.json()['id'])
        cfg = json.loads(store.browser_config)
        await inject_vendor_store_config(cfg, store, db)
    client = fk.FeikuaClient(cfg)
    await client.ensure_running()
    await client.ensure_logged_in()
    assert [ref.ref for ref in await client.list_stores()] == ['f0000000001']
