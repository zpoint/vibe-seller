"""E2E (mock CLI): the ads consent tab is the one in front of the store's
browser, however the browser is being used.

The consent link opens in the store's own browser (app/ads_consent_tab.py),
which tasks of the store drive too. What the person must see is the
consent page, in front, in these cases:

* the store's browser was not running: it starts with the consent tab;
* a task used the browser and was stopped: the consent tab comes up in
  front of the task's pages;
* a task is driving the browser right now, the way the browser skill has
  an agent move (a new tab per page, then ``activate_tab``): the consent
  tab stays in front while the task keeps working, and the task is not
  disturbed.

Which tab is in front is read from the browser itself — the store
Chrome's own DevTools port lists its pages most recently activated
first — not from the server's word. Runs a real Chrome store window; the ads
service is a local stand-in.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time

import httpx
import pytest
from websockets.sync.client import connect

from tests.e2e import e2e_helpers
from tests.e2e.e2e_helpers import create_store, create_task, login_client
from tests.e2e.fake_ads_store_service import FakeAdsStores
from tests.e2e.own_server import owned_agent_stack, pick_free_port

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the consent tab e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

SERVICE: FakeAdsStores | None = None


@pytest.fixture(scope='module')
def server(tmp_path_factory):
    global SERVICE
    SERVICE = FakeAdsStores(pick_free_port())
    SERVICE.start()
    try:
        with owned_agent_stack(
            tmp_path_factory,
            'ads-consent-tab',
            env={
                'MOCK_CLI': MOCK_CLI,
                'VIBE_ADS_SERVICE_URL': SERVICE.url,
                'VIBE_SKIP_FRONTEND_BUILD': '1',
            },
        ) as srv:
            yield srv
    finally:
        SERVICE.stop()


@pytest.fixture
def api(server):
    client = httpx.Client(timeout=120)
    login_client(client, server.base_url)
    client.patch(
        f'{server.base_url}/api/auth/me/profile',
        json={'plan_mode_default': False},
    ).raise_for_status()
    yield client
    client.close()


def _cdp_port(server, store_id: str) -> int | None:
    db = sqlite3.connect(server.home / 'data' / 'vibe_seller.db')
    try:
        row = db.execute(
            'SELECT cdp_port FROM browser_sessions WHERE store_id = ?',
            (store_id,),
        ).fetchone()
    finally:
        db.close()
    return row[0] if row and row[0] else None


def _pages(port: int) -> list[dict]:
    with httpx.Client(trust_env=False, timeout=10) as c:
        return [
            t
            for t in c.get(f'http://127.0.0.1:{port}/json').json()
            if t.get('type') == 'page'
        ]


def _front(port: int) -> str:
    """The URL of the tab the window shows.

    DevTools lists a browser's pages most recently created or activated
    first; a navigation does not move a page. So once the task's one tab
    exists, only an activation can put it above the consent tab. Page
    visibility cannot say it here: Playwright emulates focus for every
    page of the Chrome it launches, so each one reports ``visible``.
    """
    pages = _pages(port)
    return pages[0].get('url', '') if pages else ''


def _until(fn, what: str, timeout: float = 60, show=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if value := fn():
            return value
        time.sleep(0.5)
    seen = f' — {show()}' if show else ''
    raise AssertionError(f'timed out waiting for {what}{seen}')


def _windows(port: int) -> dict[str, int]:
    """targetId → the browser window it is in."""
    with httpx.Client(trust_env=False, timeout=10) as c:
        ws_url = c.get(f'http://127.0.0.1:{port}/json/version').json()[
            'webSocketDebuggerUrl'
        ]
    out = {}
    with connect(ws_url, open_timeout=10) as ws:
        for n, page in enumerate(_pages(port), start=1):
            ws.send(
                json.dumps({
                    'id': n,
                    'method': 'Browser.getWindowForTarget',
                    'params': {'targetId': page['id']},
                })
            )
            while True:
                msg = json.loads(ws.recv(timeout=10))
                if msg.get('id') == n:
                    out[page['id']] = (msg.get('result') or {}).get('windowId')
                    break
    return out


def _tabs(port: int) -> list[tuple[str, int | None]]:
    """Every page, most recently activated first, with its window."""
    windows = _windows(port)
    return [(p.get('url', '')[:60], windows.get(p['id'])) for p in _pages(port)]


def _store(api, base, prefix: str) -> dict:
    store = create_store(
        api, f'{prefix}-{pick_free_port()}', browser_backend='chrome'
    )
    r = api.get(f'{base}/api/ads/stores/{store["id"]}/auth-url')
    assert r.status_code == 200, r.text
    store['link'] = r.json()['url']
    return store


def _open(api, base, store_id: str) -> str:
    r = api.post(f'{base}/api/ads/stores/{store_id}/open-consent')
    assert r.status_code == 200, r.text
    return r.json()['status']


def _is_consent(url: str) -> bool:
    return url.startswith(SERVICE.url)


def _task_front(url: str) -> bool:
    return 'task page' in url


def _busy_task(api, store: dict, seconds: int) -> str:
    task = create_task(
        api,
        'Browse the store pages',
        store_id=store['id'],
        description=f'[[MOCK_BROWSE_LOOP:{seconds}]] look around',
        profile_id=e2e_helpers.DEFAULT_PROFILE_ID,
    )
    return task['id']


def _task(api, base, task_id: str) -> dict:
    t = api.get(f'{base}/api/tasks/{task_id}').json()
    return {
        k: (str(t.get(k)) or '')[:300] for k in ('status', 'result', 'error')
    }


def _status(api, base, task_id: str) -> str:
    return api.get(f'{base}/api/tasks/{task_id}').json()['status']


def test_a_browser_not_running_starts_with_the_consent_in_front(server, api):
    base = server.base_url
    store = _store(api, base, 'consent-cold')
    assert _cdp_port(server, store['id']) is None
    assert _open(api, base, store['id']) == 'opened'
    port = _until(lambda: _cdp_port(server, store['id']), 'the browser')
    _until(
        lambda: _is_consent(_front(port)),
        'consent in front',
        show=lambda: _tabs(port),
    )


def test_after_a_task_was_stopped_the_consent_comes_up_in_front(server, api):
    base = server.base_url
    store = _store(api, base, 'consent-stopped')
    task_id = _busy_task(api, store, 120)
    port = _until(lambda: _cdp_port(server, store['id']), 'the task browser')
    _until(
        lambda: _task_front(_front(port)),
        'the task page in front',
        show=lambda: (_task(api, base, task_id), _tabs(port)),
    )
    api.post(f'{base}/api/tasks/{task_id}/agent/stop').raise_for_status()
    _until(
        lambda: _status(api, base, task_id) in ('failed', 'cancelled'),
        'the task to stop',
    )

    assert _open(api, base, store['id']) == 'opened'
    _until(
        lambda: _is_consent(_front(port)),
        'consent in front',
        show=lambda: _tabs(port),
    )


def test_a_busy_task_does_not_take_the_front_from_the_consent(server, api):
    base = server.base_url
    store = _store(api, base, 'consent-busy')
    task_id = _busy_task(api, store, 30)
    port = _until(lambda: _cdp_port(server, store['id']), 'the task browser')
    _until(
        lambda: _task_front(_front(port)),
        'the task page in front',
        show=lambda: (_task(api, base, task_id), _tabs(port)),
    )

    assert _open(api, base, store['id']) == 'opened'
    _until(
        lambda: _is_consent(_front(port)),
        'consent in front',
        show=lambda: _tabs(port),
    )
    # The task keeps moving its tab to new pages and raising it
    # meanwhile: the consent stays in front.
    seen = []
    for _ in range(12):
        time.sleep(1)
        seen.append(_front(port))
    taken = [f for f in seen if not _is_consent(f)]
    assert not taken, f'the task took the front: {taken} — {_tabs(port)}'

    # The task was not disturbed: it finishes its pages.
    _until(
        lambda: _status(api, base, task_id) == 'completed',
        'the task to finish',
        timeout=120,
    )
    pages = [p.get('url', '') for p in _pages(port)]
    assert any(u.startswith(SERVICE.url) for u in pages), pages
    # ...having kept going the whole time (a page every two seconds).
    reached = re.findall(r'task page (\d+)<', ' '.join(pages))
    assert reached and max(map(int, reached)) >= 10, pages
