"""E2E: an agent's heredoc runs on the browser runtime this release ships.

The agent only ever sees ``browser-use``, the per-store wrapper. Behind it
are the server's CDP mux proxy and browser-harness, and two of
browser-harness's rules reach the agent through the wrapper:

* every tab has an owner, and the agent's own session id is not a stable
  one (it changes when Claude Code resumes a task), so the wrapper pins
  the owner to the task's session;
* a session that moves to another CDP endpoint is refused, so a session
  with no task has to keep one client id from call to call.

No model: the plumbing is what must not regress, so each test drives the
real wrapper the way an agent's tool call does — a heredoc on stdin —
against a real Chrome store behind the real mux proxy. Each task id is a
real PENDING task (``defer_start``), because the server's orphan reaper
kills the daemon of any id that is not an active task.

Run:
    pytest tests/e2e/test_wrapper_runtime_mock.py --e2e -v
"""

import concurrent.futures
import http.server
import logging
import os
from pathlib import Path
import shutil
import signal
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from app.browser.downloads import store_downloads_dir
from app.config import BH_RUNTIME_DIR, VIBE_SELLER_DIR
from tests.e2e.e2e_helpers import BASE_URL, create_store, run_tag
from tests.e2e.wrapper_call import daemon_pid, run_wrapper, wrapper_result

logger = logging.getLogger(__name__)
pytestmark = [pytest.mark.e2e]

BIN_DIR = VIBE_SELLER_DIR / 'bin'

_PAGES = {
    '/alpha': ('Alpha Page', 'TOKEN_ALPHA'),
    '/beta': ('Beta Page', 'TOKEN_BETA'),
    '/gamma': ('Gamma Page', 'TOKEN_GAMMA'),
}

_UPLOAD_PAGE = (
    '<!DOCTYPE html><html><head><title>Upload</title></head><body>'
    '<input type="file" id="f" onchange="document.title='
    "'UPLOADED:'+this.files[0].name\"></body></html>"
)


_REPORT = (
    'sku,qty\n' + ''.join(f'widget-{i:03d},{i}\n' for i in range(300))
).encode()


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split('?')[0]
        query = parse_qs(urlsplit(self.path).query)
        name = (query.get('name') or ['report.csv'])[0]
        disposition = ''
        if path == '/data':
            body, ctype = b'{"ok": 1}', 'application/json'
        elif path == '/downloads':
            body = (
                '<!DOCTYPE html><html><head><title>Downloads</title></head>'
                f'<body><a id="dl" href="/report?name={name}">get</a>'
                '</body></html>'
            ).encode()
            ctype = 'text/html'
        elif path == '/report':
            body, ctype = _REPORT, 'text/csv'
            disposition = f'attachment; filename="{name}"'
        elif path == '/upload':
            body, ctype = _UPLOAD_PAGE.encode(), 'text/html'
        elif path in _PAGES:
            title, token = _PAGES[path]
            body = (
                f'<!DOCTYPE html><html><head><title>{title}</title></head>'
                f'<body><h1>{title}</h1><p id="tok">{token}</p></body></html>'
            ).encode()
            ctype = 'text/html'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        if disposition:
            self.send_header('Content-Disposition', disposition)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture(scope='module')
def test_site():
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{server.server_address[1]}'
    server.shutdown()
    server.server_close()


def _make_store(api_client, label: str):
    slug = f'rt-{label}-{run_tag()}'
    store = create_store(api_client, slug, browser_backend='chrome')
    resp = api_client.post(
        f'{BASE_URL}/api/stores/{store["id"]}/browser/start', timeout=180
    )
    if resp.status_code >= 300:
        api_client.delete(f'{BASE_URL}/api/stores/{store["id"]}', timeout=60)
        pytest.fail(f'browser/start failed: {resp.status_code} {resp.text}')
    wrapper = BIN_DIR / slug / 'browser-use'
    assert wrapper.is_file(), f'wrapper not generated at {wrapper}'
    return {'id': store['id'], 'slug': slug, 'wrapper': wrapper}


def _drop_store(api_client, store) -> None:
    # A session with no task is never reaped, so its daemon is stopped here.
    for session in (store['slug'], f'{store["slug"]}-aux'):
        try:
            os.kill(daemon_pid(BH_RUNTIME_DIR, session), signal.SIGTERM)
        except (OSError, ValueError, KeyError):
            pass
    try:
        api_client.delete(f'{BASE_URL}/api/stores/{store["id"]}', timeout=60)
    except Exception:
        logger.warning('could not delete e2e store %s', store['id'])


@pytest.fixture(scope='module')
def stores(api_client):
    """Two Chrome stores, each with its own browser, proxy and wrapper."""
    made = []
    try:
        made.append(_make_store(api_client, 'a'))
        made.append(_make_store(api_client, 'b'))
        yield made
    finally:
        for store in made:
            _drop_store(api_client, store)


@pytest.fixture
def live_task_id(api_client):
    """Factory: the id of a real, ACTIVE (PENDING) task on a store."""
    created: list[str] = []

    def make(store) -> str:
        resp = api_client.post(
            f'{BASE_URL}/api/tasks',
            json={
                'title': 'wrapper runtime probe',
                'store_id': store['id'],
                'defer_start': True,
            },
        )
        resp.raise_for_status()
        created.append(resp.json()['id'])
        return created[-1]

    yield make
    for task_id in created:
        try:
            api_client.delete(f'{BASE_URL}/api/tasks/{task_id}', timeout=60)
        except Exception:
            logger.warning('could not delete probe task %s', task_id)


_TOKEN_JS = 'document.getElementById("tok").textContent'


def test_the_forms_the_skill_teaches_run(stores, test_site, live_task_id):
    """The helpers and calling pattern of the browser-harness skill work."""
    sample = Path(tempfile.mkdtemp()) / 'sample.txt'
    sample.write_text('hello', encoding='utf-8')
    store = stores[0]
    code = f"""
import json, time
new_tab("{test_site}/alpha")
activate_tab(current_tab())
wait_for_load()
idle_started = time.time()
idle = wait_for_network_idle()
idle_seconds = round(time.time() - idle_started, 1)
shown = {{'info': page_info(), 'token': js('{_TOKEN_JS}'),
         'tabs': [t['url'] for t in list_tabs()]}}
body = http_get("{test_site}/data")
new_tab("{test_site}/upload")
wait_for_load()
upload_file("input[type=file]", {str(sample)!r})
time.sleep(0.5)
print('RESULT ' + json.dumps({{
    'title': shown['info']['title'], 'token': shown['token'],
    'tabs': shown['tabs'], 'idle': idle, 'idle_seconds': idle_seconds,
    'body_type': type(body).__name__,
    'uploaded': page_info()['title'],
}}))
"""
    task = live_task_id(store)
    got = wrapper_result(*run_wrapper(store['wrapper'], code, task_id=task))
    assert got['title'] == 'Alpha Page'
    assert got['token'] == 'TOKEN_ALPHA'
    assert got['tabs'] == [f'{test_site}/alpha']
    assert got['idle'] is True
    assert got['idle_seconds'] < 5
    assert got['body_type'] == 'str'
    assert got['uploaded'] == 'UPLOADED:sample.txt'


def _wait_for_file(path: Path, timeout: float = 30.0) -> bytes:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            return path.read_bytes()
        time.sleep(0.25)
    raise AssertionError(f'{path} never appeared')


def test_a_download_lands_in_the_stores_download_dir(
    stores, test_site, live_task_id
):
    """A file an agent's click downloads is kept in the store's dir.

    The second download comes after the agent itself points the browser
    at another directory: the mux rewrites that to the store's dir, so a
    script cannot send a download somewhere the server does not look.
    """
    store = stores[0]
    downloads = Path(store_downloads_dir(store['slug']))
    tag = run_tag()
    names = [f'plain-{tag}.csv', f'redirected-{tag}.csv']
    elsewhere = Path(tempfile.mkdtemp())
    code = f"""
import time
new_tab("{test_site}/downloads?name={names[0]}")
wait_for_load()
js('document.getElementById("dl").click()')
time.sleep(2)
cdp("Browser.setDownloadBehavior", behavior="allow",
    downloadPath={str(elsewhere)!r})
new_tab("{test_site}/downloads?name={names[1]}")
wait_for_load()
js('document.getElementById("dl").click()')
time.sleep(2)
print('RESULT {{}}')
"""
    try:
        wrapper_result(
            *run_wrapper(store['wrapper'], code, task_id=live_task_id(store))
        )
        for name in names:
            assert _wait_for_file(downloads / name) == _REPORT
        assert list(elsewhere.iterdir()) == []
        assert list(downloads.glob(f'*{tag}*.crdownload')) == []
    finally:
        for name in names:
            (downloads / name).unlink(missing_ok=True)
        shutil.rmtree(elsewhere, ignore_errors=True)


def test_a_resumed_session_keeps_its_tabs(stores, test_site, live_task_id):
    """The same task, resumed under a different session id, still owns them.

    Claude Code gives a resumed run a new session id. Left to its default,
    browser-harness would name that id the tab owner and refuse the tabs the
    task opened before (``tab-taken``).
    """
    store = stores[0]
    task = live_task_id(store)
    opened = wrapper_result(
        *run_wrapper(
            store['wrapper'],
            f"""
import json
new_tab("{test_site}/beta")
wait_for_load()
print('RESULT ' + json.dumps({{'token': js('{_TOKEN_JS}')}}))
""",
            task_id=task,
            session_id='session-before-resume',
        )
    )
    assert opened['token'] == 'TOKEN_BETA'

    resumed = wrapper_result(
        *run_wrapper(
            store['wrapper'],
            f"""
import json
print('RESULT ' + json.dumps({{
    'token': js('{_TOKEN_JS}'),
    'owners': [t.get('owner') for t in list_tabs()],
}}))
""",
            task_id=task,
            session_id='session-after-resume',
        )
    )
    assert resumed['token'] == 'TOKEN_BETA'
    assert resumed['owners'] == ['you']


def _session_files(store, task_id: str) -> list[str]:
    stem = f'bu-{store["slug"]}-{task_id[:8]}'
    return sorted(p.name for p in BH_RUNTIME_DIR.glob(f'{stem}.*'))


def test_a_finished_task_leaves_no_session_files(
    api_client, stores, test_site, live_task_id
):
    store = stores[0]
    task = live_task_id(store)
    rc, _, err = run_wrapper(
        store['wrapper'], f'new_tab("{test_site}/alpha")', task_id=task
    )
    assert rc == 0, err
    assert f'bu-{store["slug"]}-{task[:8]}.owners.json' in _session_files(
        store, task
    )

    resp = api_client.post(
        f'{BASE_URL}/api/tasks/{task}/agent/stop', timeout=60
    )
    assert resp.status_code == 200, resp.text
    deadline = time.monotonic() + 30
    while _session_files(store, task) and time.monotonic() < deadline:
        time.sleep(0.5)
    assert _session_files(store, task) == []


def test_a_session_without_a_task_can_be_driven_twice(stores, test_site):
    """No task id, so the store's own session: call it more than once.

    The client id used to be random per call; a session that sees a second
    CDP endpoint is refused (``cdp-mismatch``), which broke every manual
    session after its first call.
    """
    store = stores[0]
    code = f"""
import json
new_tab("{test_site}/gamma")
wait_for_load()
print('RESULT ' + json.dumps({{'token': js('{_TOKEN_JS}')}}))
"""
    for _ in range(2):
        assert (
            wrapper_result(*run_wrapper(store['wrapper'], code))['token']
            == 'TOKEN_GAMMA'
        )


def test_one_store_keeps_several_tabs_apart(stores, test_site, live_task_id):
    """A task's several windows: each read comes from the tab it switched to."""
    store = stores[0]
    task = live_task_id(store)
    got = wrapper_result(
        *run_wrapper(
            store['wrapper'],
            f"""
import json
ids = {{}}
for name in ('alpha', 'beta', 'gamma'):
    ids[name] = new_tab("{test_site}/" + name)
    wait_for_load()
read = {{}}
for name in ('gamma', 'alpha', 'beta'):
    switch_tab(ids[name])
    read[name] = js('{_TOKEN_JS}')
print('RESULT ' + json.dumps({{
    'read': read,
    'owners': sorted(t.get('owner') for t in list_tabs()),
}}))
""",
            task_id=task,
        )
    )
    assert got['read'] == {
        'alpha': 'TOKEN_ALPHA',
        'beta': 'TOKEN_BETA',
        'gamma': 'TOKEN_GAMMA',
    }
    assert got['owners'] == ['you'] * 3


def test_two_tasks_on_the_aux_browser_keep_their_own_tabs(
    stores, test_site, live_task_id
):
    """Both use the store's one aux session; each stays on its own page."""
    store = stores[0]
    aux = ('--session', f'{store["slug"]}-aux')
    first, second = live_task_id(store), live_task_id(store)
    for task, page in ((first, 'alpha'), (second, 'beta')):
        rc, _, err = run_wrapper(
            store['wrapper'],
            f'new_tab("{test_site}/{page}")\nwait_for_load()',
            *aux,
            task_id=task,
        )
        assert rc == 0, err
    read = f"""
import json
print('RESULT ' + json.dumps({{'token': js('{_TOKEN_JS}')}}))
"""
    got = [
        wrapper_result(
            *run_wrapper(store['wrapper'], read, *aux, task_id=task)
        )['token']
        for task in (first, second)
    ]
    assert got == ['TOKEN_ALPHA', 'TOKEN_BETA']


def test_two_stores_side_by_side_see_only_their_own_tabs(
    stores, test_site, live_task_id
):
    """Two stores at once, each on its own browser and proxy."""

    def drive(store, page):
        task = live_task_id(store)
        return wrapper_result(
            *run_wrapper(
                store['wrapper'],
                f"""
import json
new_tab("{test_site}/{page}")
wait_for_load()
print('RESULT ' + json.dumps({{
    'token': js('{_TOKEN_JS}'),
    'urls': [t['url'] for t in list_tabs()],
}}))
""",
                task_id=task,
            )
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(drive, stores[0], 'alpha')
        second = pool.submit(drive, stores[1], 'beta')
        a, b = first.result(timeout=200), second.result(timeout=200)

    assert a == {'token': 'TOKEN_ALPHA', 'urls': [f'{test_site}/alpha']}
    assert b == {'token': 'TOKEN_BETA', 'urls': [f'{test_site}/beta']}


def test_the_wrapper_refuses_install_management_and_explains_old_forms(
    stores,
):
    wrapper = stores[0]['wrapper']
    for args in (['auth', 'login'], ['--update'], ['feedback', 'x']):
        rc, out, err = run_wrapper(wrapper, '', *args)
        assert rc == 1, (args, rc, err)
        assert 'ARGS:' not in out

    rc, _, err = run_wrapper(wrapper, '', 'open', 'https://example.com')
    assert rc == 1
    assert "browser-use <<'PY'" in err
    assert 'Forms from older versions' in err
