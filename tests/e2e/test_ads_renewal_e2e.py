"""Renewing Amazon Ads authorization, in the real page.

A server of this module's own, pointed at an ads-service stand-in that
also serves the consent pages (sign-in, consent, the service's result —
on the same paths as the real ones). The tests drive the real page in a
real browser, and the consent pages in a second tab the way the store's
owner would:

* every state reads in Settings, and the bar at the top opens the most
  urgent store's authorization;
* a consent finished in the other tab shows in Settings with no click
  on 「授权完成」 — bound (the dialog follows, every time, a renewal too)
  or refused for lack of ad access — through a sign-in first, too;
* the dialog's first task opens New Task for the store, filled in;
* a store browser that cannot be opened says only that, and the copied
  link stays the way in;
* an ad task on a store to renew carries the note under its title.

Every value is invented.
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


@pytest.fixture(scope='module', autouse=True)
def own_stack(tmp_path_factory):
    global SERVICE
    SERVICE = FakeAdsStores(pick_free_port())
    SERVICE.start()
    try:
        with owned_agent_stack(
            tmp_path_factory,
            'ads-renewal',
            env={
                'VIBE_ADS_SERVICE_URL': SERVICE.url,
                'VIBE_SKIP_FRONTEND_BUILD': '1',
                # A store browser whose start always fails (the
                # fake_start_vendor e2e fixture).
                'FAKE_START_VENDOR': '1',
            },
        ) as server:
            yield server
    finally:
        SERVICE.stop()


@pytest.fixture
def service():
    SERVICE.state.consent_result = 'bound'
    SERVICE.state.require_login = False
    yield SERVICE


def _store(api_client: httpx.Client, prefix: str, **kwargs) -> dict:
    return e2e_helpers.create_store(
        api_client, f'{prefix}-{pick_free_port()}', **kwargs
    )


def _open_panel(page: Page, store: dict):
    page.goto(f'{e2e_helpers.BASE_URL}/settings/integrations')
    expect(page.get_by_test_id('ads-card')).to_be_visible()
    row = page.get_by_test_id('ads-stores').locator(
        'tr', has_text=store['name']
    )
    expect(row).to_be_visible(timeout=30_000)
    return row


def _mint(page: Page, store: dict) -> str:
    page.get_by_test_id(f'ads-authorize-{store["id"]}').click()
    expect(page.get_by_test_id('ads-recheck')).to_be_enabled(timeout=30_000)
    return page.get_by_test_id('ads-auth-url').input_value()


def _consent(page: Page, link: str, *, sign_in: bool = False) -> None:
    """The store's owner, in another tab: (sign in,) allow, read the result."""
    other = page.context.new_page()
    other.goto(link)
    if sign_in:
        other.locator('#signin').click()
    other.locator('#allow').click()
    expect(other.locator('h1')).to_be_visible()
    other.close()


def test_every_state_reads_in_settings(authenticated_page, api_client, service):
    page = authenticated_page
    ending = _store(api_client, 'renew-ending')
    expired = _store(api_client, 'renew-expired')
    revoked = _store(api_client, 'renew-revoked')
    fresh = _store(api_client, 'renew-none')
    _open_panel(page, fresh)  # registers, uploads the list
    service.set_life(ending['id'], days_left=25)
    service.set_life(expired['id'], lapsed='expired')
    service.set_life(revoked['id'], lapsed='revoked')

    _open_panel(page, fresh)

    expect(page.get_by_test_id(f'ads-status-{ending["id"]}')).to_contain_text(
        'Expiring soon, please re-authorize'
    )
    expect(page.get_by_test_id(f'ads-status-{ending["id"]}')).to_contain_text(
        re.compile(r'Expires \d{4}-\d{2}-\d{2}')
    )
    expect(page.get_by_test_id(f'ads-status-{expired["id"]}')).to_contain_text(
        'Authorization expired'
    )
    expect(page.get_by_test_id(f'ads-markets-{expired["id"]}')).to_have_class(
        re.compile('line-through')
    )
    expect(page.get_by_test_id(f'ads-status-{revoked["id"]}')).to_contain_text(
        'Authorization no longer valid'
    )
    expect(page.get_by_test_id(f'ads-status-{fresh["id"]}')).to_contain_text(
        'Not authorized'
    )


def test_the_bar_opens_the_most_urgent_renewal(
    authenticated_page, api_client, service
):
    page = authenticated_page
    store = _store(api_client, 'renew-bar')
    _open_panel(page, store)
    service.set_life(store['id'], lapsed='expired')
    _open_panel(page, store)  # the lapse is now recorded here

    page.goto(f'{e2e_helpers.BASE_URL}/')
    bar = page.get_by_test_id('ads-renewal-banner')
    expect(bar).to_be_visible(timeout=30_000)
    bar.click()

    expect(page).to_have_url(re.compile(r'/settings/integrations#ads-store-'))
    link = page.get_by_test_id('ads-auth-link')
    expect(link).to_be_visible(timeout=30_000)
    named = page.url.split('#ads-store-', 1)[1]
    assert page.get_by_test_id(f'ads-authorize-{named}').count() == 1


def test_a_consent_shows_without_a_click_and_offers_a_first_task(
    authenticated_page, api_client, service
):
    page = authenticated_page
    store = _store(api_client, 'renew-first')
    _open_panel(page, store)
    link = _mint(page, store)

    _consent(page, link)

    dialog = page.get_by_test_id('ads-authorized-dialog')
    expect(dialog).to_be_visible(timeout=45_000)
    expect(dialog).to_contain_text(store['name'])
    expect(page.get_by_test_id('ads-auth-link')).to_have_count(0)
    expect(page.get_by_test_id(f'ads-status-{store["id"]}')).to_contain_text(
        'Active'
    )

    page.get_by_test_id('ads-authorized-create-task').click()
    prompt = page.locator('textarea').first
    expect(prompt).to_have_value(
        re.compile(re.escape(store['name'])), timeout=30_000
    )


def test_a_renewal_after_signing_in_shows_and_the_dialog_follows_it_too(
    authenticated_page, api_client, service
):
    page = authenticated_page
    store = _store(api_client, 'renew-again')
    _open_panel(page, store)
    service.set_life(store['id'], days_left=30)
    _open_panel(page, store)
    service.state.require_login = True
    link = _mint(page, store)

    _consent(page, link, sign_in=True)

    expect(page.get_by_test_id('ads-authorized-dialog')).to_be_visible(
        timeout=45_000
    )
    page.get_by_test_id('ads-authorized-close').click()
    expect(page.get_by_test_id(f'ads-status-{store["id"]}')).to_contain_text(
        'Active'
    )


def test_a_login_without_ad_access_is_said_without_a_click(
    authenticated_page, api_client, service
):
    page = authenticated_page
    store = _store(api_client, 'renew-noads')
    _open_panel(page, store)
    service.state.consent_result = 'no_profiles'
    link = _mint(page, store)

    _consent(page, link)

    note = page.get_by_test_id('ads-check-note')
    expect(note).to_contain_text('no access to the advertising', timeout=45_000)
    expect(page.get_by_test_id('ads-auth-link')).to_have_count(0)
    expect(page.get_by_test_id('ads-authorized-dialog')).to_have_count(0)


def test_a_browser_that_cannot_open_says_only_that(
    authenticated_page, api_client, service
):
    page = authenticated_page
    store = _store(api_client, 'renew-noopen', browser_backend='fakestart')
    _open_panel(page, store)
    _mint(page, store)

    page.get_by_test_id('ads-open-browser').click()

    status = page.get_by_test_id('ads-tab-status')
    expect(status).to_have_text('Could not open the browser', timeout=60_000)
    expect(page.get_by_test_id('ads-open-browser')).to_have_text('Try again')
    expect(page.get_by_test_id('ads-auth-url')).to_be_visible()


def test_an_ad_task_on_an_ending_store_carries_the_note(
    authenticated_page, api_client, service
):
    page = authenticated_page
    store = _store(api_client, 'renew-task')
    _open_panel(page, store)
    service.set_life(store['id'], days_left=20)
    _open_panel(page, store)
    task = e2e_helpers.create_task(
        api_client, 'weekly ads check', store_id=store['id']
    )
    # What the agent's ads tool sends when the task starts ad work.
    api_client.post(
        f'{e2e_helpers.BASE_URL}/api/ads/call',
        json={'path': '/facts/rollup', 'task_id': task['id']},
        timeout=60,
    )

    page.goto(f'{e2e_helpers.BASE_URL}/stores/{store["id"]}/tasks/{task["id"]}')
    note = page.get_by_test_id('ads-auth-task-note')
    expect(note).to_contain_text('expires in 20 days', timeout=30_000)
    page.get_by_test_id('ads-auth-task-note-renew').click()
    expect(page.get_by_test_id('ads-auth-link')).to_be_visible(timeout=30_000)
