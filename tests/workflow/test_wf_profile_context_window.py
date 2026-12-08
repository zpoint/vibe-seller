"""A non-Claude profile cannot be saved without its context window.

Through the REST API every create and update goes through
``ProfileManager``, which refuses a non-Claude model with no usable
``CLAUDE_CODE_AUTO_COMPACT_WINDOW`` (Claude Code would never compact a
``[1m]`` model it does not know). The list flags profiles saved before
the rule that the upgrade could not fill.
"""

import json

import pytest

pytestmark = pytest.mark.workflow

W = 'CLAUDE_CODE_AUTO_COMPACT_WINDOW'
MAX = 'CLAUDE_CODE_MAX_CONTEXT_TOKENS'

RELAY = {
    'ANTHROPIC_BASE_URL': 'https://relay.example/anthropic',
    'ANTHROPIC_AUTH_TOKEN': 'sk-test',
    'ANTHROPIC_MODEL': 'relay-model-x',
}

MINIMAX = {
    'ANTHROPIC_BASE_URL': 'https://api.minimax.cn/anthropic',
    'ANTHROPIC_AUTH_TOKEN': 'sk-test',
    'ANTHROPIC_MODEL': 'MiniMax-M3.1-Flash[1m]',
    'ANTHROPIC_DEFAULT_SONNET_MODEL': 'MiniMax-M3.1-Flash[1m]',
    'ANTHROPIC_DEFAULT_OPUS_MODEL': 'MiniMax-M3.1-Flash[1m]',
    'ANTHROPIC_DEFAULT_HAIKU_MODEL': 'MiniMax-M3.1-Flash[1m]',
}


async def _create(client, pid, env):
    return await client.post(
        '/api/profiles', json={'id': pid, 'name': pid, 'env': env}
    )


async def test_create_without_window_is_refused(
    admin_client, isolated_profiles
):
    r = await _create(admin_client, 'relay', RELAY)
    assert r.status_code == 400
    assert W in r.json()['detail']
    assert 'relay-model-x' in r.json()['detail']
    assert not isolated_profiles.exists() or 'relay' not in json.loads(
        isolated_profiles.read_text(encoding='utf-8')
    ).get('profiles', {})


async def test_create_with_window_saves_and_fills_max_context(admin_client):
    r = await _create(admin_client, 'mm', {**MINIMAX, W: '1000000'})
    assert r.status_code == 200, r.text
    assert r.json()['env'][W] == '1000000'
    # Every tier holds 1M, so max-context follows.
    assert r.json()['env'][MAX] == '1000000'


async def test_a_claude_profile_needs_no_window(admin_client):
    r = await _create(
        admin_client,
        'proxy-claude',
        {
            'ANTHROPIC_BASE_URL': 'https://relay.example/anthropic',
            'ANTHROPIC_AUTH_TOKEN': 'sk-test',
            'ANTHROPIC_MODEL': 'claude-sonnet-5-5',
        },
    )
    assert r.status_code == 200, r.text
    assert W not in r.json()['env']


async def test_update_cannot_drop_the_window(admin_client, isolated_profiles):
    r = await _create(admin_client, 'relay', {**RELAY, W: '200000'})
    assert r.status_code == 200, r.text

    r = await admin_client.put('/api/profiles/relay', json={'env': RELAY})
    assert r.status_code == 400
    stored = json.loads(isolated_profiles.read_text(encoding='utf-8'))[
        'profiles'
    ]['relay']
    assert stored['env'][W] == '200000'


async def test_list_flags_a_stored_profile_without_window(
    admin_client, isolated_profiles
):
    # Saved before the rule, with a model the upgrade cannot size.
    isolated_profiles.write_text(
        json.dumps({
            'profiles': {
                'default': {'name': 'Claude', 'env': {}},
                'relay': {'name': 'Relay', 'env': RELAY},
                'mm': {'name': 'MiniMax', 'env': {**MINIMAX, W: '1000000'}},
            }
        }),
        encoding='utf-8',
    )
    r = await admin_client.get('/api/profiles')
    flags = {p['id']: p['context_window_missing'] for p in r.json()['profiles']}
    assert flags == {'default': False, 'relay': True, 'mm': False}

    # Setting it from the edit form clears the flag.
    r = await admin_client.put(
        '/api/profiles/relay', json={'env': {**RELAY, W: '128000'}}
    )
    assert r.status_code == 200, r.text
    r = await admin_client.get('/api/profiles')
    assert not next(p for p in r.json()['profiles'] if p['id'] == 'relay')[
        'context_window_missing'
    ]
