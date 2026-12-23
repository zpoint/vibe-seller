"""Admin-only actions over ``/api/mcp`` hold the route's own role.

A ``vst_`` token acts as its owner, with the owner's role. The
``integration`` and ``ads_api`` actions are thin adapters over routes
that declare ``Depends(require_admin)``; a member's token must get the
same refusal the Settings page gets — a structured ``forbidden`` error,
with the route's side effect never reached — and an admin's token must
still get through.

Real HTTP → the real MCP endpoint → the real route handlers; only the
side effect each route ends in (the CLI manager, the ads service) is
replaced, so the test can see whether the route reached it.
"""

import contextlib
import json
from types import SimpleNamespace
from unittest import mock

import pytest

from app.agent_mcp.errors import ErrorCode
from tests.mcp_route_table import gated_mcp_routes, route_id
from tests.workflow.test_wf_agent_mcp import MCP_PATH

pytestmark = pytest.mark.workflow

_CLI = 'app.routers.cli_integrations'
_ADS = 'app.routers.ads'


def _async(value=None):
    return mock.AsyncMock(return_value=value)


def _login_manager():
    """The route's login registry, holding one running sign-in."""
    view = SimpleNamespace(
        public=lambda: {'qr': False, 'url': 'https://x.test'}
    )
    return mock.Mock(get=mock.Mock(return_value=SimpleNamespace(view=view)))


# One row per admin action: (tool, args, the route it reaches, the
# patches that stand in for the route's side effect, the stub whose
# use proves the route body ran). ``{store}`` is filled with a real
# store id.
CASES = [
    (
        'integration',
        {'action': 'install', 'platform': 'wecom'},
        'cli_integrations.install',
        lambda: {f'{_CLI}.manager.install': _async({'version': '9.9.9'})},
        f'{_CLI}.manager.install',
    ),
    (
        'integration',
        {'action': 'login', 'platform': 'wecom'},
        'cli_integrations.start_login',
        lambda: {
            f'{_CLI}.manager.start_login': _async(
                SimpleNamespace(public=lambda: {'qr': False})
            )
        },
        f'{_CLI}.manager.start_login',
    ),
    (
        'integration',
        {'action': 'login_status', 'platform': 'wecom'},
        'cli_integrations.login_view',
        lambda: {f'{_CLI}.login_manager': _login_manager()},
        f'{_CLI}.login_manager',
    ),
    (
        'integration',
        {'action': 'paste', 'platform': 'wecom', 'address': 'https://x.test'},
        'cli_integrations.login_paste_back',
        lambda: {f'{_CLI}.manager.paste_back': _async()},
        f'{_CLI}.manager.paste_back',
    ),
    (
        'integration',
        {'action': 'enable', 'platform': 'wecom'},
        'cli_integrations.enable',
        lambda: {f'{_CLI}.manager.enable': _async({})},
        f'{_CLI}.manager.enable',
    ),
    (
        'integration',
        {'action': 'disable', 'platform': 'wecom'},
        'cli_integrations.disable',
        lambda: {f'{_CLI}.manager.disable': _async({})},
        f'{_CLI}.manager.disable',
    ),
    (
        'ads_api',
        {'action': 'sync'},
        'ads.sync_stores',
        lambda: {f'{_ADS}.ads_stores.refresh': _async([])},
        f'{_ADS}.ads_stores.refresh',
    ),
    (
        'ads_api',
        {'action': 'authorize', 'store_id': '{store}'},
        'ads.store_auth_url',
        lambda: {
            f'{_ADS}.ads_stores.refresh': _async([]),
            f'{_ADS}.ads_client.auth_url': _async({
                'url': 'https://consent.test/x',
                'expires_in': 1800,
            }),
            f'{_ADS}.ads_consent.begin': _async(),
        },
        f'{_ADS}.ads_client.auth_url',
    ),
    (
        'ads_api',
        {'action': 'open_consent', 'store_id': '{store}'},
        'ads.open_consent',
        lambda: {f'{_ADS}.ads_consent_tab.open_tab': _async('opened')},
        f'{_ADS}.ads_consent_tab.open_tab',
    ),
    (
        'ads_api',
        {'action': 'unbind', 'store_id': '{store}'},
        'ads.unbind_store',
        lambda: {
            f'{_ADS}.ads_client.unbind': _async({'ok': True}),
            f'{_ADS}.ads_skill.remove': _async(),
        },
        f'{_ADS}.ads_client.unbind',
    ),
]


def test_every_admin_route_the_mcp_reaches_has_a_case():
    """The cases cover exactly the admin routes read from the code —
    an adapter that starts calling another one fails here until it
    has a case."""
    assert {case[2] for case in CASES} == {
        route_id(route) for route in gated_mcp_routes()
    }


async def _mint(client) -> str:
    minted = await client.post('/api/auth/tokens', json={'name': 'agent'})
    assert minted.status_code == 200, minted.text
    token = minted.json()['token']
    assert token.startswith('vst_')
    return token


async def _call(client, token, tool, args):
    r = await client.post(
        MCP_PATH,
        json={
            'jsonrpc': '2.0',
            'id': 1,
            'method': 'tools/call',
            'params': {'name': tool, 'arguments': args},
        },
        headers={'Authorization': f'Bearer {token}'},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert 'error' not in body, body
    return body['result']


def _fill(args, store_id):
    return {
        key: store_id if value == '{store}' else value
        for key, value in args.items()
    }


@pytest.fixture
def cli_home(tmp_path):
    """An empty vibe home: the integration status cards read it."""
    with mock.patch(
        'app.cli_integrations.paths.vibe_home', return_value=tmp_path
    ):
        yield tmp_path


@pytest.mark.parametrize(
    ('tool', 'args', 'route', 'patches', 'effect'),
    CASES,
    ids=[case[2] for case in CASES],
)
async def test_member_token_is_refused_admin_token_is_not(
    admin_client,
    member_client,
    unauthed_client,
    cli_home,
    tool,
    args,
    route,
    patches,
    effect,
):
    store = await admin_client.post(
        '/api/stores', json={'name': 'Store A', 'browser_backend': 'chrome'}
    )
    assert store.status_code == 200, store.text
    arguments = _fill(args, store.json()['id'])
    member_token = await _mint(member_client)
    admin_token = await _mint(admin_client)

    stubs = patches()
    with contextlib.ExitStack() as stack:
        for target, stub in stubs.items():
            stack.enter_context(mock.patch(target, new=stub))

        member = await _call(unauthed_client, member_token, tool, arguments)
        if args['action'] == 'login_status':
            # The status half is every user's; the login view half is
            # the admin route's — a member gets the cards, not the view.
            assert member['isError'] is False, member
            assert json.loads(member['content'][0]['text'])['login'] is None
        else:
            assert member['isError'] is True, member
            payload = member['structuredContent']
            assert payload['code'] == ErrorCode.FORBIDDEN.value, payload
            assert payload['message'] == 'Admin access required'
            assert payload['recoverable'] is False
            assert 'ask_user' in payload['next_step']
        assert not stubs[effect].mock_calls

        admin = await _call(unauthed_client, admin_token, tool, arguments)
        if admin['isError']:
            assert admin['structuredContent']['code'] != (
                ErrorCode.FORBIDDEN.value
            ), admin
        assert stubs[effect].mock_calls
