"""E2E (mock CLI): a store's Amazon Ads authorization stops working.

Runs in the e2e-mock-cli job — the mock CLI answers every task, so no
model credits. The server and the ads-service stand-in are this
module's own (``fake_ads_store_service`` steers each store's grant).

The ad task makes one live read through the real in-task tool
(``[[MOCK_ADS_CALL]]``) and reports what came back:

* revoked on Amazon's side mid-way: task 1's read finds it — typed for
  the agent, the store leaves the API at once, the task page shows the
  re-authorize note; task 2 on the store is not offered the API tool,
  and no call reaches the service; re-authorized, task 3 reads again;
* found by the service's own check first: the next task's first read is
  refused the same typed way, and the store flips here at once;
* revoked in Settings: the next task is not offered the API tool;
  revoked in Settings while a task runs: its next read is answered typed
  and the task page says the authorization was removed;
* a lapsed store a person no longer wants on the API is unbound from its
  Settings row, and leaves the bar at the top of the app.

Every value is invented.
"""

from __future__ import annotations

import os
from pathlib import Path
import time

import httpx
from playwright.sync_api import Page, expect
import pytest

from tests.e2e import e2e_helpers
from tests.e2e.e2e_helpers import create_store, create_task, login_client
from tests.e2e.fake_ads_store_service import FakeAdsStores
from tests.e2e.own_server import owned_agent_stack, pick_free_port

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the grant-lapse mock e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

ADS_CALL = '[[MOCK_ADS_CALL]]'
TERMINAL_S = 120

SERVICE: FakeAdsStores | None = None


@pytest.fixture(scope='module')
def lapse_server():
    global SERVICE
    SERVICE = FakeAdsStores(pick_free_port())
    SERVICE.start()
    try:
        with owned_agent_stack(
            env={
                'MOCK_CLI': MOCK_CLI,
                'VIBE_ADS_SERVICE_URL': SERVICE.url,
                'VIBE_SKIP_FRONTEND_BUILD': '1',
            },
        ) as server:
            yield server
    finally:
        SERVICE.stop()


@pytest.fixture
def api(lapse_server):
    client = httpx.Client(timeout=60)
    login_client(client, lapse_server.base_url)
    yield client
    client.close()


def _url(server, path: str) -> str:
    return server.base_url.rstrip('/') + path


def _sync(api: httpx.Client, server) -> dict:
    """The Settings panel's store sync: each store's state, as recorded."""
    response = api.post(_url(server, '/api/ads/stores/sync'), json={})
    response.raise_for_status()
    return response.json()['auth']


def _authorized_store(api: httpx.Client, server, prefix: str) -> dict:
    """A store whose ads are authorized, as this side has read it."""
    store = create_store(api, f'{prefix}-{pick_free_port()}')
    _sync(api, server)
    SERVICE.set_life(store['id'], days_left=300)
    assert _sync(api, server)[store['id']]['state'] == 'ok'
    return store


def _needs_renewal(api: httpx.Client, server, store_id: str) -> str | None:
    """The state the top bar reads, with no call to the service."""
    items = api.get(_url(server, '/api/ads/attention')).json()['items']
    return {i['store_id']: i['state'] for i in items}.get(store_id)


def _ad_task(
    api: httpx.Client,
    server,
    store_id: str,
    title: str,
    marker: str = ADS_CALL,
) -> str:
    """Run one ad task to its end; its result is what the read gave."""
    task = create_task(
        api,
        title,
        store_id=store_id,
        description=marker,
        plan_mode=False,
    )
    _finished(api, server, task['id'])
    return task['id']


def _finished(api: httpx.Client, server, task_id: str) -> None:
    deadline = time.time() + TERMINAL_S
    while time.time() < deadline:
        data = api.get(_url(server, f'/api/tasks/{task_id}')).json()
        if data['status'] in ('completed', 'failed'):
            break
        time.sleep(1)
    assert data['status'] == 'completed', data


def _wait_for_file(path: Path, timeout: float = 60) -> None:
    deadline = time.time() + timeout
    while not path.exists():
        assert time.time() < deadline, f'{path} never appeared'
        time.sleep(0.2)


def _result(api: httpx.Client, server, task_id: str) -> str:
    rows = [
        str(m.get('content') or '')
        for m in api.get(_url(server, f'/api/tasks/{task_id}/messages')).json()
        if m.get('role') == 'result'
    ]
    assert rows, f'no result for {task_id}'
    return rows[-1]


def _live_calls(store_id: str) -> int:
    return len([c for c in SERVICE.api_calls_for(store_id) if 'live' in c[1]])


class TestRevokedOnAmazon:
    def test_task_one_finds_it_task_two_skips_the_api_task_three_returns(
        self, lapse_server, api, authenticated_page: Page
    ):
        store = _authorized_store(api, lapse_server, 'acme-lapse')
        sid = store['id']
        SERVICE.revoke_on_amazon(sid)

        # Task 1: its read is the one that finds the revocation.
        first = _ad_task(api, lapse_server, sid, 'check the campaigns')
        said = _result(api, lapse_server, first)
        assert 'ads_api_unavailable' in said, said
        assert '502' not in said, said
        # Recorded at once, from the refusal itself: no re-read needed.
        assert _needs_renewal(api, lapse_server, sid) == 'revoked'
        page = authenticated_page
        page.goto(_url(lapse_server, f'/stores/{sid}/tasks/{first}'))
        note = page.get_by_test_id('ads-auth-task-note')
        expect(note).to_be_visible(timeout=30_000)
        expect(note).to_have_attribute('data-state', 'revoked')
        expect(note).to_contain_text(
            "This store's Amazon Ads API authorization is no longer valid. "
            'Please re-authorize.'
        )
        expect(page.get_by_test_id('ads-auth-task-note-renew')).to_be_visible()

        # Task 2: not offered the API; nothing reaches the service.
        calls = _live_calls(sid)
        second = _ad_task(api, lapse_server, sid, 'check the campaigns again')
        said = _result(api, lapse_server, second)
        assert 'not available in this task' in said, said
        assert _live_calls(sid) == calls

        # Re-authorized: task 3 reads through the API again.
        SERVICE.reauthorize(sid)
        assert _sync(api, lapse_server)[sid]['state'] == 'ok'
        assert _needs_renewal(api, lapse_server, sid) is None
        third = _ad_task(
            api, lapse_server, sid, 'check the campaigns once more'
        )
        said = _result(api, lapse_server, third)
        assert 'A1234567' in said, said


class TestFoundByTheServiceFirst:
    def test_the_first_read_flips_it(self, lapse_server, api):
        store = _authorized_store(api, lapse_server, 'acme-check')
        sid = store['id']
        SERVICE.revoke_on_amazon(sid)
        SERVICE.check_grants()
        # Nothing here knows yet: the stores were not read since.
        assert _needs_renewal(api, lapse_server, sid) is None

        task = _ad_task(api, lapse_server, sid, 'check the campaigns')

        said = _result(api, lapse_server, task)
        assert 'ads_api_unavailable' in said, said
        assert _needs_renewal(api, lapse_server, sid) == 'revoked'


class TestRevokedInSettings:
    def test_the_next_task_skips_the_api(self, lapse_server, api):
        store = _authorized_store(api, lapse_server, 'acme-unbind')
        sid = store['id']
        api.post(
            _url(lapse_server, f'/api/ads/stores/{sid}/unbind'), json={}
        ).raise_for_status()

        calls = _live_calls(sid)
        task = _ad_task(api, lapse_server, sid, 'check the campaigns')
        said = _result(api, lapse_server, task)
        assert 'not available in this task' in said, said
        assert _live_calls(sid) == calls
        assert e2e_helpers.BASE_URL == lapse_server.base_url

    def test_a_task_running_when_it_is_revoked_is_told_and_noted(
        self, lapse_server, api, authenticated_page: Page, tmp_path
    ):
        store = _authorized_store(api, lapse_server, 'acme-midrun')
        sid = store['id']
        go = tmp_path / 'go'
        task = create_task(
            api,
            'check the campaigns',
            store_id=sid,
            description=f'[[MOCK_ADS_CALL_AFTER:{go}]]',
            plan_mode=False,
        )
        # Launched with the API offered; revoked before its read.
        _wait_for_file(Path(f'{go}.ready'))
        api.post(
            _url(lapse_server, f'/api/ads/stores/{sid}/unbind'), json={}
        ).raise_for_status()
        calls = _live_calls(sid)
        go.write_text('go', encoding='utf-8')
        _finished(api, lapse_server, task['id'])

        said = _result(api, lapse_server, task['id'])
        assert 'ads_api_unavailable' in said, said
        assert 'not_authorized' in said, said
        assert 'Authorize it in Settings' not in said, said
        assert _live_calls(sid) == calls
        page = authenticated_page
        page.goto(_url(lapse_server, f'/stores/{sid}/tasks/{task["id"]}'))
        note = page.get_by_test_id('ads-auth-task-note')
        expect(note).to_be_visible(timeout=30_000)
        expect(note).to_have_attribute('data-state', 'removed')
        expect(note).to_contain_text(
            "This store's Amazon Ads API authorization was removed, so its "
            'ads now go through the browser.'
        )


class TestUnbindALapsedStore:
    def test_lapsed_then_unbound_leaves_the_bar(
        self, lapse_server, api, authenticated_page: Page
    ):
        # Only this test's store on the bar: any other one a test left
        # lapsed is let go first.
        for item in api.get(_url(lapse_server, '/api/ads/attention')).json()[
            'items'
        ]:
            api.post(
                _url(
                    lapse_server, f'/api/ads/stores/{item["store_id"]}/unbind'
                ),
                json={},
            ).raise_for_status()
        store = _authorized_store(api, lapse_server, 'acme-letgo')
        sid = store['id']
        SERVICE.revoke_on_amazon(sid)
        SERVICE.check_grants()
        assert _sync(api, lapse_server)[sid]['state'] == 'revoked'
        assert _needs_renewal(api, lapse_server, sid) == 'revoked'
        page = authenticated_page
        home = page.context.new_page()
        home.goto(_url(lapse_server, '/'))
        expect(home.get_by_test_id('ads-renewal-banner')).to_contain_text(
            store['name'], timeout=30_000
        )

        # Its Settings row offers both: re-authorize, or let it go.
        page.goto(_url(lapse_server, '/settings/integrations'))
        expect(page.get_by_test_id(f'ads-authorize-{sid}')).to_be_visible(
            timeout=30_000
        )
        page.get_by_test_id(f'ads-unbind-{sid}').click()
        page.get_by_test_id('ads-unbind-confirm-button').click()
        expect(page.get_by_test_id(f'ads-unbind-{sid}')).to_have_count(
            0, timeout=30_000
        )

        assert _needs_renewal(api, lapse_server, sid) is None
        # The bar another tab shows hears it and lets the store go.
        expect(home.get_by_test_id('ads-renewal-banner')).to_have_count(
            0, timeout=30_000
        )
