"""The Amazon Ads panel shows the stores' state through every failure.

The panel's check used to upload the whole store list on every visit;
it now reads (GET /me/stores) unless the list changed. These tests
drive the real page in a real browser, against a server of their own
and an ads service stand-in that can be broken on purpose, and check
both what the page shows and what reached the service:

* a visit after the list was uploaded reads, and still shows the list;
* a consent finished on Amazon's side shows up on "I've authorized it";
* a renamed store is uploaded again;
* the service down, failing, or older than the read: the page says so
  or falls back, and recovers when the service does;
* the service no longer knows the key: registered again, list uploaded;
* this server restarted: still a read, still the list;
* several checks at once share one request.
"""

from __future__ import annotations

import re

import httpx
from playwright.sync_api import Page, expect
import pytest

from tests.e2e import e2e_helpers
from tests.e2e.fake_ads_store_service import FakeAdsStores
from tests.e2e.own_server import owned_agent_stack, pick_free_port

pytestmark = [pytest.mark.e2e]

SERVICE: FakeAdsStores | None = None
SERVER = None


@pytest.fixture(scope='module', autouse=True)
def own_stack():
    """This module's server, pointed at a stand-in this module controls."""
    global SERVICE, SERVER
    SERVICE = FakeAdsStores(pick_free_port())
    SERVICE.start()
    try:
        with owned_agent_stack(
            env={
                'VIBE_ADS_SERVICE_URL': SERVICE.url,
                # The checkout's build is already there; a second build
                # would empty frontend/dist under a running server.
                'VIBE_SKIP_FRONTEND_BUILD': '1',
            },
        ) as server:
            SERVER = server
            yield server
    finally:
        SERVICE.stop()


@pytest.fixture
def service():
    SERVICE.state.mode = 'ok'
    SERVICE.state.delay = 0.0
    if SERVICE._server is None:
        SERVICE.start()
    yield SERVICE
    SERVICE.release()
    SERVICE.state.mode = 'ok'
    SERVICE.state.delay = 0.0
    if SERVICE._server is None:
        SERVICE.start()


@pytest.fixture
def store(api_client):
    """A store of its own for each test, with a name no other test uses."""
    created = e2e_helpers.create_store(api_client, f'panel-{pick_free_port()}')
    yield created
    api_client.delete(f'{e2e_helpers.BASE_URL}/api/stores/{created["id"]}')


def _open_panel(page: Page) -> None:
    page.goto(f'{e2e_helpers.BASE_URL}/settings/integrations')
    expect(page.get_by_test_id('ads-card')).to_be_visible()


def _row(page: Page, name: str):
    return page.get_by_test_id('ads-stores').locator('tr', has_text=name)


def _settled(page: Page, name: str):
    """The panel finished its check and lists *name*."""
    row = _row(page, name)
    expect(row).to_be_visible(timeout=30_000)
    return row


def _error(page: Page):
    return page.get_by_test_id('ads-card').locator('p.text-destructive')


def _uploaded(page: Page, service: FakeAdsStores, store: dict) -> None:
    """Precondition: this store's current list has been uploaded.

    Through the API, with no panel open: an open panel may look again on
    the server's ``ads_auth`` event, after the calls are cleared.
    """
    response = page.request.post(
        f'{e2e_helpers.BASE_URL}/api/ads/stores/sync', data={}, timeout=60_000
    )
    assert response.ok, response.text()
    assert store['id'] in [s['local_id'] for s in response.json()['stores']]
    assert 'POST' in service.store_calls()
    service.clear_calls()


def _rename(api_client: httpx.Client, store: dict, name: str) -> dict:
    response = api_client.put(
        f'{e2e_helpers.BASE_URL}/api/stores/{store["id"]}',
        json={'name': name},
        timeout=60,
    )
    assert response.status_code == 200, response.text
    return {**store, 'name': name}


# ── the ordinary path ─────────────────────────────────────────────────


def test_a_new_list_is_uploaded_and_shown(authenticated_page, service, store):
    service.clear_calls()
    _open_panel(authenticated_page)
    row = _settled(authenticated_page, store['name'])
    expect(row).to_contain_text(re.compile('Not authorized', re.I))
    assert service.store_calls() == ['POST']


def test_an_unchanged_list_is_read_and_still_shown(
    authenticated_page, service, store
):
    _uploaded(authenticated_page, service, store)
    for _ in range(2):
        _open_panel(authenticated_page)
        _settled(authenticated_page, store['name'])
    # In-app navigation away and back mounts the panel again.
    authenticated_page.goto(f'{e2e_helpers.BASE_URL}/settings/general')
    authenticated_page.goto(f'{e2e_helpers.BASE_URL}/settings/integrations')
    _settled(authenticated_page, store['name'])
    assert set(service.store_calls()) == {'GET'}
    assert len(service.store_calls()) >= 3


def test_a_consent_finished_on_amazon_shows_on_the_recheck(
    authenticated_page, service, store
):
    page = authenticated_page
    _uploaded(page, service, store)
    _open_panel(page)
    _settled(page, store['name'])
    page.get_by_test_id(f'ads-authorize-{store["id"]}').click()
    expect(page.get_by_test_id('ads-recheck')).to_be_enabled(timeout=30_000)

    service.authorize(store['id'])
    page.get_by_test_id('ads-recheck').click()

    expect(page.get_by_test_id('ads-message')).to_contain_text('SA')
    expect(_row(page, store['name'])).to_contain_text('SA')
    assert 'POST' not in service.store_calls()


def test_a_renamed_store_is_uploaded_again(
    authenticated_page, api_client, service, store
):
    _uploaded(authenticated_page, service, store)
    renamed = _rename(api_client, store, f'{store["name"]}-renamed')
    _open_panel(authenticated_page)
    _settled(authenticated_page, renamed['name'])
    assert service.store_calls()[-1] == 'POST'


# ── the service misbehaving ───────────────────────────────────────────


def test_the_service_down_is_said_and_recovered_from(
    authenticated_page, service, store
):
    page = authenticated_page
    _uploaded(page, service, store)
    service.stop()
    _open_panel(page)
    expect(_error(page)).to_contain_text(
        'Could not reach the ads service', timeout=60_000
    )
    service.start()
    _open_panel(page)
    _settled(page, store['name'])
    expect(_error(page)).to_have_count(0)


def test_a_failing_service_is_said_and_recovered_from(
    authenticated_page, service, store
):
    page = authenticated_page
    _uploaded(page, service, store)
    service.state.mode = 'error'
    _open_panel(page)
    expect(_error(page)).to_contain_text('500', timeout=30_000)
    service.state.mode = 'ok'
    _open_panel(page)
    _settled(page, store['name'])
    expect(_error(page)).to_have_count(0)


def test_a_service_older_than_the_read_gets_the_upload(
    authenticated_page, service, store
):
    page = authenticated_page
    _uploaded(page, service, store)
    service.state.mode = 'no_get'
    _open_panel(page)
    _settled(page, store['name'])
    expect(_error(page)).to_have_count(0)
    assert service.store_calls() == ['GET', 'POST']


def test_a_key_the_service_forgot_is_replaced_and_the_list_uploaded(
    authenticated_page, service, store
):
    page = authenticated_page
    _uploaded(page, service, store)
    service.authorize(store['id'])
    service.revoke_keys()
    _open_panel(page)
    row = _settled(page, store['name'])
    # The consent was the old key's: the store is no longer authorized.
    expect(row).to_contain_text(re.compile('Not authorized', re.I))
    assert service.store_calls()[-1] == 'POST'


# ── this server restarted ─────────────────────────────────────────────


def test_after_a_restart_the_list_is_still_read_and_shown(
    authenticated_page, service, store
):
    page = authenticated_page
    _uploaded(page, service, store)
    SERVER.stop()
    SERVER.start(env={'VIBE_SKIP_FRONTEND_BUILD': '1'})
    SERVER.wait_health()
    page.goto(e2e_helpers.BASE_URL)  # the session cookie outlives it
    _open_panel(page)
    _settled(page, store['name'])
    assert service.store_calls() == ['GET']


# ── several checks at once ────────────────────────────────────────────


def test_overlapping_checks_share_one_request(
    authenticated_page, service, store
):
    """Switching tabs while the check waits mounts the panel again; the
    new panel joins the check under way instead of sending another.

    The service holds its answer until every switch is done, so the
    checks overlap however slow the browser is."""
    page = authenticated_page
    _uploaded(page, service, store)
    service.hold()
    try:
        _open_panel(page)
        service.wait_for_store_calls(1)
        for _ in range(3):
            page.get_by_test_id('settings-tab-general').click()
            page.get_by_test_id('settings-tab-integrations').click()
            expect(page.get_by_test_id('ads-card')).to_be_visible()
    finally:
        service.release()
    _settled(page, store['name'])
    assert service.store_calls() == ['GET']


def test_in_app_navigation_alone_still_rechecks(
    authenticated_page, service, store
):
    """Once a check finished, opening the panel again asks again — the
    sharing never serves a stale answer."""
    page = authenticated_page
    _uploaded(page, service, store)
    _open_panel(page)
    _settled(page, store['name'])
    page.get_by_test_id('settings-tab-general').click()
    service.authorize(store['id'])
    page.get_by_test_id('settings-tab-integrations').click()
    expect(_row(page, store['name'])).to_contain_text('SA', timeout=30_000)
