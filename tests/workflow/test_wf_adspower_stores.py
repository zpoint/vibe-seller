"""Workflow test: an AdsPower store through the API, the UI's way.

The store form saves the profile id (``browser_oauth`` → the
engine's ``browser_ref``) and the API key inside ``browser_config``
under the neutral key — the same shape the future generic credential
storage produces. Pins the round-trip AND the response-side secret
contract: the key must never come back in plaintext.
"""

import pytest

from tests.workflow.test_wf_agent_mcp import call_tool, rpc, tool_definition

pytestmark = pytest.mark.workflow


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
