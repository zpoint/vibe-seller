"""Workflow test: an AdsPower store through the API, the UI's way.

The store form saves the profile id (``browser_oauth`` → the
engine's ``browser_ref``) and the API key inside ``browser_config``
under the neutral key — the same shape the future generic credential
storage produces. Pins the round-trip AND the response-side secret
contract: the key must never come back in plaintext.
"""

import json

import pytest

from app.browser.adapters.adspower import AdsPowerClient
from app.browser.manager import inject_vendor_store_config
from app.models.store import Store
from tests.unit.test_browser.fake_adspower_api import FakeAdsPowerApi
from tests.workflow.test_wf_agent_mcp import call_tool, rpc, tool_definition

pytestmark = pytest.mark.workflow

_ORIGINAL_KEY = 'adspower-original-canary-1234'
_REPLACEMENT_KEY = 'adspower-replacement-canary-5678'


@pytest.fixture
async def fake_adspower_api(monkeypatch):
    monkeypatch.setattr(AdsPowerClient, 'min_interval_s', 0.0)
    server = FakeAdsPowerApi()
    server.api_key = _ORIGINAL_KEY
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


async def _create_with_prefixed_key(admin_client):
    r = await admin_client.post(
        '/api/stores',
        json={
            'name': 'AdsPower Config Canary',
            'browser_backend': 'adspower',
            'browser_oauth': 'kaaaaaa1',
            'browser_config': {
                'adspower_api_key': _ORIGINAL_KEY,
                'client_path': '/old/synthetic/path',
            },
        },
    )
    assert r.status_code == 200, r.text
    assert _ORIGINAL_KEY not in r.text
    return r.json()


async def _stored_config_and_auth(override_async_session, store_id, api):
    """Read storage directly, then authenticate the real client with it."""
    async with override_async_session() as db:
        store = await db.get(Store, store_id)
        assert store is not None
        cfg = json.loads(store.browser_config)
        await inject_vendor_store_config(cfg, store, db)
        client = AdsPowerClient(cfg)
        client._port = api.port
        client._read_port = lambda: api.port
        refs = await client.list_stores()
    return cfg, refs


async def test_create_adspower_store_round_trip(admin_client):
    r = await admin_client.post(
        '/api/stores',
        json={
            'name': 'Adspower Store',
            'browser_backend': 'adspower',
            'browser_oauth': 'kaaaaaa1',
            'browser_config': {
                'api_key': 'sk-live-secret-key-123',
                'client_path': 'C:\\Program Files\\AdsPower Global',
            },
            'platforms': ['amazon'],
            'countries': ['US'],
        },
    )
    assert r.status_code == 200
    s = r.json()
    assert s['browser_backend'] == 'adspower'
    assert s['browser_oauth'] == 'kaaaaaa1'
    # The response-side secret contract: the stored key is masked for
    # every caller (the shared redact classifier keys on the name).
    cfg = s['browser_config']
    assert cfg['api_key'] != 'sk-live-secret-key-123'
    assert cfg['client_path'] == 'C:\\Program Files\\AdsPower Global'
    assert cfg['api_key']  # masked, not dropped


async def test_create_adspower_store_minimal(admin_client):
    r = await admin_client.post(
        '/api/stores',
        json={
            'name': 'Adspower Bare',
            'browser_backend': 'adspower',
        },
    )
    assert r.status_code == 200
    assert r.json()['browser_backend'] == 'adspower'


async def test_mcp_store_schema_includes_every_ui_selectable_vendor(
    admin_client,
):
    """The MCP schema is derived from the registry that feeds the UI."""
    ui_vendors = (await admin_client.get('/api/browser-vendors')).json()
    selectable = {v['key'] for v in ui_vendors if v['selectable']}
    definition = await tool_definition(admin_client, 'manage_store')
    choices = set(
        definition['inputSchema']['properties']['browser_backend']['enum']
    )
    assert 'adspower' in selectable
    assert selectable <= choices


async def test_mcp_manage_store_creates_adspower_store(admin_client):
    """Creation stores only the binding; no AdsPower runtime is started."""
    created, envelope = await call_tool(
        admin_client,
        'manage_store',
        {
            'action': 'create',
            'name': 'MCP Adspower Store',
            'browser_backend': 'adspower',
            'browser_oauth': 'kaaaaaa1',
            'browser_config': {'api_key': 'sk-test-adspower-key'},
        },
    )
    assert envelope['isError'] is False
    store = created['created']
    assert store['browser_backend'] == 'adspower'
    assert store['browser_oauth'] == 'kaaaaaa1'
    assert store['browser_config']['api_key'] != 'sk-test-adspower-key'


async def test_mcp_manage_store_still_rejects_an_unknown_vendor(admin_client):
    """Registry-driven choices do not make arbitrary backend strings valid."""
    r = await rpc(
        admin_client,
        'tools/call',
        {
            'name': 'manage_store',
            'arguments': {
                'action': 'create',
                'name': 'Unknown Vendor Store',
                'browser_backend': 'not-registered',
            },
        },
    )
    assert r.json()['error']['code'] == -32602
    assert 'not-registered' in r.json()['error']['message']
    assert (await admin_client.get('/api/stores')).json() == []


async def test_masked_prefixed_key_echo_preserves_auth(
    admin_client, override_async_session, fake_adspower_api
):
    """GET → edit one non-secret → PUT must not store the GET's mask."""
    created = await _create_with_prefixed_key(admin_client)
    store_id = created['id']
    assert created['browser_config']['adspower_api_key'] == '****1234'

    r = await admin_client.get(f'/api/stores/{store_id}')
    assert r.status_code == 200, r.text
    assert _ORIGINAL_KEY not in r.text
    edited = r.json()['browser_config']
    assert edited['adspower_api_key'] == '****1234'
    edited['client_path'] = '/new/synthetic/path'

    r = await admin_client.put(
        f'/api/stores/{store_id}', json={'browser_config': edited}
    )
    assert r.status_code == 200, r.text
    assert _ORIGINAL_KEY not in r.text
    assert r.json()['browser_config']['adspower_api_key'] == '****1234'
    assert r.json()['browser_config']['client_path'] == '/new/synthetic/path'

    cfg, refs = await _stored_config_and_auth(
        override_async_session, store_id, fake_adspower_api
    )
    assert cfg['adspower_api_key'] == _ORIGINAL_KEY
    assert len(refs) == 2


async def test_explicit_prefixed_key_replacement_preserves_auth(
    admin_client, override_async_session, fake_adspower_api
):
    """A fresh secret is a replacement, not an echoed mask to restore."""
    created = await _create_with_prefixed_key(admin_client)
    store_id = created['id']
    r = await admin_client.get(f'/api/stores/{store_id}')
    edited = r.json()['browser_config']
    edited['adspower_api_key'] = _REPLACEMENT_KEY
    edited['client_path'] = '/replacement/synthetic/path'
    fake_adspower_api.api_key = _REPLACEMENT_KEY

    r = await admin_client.put(
        f'/api/stores/{store_id}', json={'browser_config': edited}
    )
    assert r.status_code == 200, r.text
    assert _ORIGINAL_KEY not in r.text
    assert _REPLACEMENT_KEY not in r.text
    assert r.json()['browser_config']['adspower_api_key'] == '****5678'

    cfg, refs = await _stored_config_and_auth(
        override_async_session, store_id, fake_adspower_api
    )
    assert cfg['adspower_api_key'] == _REPLACEMENT_KEY
    assert len(refs) == 2


async def test_machine_credential_flow_survives_non_secret_store_edit(
    admin_client, override_async_session, fake_adspower_api
):
    """The UI-supported machine-login flow has no per-store key to echo."""
    r = await admin_client.post(
        '/api/browser-vendors/adspower/credentials',
        json={'api_key': _ORIGINAL_KEY},
    )
    assert r.status_code == 200, r.text
    assert _ORIGINAL_KEY not in r.text
    r = await admin_client.post(
        '/api/stores',
        json={
            'name': 'AdsPower Machine Login Canary',
            'browser_backend': 'adspower',
            'browser_oauth': 'kaaaaaa1',
            'browser_config': {'client_path': '/old/synthetic/path'},
        },
    )
    assert r.status_code == 200, r.text
    store_id = r.json()['id']

    r = await admin_client.get(f'/api/stores/{store_id}')
    edited = r.json()['browser_config']
    assert 'adspower_api_key' not in edited
    edited['client_path'] = '/new/synthetic/path'
    r = await admin_client.put(
        f'/api/stores/{store_id}', json={'browser_config': edited}
    )
    assert r.status_code == 200, r.text
    assert _ORIGINAL_KEY not in r.text

    cfg, refs = await _stored_config_and_auth(
        override_async_session, store_id, fake_adspower_api
    )
    assert cfg['adspower_api_key'] == _ORIGINAL_KEY
    assert cfg['client_path'] == '/new/synthetic/path'
    assert len(refs) == 2
