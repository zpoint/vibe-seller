"""Settings → Integrations → Custom MCP, driven in the browser.

The config step a user takes, against a stand-in MCP server this test
serves itself (``fake_mcp_server``): paste the vendor's JSON (no
``type``, text around it — what vendors publish) and Save; saving
connects first and lists the server's tool, and a server that does not
connect is not saved. The token the user pasted is never on the page
afterwards. Then turn it off and on, delete it, and add it again.

No model is involved — it runs in the mock-CLI job and on the shared
e2e server alike. Whether a TASK then uses the server is
``test_custom_mcp_live.py``.
"""

import json
import uuid

import httpx
from playwright.sync_api import Page, expect
import pytest

from tests.e2e import e2e_helpers, fake_mcp_server

pytestmark = pytest.mark.e2e


@pytest.fixture
def mcp_server():
    server = fake_mcp_server.serve()
    yield server
    server.shutdown()


@pytest.fixture
def server_name(api_client):
    """A server name this test alone uses; none of it is left behind.

    The e2e server is shared by every xdist worker, so a name two tests
    share lets one test's cleanup delete the other's server mid-run.
    """
    name = f'e2e-ui-{uuid.uuid4().hex[:8]}'

    def _delete_ours():
        listed = api_client.get(
            f'{e2e_helpers.BASE_URL}/api/custom-mcp-servers'
        )
        for s in listed.json():
            if s['name'] == name:
                api_client.delete(
                    f'{e2e_helpers.BASE_URL}/api/custom-mcp-servers/{s["id"]}'
                )

    _delete_ours()
    yield name
    _delete_ours()


def _open_integrations(page: Page):
    page.get_by_test_id('nav-settings').click()
    page.get_by_role('button', name='Integrations').click()
    card = page.get_by_test_id('custom-mcp-card')
    card.scroll_into_view_if_needed()
    expect(card).to_be_visible()
    return card


def test_add_toggle_delete_and_add_again(
    authenticated_page: Page,
    mcp_server,
    server_name: str,
    api_client: httpx.Client,
):
    page = authenticated_page
    card = _open_integrations(page)

    paste = 'Install this MCP: ' + json.dumps({
        'mcpServers': {server_name: fake_mcp_server.http_config(mcp_server)}
    })
    card.get_by_test_id('custom-mcp-add').click()
    card.get_by_test_id('custom-mcp-config').fill(paste)
    card.get_by_test_id('custom-mcp-name').fill(server_name)
    card.get_by_test_id('custom-mcp-save').click()

    row = card.get_by_test_id(f'custom-mcp-row-{server_name}')
    expect(row).to_be_visible()
    expect(row.get_by_test_id('custom-mcp-state')).to_have_text('On')
    # Saving connected first and shows what it found.
    result = row.get_by_test_id('custom-mcp-test-result')
    expect(result).to_contain_text(
        f'Connected to {fake_mcp_server.SERVER_NAME} — 1 tools',
        timeout=30_000,
    )
    row.get_by_role('button', name='Show tools').click()
    expect(row.get_by_test_id('custom-mcp-tools')).to_contain_text(
        fake_mcp_server.TOOL_NAME
    )
    # Normalized for Claude Code, and the credential is gone from view.
    expect(row).to_contain_text('HTTP')
    assert fake_mcp_server.TOKEN not in page.content()

    # The server saw exactly the handshake a task's CLI performs.
    methods = [c.get('method') for c in mcp_server.received()]
    assert methods[:3] == [
        'initialize',
        'notifications/initialized',
        'tools/list',
    ], methods

    row.get_by_test_id('custom-mcp-toggle').click()
    expect(row.get_by_test_id('custom-mcp-state')).to_have_text('Off')
    listed = api_client.get(f'{e2e_helpers.BASE_URL}/api/custom-mcp-servers')
    (ours,) = [s for s in listed.json() if s['name'] == server_name]
    assert ours['enabled'] is False
    row.get_by_test_id('custom-mcp-toggle').click()
    expect(row.get_by_test_id('custom-mcp-state')).to_have_text('On')

    page.once('dialog', lambda d: d.accept())
    row.get_by_test_id('custom-mcp-delete').click()
    expect(row).to_have_count(0)
    listed = api_client.get(f'{e2e_helpers.BASE_URL}/api/custom-mcp-servers')
    assert server_name not in [s['name'] for s in listed.json()]

    # Add the same server again: the name is free, and it connects.
    card.get_by_test_id('custom-mcp-add').click()
    card.get_by_test_id('custom-mcp-config').fill(paste)
    card.get_by_test_id('custom-mcp-name').fill(server_name)
    card.get_by_test_id('custom-mcp-save').click()
    expect(row.get_by_test_id('custom-mcp-test-result')).to_contain_text(
        f'Connected to {fake_mcp_server.SERVER_NAME} — 1 tools',
        timeout=30_000,
    )
    listed = api_client.get(f'{e2e_helpers.BASE_URL}/api/custom-mcp-servers')
    assert [s['name'] for s in listed.json()].count(server_name) == 1


def test_a_paste_claude_code_would_refuse_is_explained_not_saved(
    authenticated_page: Page, server_name: str
):
    """A token-in-a-variable config would be filled from the AGENT's
    environment (its model key); the form says what to do instead."""
    page = authenticated_page
    card = _open_integrations(page)
    card.get_by_test_id('custom-mcp-add').click()
    card.get_by_test_id('custom-mcp-config').fill(
        json.dumps({
            'mcpServers': {
                server_name: {
                    'url': 'https://mcp.example.com/mcp',
                    'headers': {'Authorization': 'Bearer ${MY_TOKEN}'},
                }
            }
        })
    )
    card.get_by_test_id('custom-mcp-name').fill(server_name)
    card.get_by_test_id('custom-mcp-save').click()
    expect(card.get_by_test_id('custom-mcp-error')).to_contain_text(
        'replace it with the real token'
    )
    row = card.get_by_test_id(f'custom-mcp-row-{server_name}')
    expect(row).to_have_count(0)


def test_a_server_that_does_not_connect_is_not_saved(
    authenticated_page: Page, mcp_server, server_name: str
):
    """Like the AI-profile save: the panel connects first and refuses
    to save a server that does not answer (here, a wrong token)."""
    page = authenticated_page
    card = _open_integrations(page)
    card.get_by_test_id('custom-mcp-add').click()
    card.get_by_test_id('custom-mcp-config').fill(
        json.dumps({
            'mcpServers': {
                server_name: {
                    'url': fake_mcp_server.url_of(mcp_server),
                    'headers': {'Authorization': 'Bearer wrong-token'},
                }
            }
        })
    )
    card.get_by_test_id('custom-mcp-name').fill(server_name)
    card.get_by_test_id('custom-mcp-save').click()
    expect(card.get_by_test_id('custom-mcp-error')).to_contain_text(
        f"Couldn't connect to {server_name}, so it wasn't saved: the token is "
        'wrong or no longer valid'
    )
    row = card.get_by_test_id(f'custom-mcp-row-{server_name}')
    expect(row).to_have_count(0)
    expect(card.get_by_test_id('custom-mcp-form')).to_be_visible()


@pytest.fixture
def oauth_server():
    """A service that wants a browser sign-in instead of a pasted key."""
    server = fake_mcp_server.serve(oauth=True)
    yield server
    server.shutdown()


def _answer_on_the_vendor_page(page: Page, open_it, answer: str) -> None:
    """Click *open_it*; on the tab it opens, choose allow or deny."""
    with page.context.expect_page() as opened:
        open_it.click()
    vendor = opened.value
    vendor.locator(f'#{answer}').click()
    vendor.wait_for_url('**/api/custom-mcp-servers/sign-in/callback**')
    vendor.close()


def test_sign_in_expiry_and_signing_in_again(
    authenticated_page: Page, oauth_server, server_name: str
):
    """The whole authorization, as a user meets it.

    Paste an address with no key, be asked to sign in, refuse once,
    allow, then have the vendor drop the grant: the row and the top bar
    say so, the top bar leads to the row, and signing in again clears
    both.
    """
    page = authenticated_page
    card = _open_integrations(page)
    card.get_by_test_id('custom-mcp-add').click()
    card.get_by_test_id('custom-mcp-config').fill(
        fake_mcp_server.url_of(oauth_server)
    )
    card.get_by_test_id('custom-mcp-name').fill(server_name)
    save = card.get_by_test_id('custom-mcp-save')
    ask = card.get_by_test_id('custom-mcp-sign-in-open')
    row = card.get_by_test_id(f'custom-mcp-row-{server_name}')

    # Refused at the vendor: said so, and nothing is saved.
    save.click()
    _answer_on_the_vendor_page(page, ask, 'deny')
    expect(card.get_by_test_id('custom-mcp-error')).to_contain_text(
        f"{server_name} wasn't authorized", timeout=15_000
    )
    expect(row).to_have_count(0)

    # Allowed: saved, connected, and no credential is on the page.
    save.click()
    _answer_on_the_vendor_page(page, ask, 'allow')
    expect(row.get_by_test_id('custom-mcp-test-result')).to_contain_text(
        f'Connected to {fake_mcp_server.SERVER_NAME} — 1 tools',
        timeout=30_000,
    )
    expect(row.get_by_test_id('custom-mcp-state')).to_have_text('On')
    assert 'Bearer' not in row.inner_text()

    # The vendor drops the grant: only the person can fix that.
    oauth_server.oauth.revoke()
    row.get_by_test_id('custom-mcp-test').click()
    again = row.get_by_test_id('custom-mcp-reauthorize')
    expect(again).to_be_visible(timeout=30_000)
    expect(row.get_by_test_id('custom-mcp-state')).to_have_text(
        'Authorization expired'
    )

    # Seen from another page, the top bar brings them to the row. The bar
    # shows one thing at a time and a waiting task comes first, so other
    # tests' tasks on this shared server are kept out of this page.
    page.route(
        '**/api/tasks/attention',
        lambda route: route.fulfill(json={'waiting_tasks': []}),
    )
    page.goto(f'{e2e_helpers.BASE_URL}/tasks')
    banner = page.get_by_test_id('mcp-expired-banner')
    expect(banner).to_be_visible(timeout=15_000)
    banner.click()
    expect(again).to_be_in_viewport(timeout=15_000)

    _answer_on_the_vendor_page(page, again, 'allow')
    expect(row.get_by_test_id('custom-mcp-state')).to_have_text(
        'On', timeout=30_000
    )
    expect(again).to_have_count(0)
