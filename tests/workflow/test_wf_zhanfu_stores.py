"""The 站斧 store flows through the generic vendor surface.

A ``CARDINALITY_SINGLE`` vendor WITH machine credentials (the
username + password pair, the BitBrowser shape): the credentials
route stores them, the picker lists the account's stores from the
client, and the store binds by the mall id (``browser_oauth``). The
client's behaviour is faked at the class level for the route tests;
the auto-login path itself is pinned by the unit suite (the recorded
Login/list shapes served by a fake local API).
"""

import json
from unittest import mock

import pytest

from app.browser.adapters.zhanfu import ZhanfuClient
from app.browser.inject.client import StoreRef
from app.browser.inject.errors import LoginRequired

pytestmark = pytest.mark.workflow

_CREDS = {'username': 'demo-member', 'password': 'demo-secret-canary'}


def _patch_platform(monkeypatch, platform='windows'):
    """The generic stores route gates on the spec's platforms; pin the
    platform so the tests run on any CI OS (linux would 400)."""
    monkeypatch.setattr(
        'app.routers.browser_vendors.get_platform', lambda: platform
    )


def _fake_client_behavior(*, stores=None, logged_out=False):
    ZhanfuClient.ensure_running = mock.AsyncMock(return_value=None)
    ZhanfuClient.ensure_logged_in = mock.AsyncMock(
        side_effect=LoginRequired() if logged_out else None
    )
    ZhanfuClient.list_stores = mock.AsyncMock(return_value=stores or [])


@pytest.fixture(autouse=True)
def _restore_client_methods():
    saved = {
        name: getattr(ZhanfuClient, name)
        for name in ('ensure_running', 'ensure_logged_in', 'list_stores')
    }
    yield
    for name, attr in saved.items():
        setattr(ZhanfuClient, name, attr)


async def test_zhanfu_lists_stores(admin_client, monkeypatch):
    _patch_platform(monkeypatch)
    _fake_client_behavior(
        stores=[
            StoreRef(
                ref='p0000001',
                name='demo-store-one',
                remote_env='#p0000001 demo-store-one',
                platform='自定义平台',
            ),
            StoreRef(
                ref='p0000002',
                name='demo-store-two',
                remote_env='#p0000002 demo-store-two',
            ),
        ]
    )
    r = await admin_client.get('/api/browser-vendors/zhanfu/stores')
    assert r.status_code == 200
    body = r.json()
    assert [s['ref'] for s in body] == ['p0000001', 'p0000002']
    assert body[0]['remote_env'] == '#p0000001 demo-store-one'


async def test_zhanfu_store_binds_by_mall_id(admin_client):
    """Creating a store the way the UI does: backend 'zhanfu' with the
    picked store's mall id in browser_oauth — nothing else."""
    r = await admin_client.post(
        '/api/stores',
        json={
            'name': 'zf-store',
            'browser_backend': 'zhanfu',
            'browser_oauth': 'p0000001',
        },
    )
    assert r.status_code == 200
    created = r.json()
    assert created['browser_backend'] == 'zhanfu'
    assert created['browser_oauth'] == 'p0000001'
    listing = (await admin_client.get('/api/stores')).json()
    mine = next(s for s in listing if s['name'] == 'zf-store')
    assert mine['browser_oauth'] == 'p0000001'


async def test_zhanfu_logged_out_is_the_structured_status(
    admin_client, monkeypatch
):
    _patch_platform(monkeypatch)
    _fake_client_behavior(logged_out=True)
    r = await admin_client.get('/api/browser-vendors/zhanfu/stores')
    assert r.status_code == 502
    assert json.loads(r.json()['detail'])['status'] == 'login_required'


async def test_zhanfu_credentials_roundtrip_masks_the_secret(
    admin_client,
):
    r = await admin_client.post(
        '/api/browser-vendors/zhanfu/credentials', json=_CREDS
    )
    assert r.status_code == 200, r.text
    r = await admin_client.get('/api/browser-vendors/zhanfu/credentials')
    assert r.status_code == 200
    body = r.json()
    assert body['configured'] is True
    assert body['username'] == _CREDS['username']
    # The secret is never returned.
    assert 'password' not in body


async def test_zhanfu_store_config_secrets_are_masked_in_responses(
    admin_client,
):
    r = await admin_client.post(
        '/api/stores',
        json={
            'name': 'Zhanfu Config Canary',
            'browser_backend': 'zhanfu',
            'browser_oauth': 'p0000001',
            'browser_config': {
                'zhanfu_username': _CREDS['username'],
                'zhanfu_password': _CREDS['password'],
            },
        },
    )
    assert r.status_code == 200, r.text
    assert _CREDS['password'] not in r.text
    cfg = r.json()['browser_config']
    assert cfg['zhanfu_username'] == _CREDS['username']


async def test_zhanfu_twist_unbound_store_has_no_mall_id(admin_client):
    """Negative control: the binding is the picked store's mall id —
    a store created without one (not via the picker) carries an empty
    browser_oauth, never a fabricated id."""
    r = await admin_client.post(
        '/api/stores',
        json={'name': 'zf-store-unbound', 'browser_backend': 'zhanfu'},
    )
    assert r.status_code == 200
    assert r.json()['browser_oauth'] in ('', None)
