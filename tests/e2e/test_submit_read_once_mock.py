"""E2E: a submitted form is read back as its result, so it is never sent twice.

Observed in CI: an agent clicked a form's Select button, called
``wait_for_load()`` and read the page. The harness's own
``wait_for_load()`` returns as soon as ``readyState`` is ``complete`` —
which the OLD page still is while the POST is in flight — so the read
showed the form again. The agent concluded the click was lost and
clicked again: the shipping option was submitted twice.

Every wrapper now loads Vibe Seller's helpers
(``app/browser/bh_agent_helpers.py`` via ``BH_AGENT_WORKSPACE``), whose
``wait_for_load()`` waits for the page a click opened. This drives the
real browser-harness CLI against a real Chromium and the fake back
office, the way an agent's heredoc does, and asserts on the server's
access log (one POST per submit) and on what the read returned:

* a click that submits a form — read back as the result page;
* ``press_key('Enter')`` in the form — the same;
* a click that changes nothing outside the page — returns promptly;
* a click whose response is a download — returns when the download
  starts, not at the timeout.

No model, no Vibe Seller server: the mock-CLI CI job runs it.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

import httpx
import pytest

from app.browser.wrapper_files import ensure_agent_helpers
from tests.e2e.fake_seller_shipping import FakeSellerShipping
from tests.e2e.own_server import pick_free_port

pytestmark = [pytest.mark.e2e]

#: The click-and-read pattern the browser-harness skill teaches.
_READ_AFTER = """
import time
def at(sel):
    return js("var r=document.querySelector('%s').getBoundingClientRect();"
              " return {x:r.x+r.width/2,y:r.y+r.height/2}" % sel)
tid = new_tab(URL); wait_for_load(); activate_tab(tid)
started = time.time()
ACTION
loaded = wait_for_load()
info = page_info()
print('RESULT ' + json.dumps({'loaded': loaded,
    'seconds': round(time.time() - started, 2),
    'url': info['url'], 'title': info['title']}))
"""


class _Downloads(BaseHTTPRequestHandler):
    """A page whose link answers a CSV attachment (a report export)."""

    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802 — http.server's handler name
        if self.path.startswith('/report.csv'):
            body = b'a,b\n1,2\n'
            self.send_response(200)
            self.send_header('Content-Type', 'text/csv')
            self.send_header(
                'Content-Disposition', 'attachment; filename="report.csv"'
            )
        else:
            body = b'<a id="dl" href="/report.csv">Download report</a>'
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope='module')
def shop():
    fake = FakeSellerShipping().start()
    yield fake
    fake.stop()


@pytest.fixture(scope='module')
def downloads():
    server = ThreadingHTTPServer(('127.0.0.1', 0), _Downloads)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f'http://127.0.0.1:{server.server_port}'
    server.shutdown()


@pytest.fixture(scope='module')
def chromium(browser_type, tmp_path_factory):
    """A headless Chromium with a CDP endpoint, as the proxy exposes one.

    The binary comes from pytest-playwright's session ``browser_type``:
    starting a second sync Playwright here fails on any xdist worker
    where a UI test already started the session's (it runs an asyncio
    loop the sync API refuses to nest in).
    """
    binary = browser_type.executable_path
    port = pick_free_port()
    profile = tmp_path_factory.mktemp('submit-read-profile')
    proc = subprocess.Popen(
        [
            binary,
            '--headless=new',
            '--no-sandbox',
            f'--remote-debugging-port={port}',
            f'--user-data-dir={profile}',
            'about:blank',
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.time() + 30
        while True:
            try:
                # Direct: a shell's proxy answers 502, not a refused
                # connection, while Chromium is still starting.
                info = httpx.get(
                    f'http://127.0.0.1:{port}/json/version',
                    timeout=2,
                    trust_env=False,
                )
                yield info.json()['webSocketDebuggerUrl']
                break
            except httpx.HTTPError:
                if time.time() > deadline:
                    raise
                time.sleep(0.2)
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.fixture(scope='module')
def harness(chromium, tmp_path_factory):
    """Run one heredoc through the real browser-harness CLI, with the
    environment a Vibe Seller wrapper gives it."""
    state = tmp_path_factory.mktemp('submit-read-harness')
    workspace = ensure_agent_helpers().parent
    cli = shutil.which('browser-harness', path=str(Path(sys.executable).parent))
    assert cli, 'browser-harness CLI not installed next to this Python'
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.lower().endswith('_proxy')
    }
    env.update(
        BU_NAME='submit-read',
        BU_CDP_WS=chromium,
        BH_HOME=str(state / 'home'),
        BH_RUNTIME_DIR=str(state / 'run'),
        BH_TMP_DIR=str(state / 'tmp'),
        BH_TAB_MARKER='0',
        BH_AGENT_WORKSPACE=str(workspace),
    )

    def run(url: str, action: str) -> dict:
        code = f'import json\nURL = {url!r}\n' + _READ_AFTER.replace(
            'ACTION', action
        )
        done = subprocess.run(
            [cli],
            input=code,
            env=env,
            capture_output=True,
            text=True,
            encoding='utf-8',
            timeout=120,
            check=False,
        )
        lines = [
            line
            for line in done.stdout.splitlines()
            if line.startswith('RESULT ')
        ]
        assert lines, (
            done.returncode,
            done.stdout[-2000:],
            done.stderr[-2000:],
        )
        return json.loads(lines[-1].removeprefix('RESULT '))

    yield run
    pid_file = state / 'run' / 'bu-submit-read.pid'
    if pid_file.exists():
        try:
            os.kill(int(pid_file.read_text(encoding='utf-8').strip()), 15)
        except (OSError, ValueError):
            pass


def _posts(shop) -> int:
    return len([e for e in shop.access_log if e['method'] == 'POST'])


def test_a_submit_click_reads_back_as_its_result(shop, harness):
    before = _posts(shop)
    out = harness(
        f'{shop.base_url}/orders/ORD-1001/shipping',
        "b = at('#select-standard'); click_at_xy(b['x'], b['y'])",
    )
    assert out['title'] == 'Shipping confirmed', out
    assert out['url'].endswith('/orders/ORD-1001/shipping/select'), out
    assert _posts(shop) - before == 1


def test_enter_in_the_form_reads_back_as_its_result(shop, harness):
    before = _posts(shop)
    out = harness(
        f'{shop.base_url}/orders/ORD-1001/shipping',
        'js("document.getElementById(\'select-express\').focus()"); '
        "press_key('Enter')",
    )
    assert out['title'] == 'Shipping confirmed', out
    assert _posts(shop) - before == 1


def test_a_click_that_stays_on_the_page_returns_promptly(shop, harness):
    before = _posts(shop)
    out = harness(
        f'{shop.base_url}/orders/ORD-1001/shipping',
        "b = at('h1'); click_at_xy(b['x'], b['y'])",
    )
    assert out['loaded'] is True, out
    assert out['title'] == 'Order ORD-1001 shipping', out
    assert out['seconds'] < 3, out
    assert _posts(shop) == before


def test_a_download_click_returns_when_the_download_starts(downloads, harness):
    out = harness(f'{downloads}/', "b = at('#dl'); click_at_xy(b['x'], b['y'])")
    assert out['loaded'] is True, out
    assert out['seconds'] < 5, out
