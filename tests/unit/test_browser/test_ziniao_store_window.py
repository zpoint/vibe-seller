"""A store's Ziniao window is really closed by stop(), and a start that
finds its old window still open recovers.

``stopBrowser`` is only a request: a Ziniao client that hit an internal
error answers it and leaves the store's window (its Chrome kernel)
running. Every later ``startBrowser`` for the store then finds the old
window, cannot take it over and answers ``statusCode -10000`` with no
message. The backend must confirm the store's own window is gone, close
exactly that window when it is not, and retry a start with a fresh
``requestId``.

End to end against a fake with the real client's shapes: a real HTTP
server speaks Ziniao's local API (``getBrowserList`` with each store's
numeric ``browserId``, ``startBrowser`` / ``stopBrowser`` answering an
integer ``statusCode``, ``-10000`` with ``err: {}``, no profile path),
and each store's "window" is a real process whose command line carries
only its profile directory, ``…/ziniaobrowser/userdata/chrome_<browserId>``
— no debugging-port flag. The start goes through the client check every
store start runs first (``ensure_ziniao_running``), which is where the
store's ``browserId`` is read. A sibling store's window, the client, a
client helper and the user's own Chrome run beside it and must survive.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import subprocess
import sys
import threading
from unittest import mock

import pytest

from app.browser import (
    ziniao as zmod,
    ziniao_store_window as window_mod,
    ziniao_utils,
)
from app.browser.base import BrowserSessionInfo
from app.browser.inject.errors import BrowserStartFailed
from app.browser.ziniao import ZiniaoBackend
from app.browser.ziniao_startup import ensure_ziniao_running

pytestmark = pytest.mark.unit

STORE = 'store-a-oauth'
SIBLING = 'store-b-oauth'
# A store configured by its plain numeric browserId.
NUMERIC = '43'
BROWSER_IDS = {STORE: 41, SIBLING: 42, NUMERIC: 43}
USER = {'company': 'acme', 'username': 'ops', 'password': 'pw'}
_SLEEPER = 'import time\nwhile True: time.sleep(1)'
_DEAF_SLEEPER = (
    'import signal, time\n'
    'signal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
    'while True: time.sleep(1)'
)


class FakeZiniao:
    """Ziniao's local HTTP API over real per-store window processes."""

    def __init__(self, profiles_root, cdp_port: int):
        self.root = profiles_root
        self.cdp_port = cdp_port
        self.windows: dict[str, subprocess.Popen] = {}
        # Stores whose stopBrowser is answered but does nothing — the
        # wedged client of the incident.
        self.wedged: set[str] = set()
        # getBrowserList refused (e.g. the client is mid-restart).
        self.list_fails = False
        self.requests: list[dict] = []
        # What a window does with SIGTERM (a kernel may ignore it).
        self.window_code = _SLEEPER
        self.spawned: list[subprocess.Popen] = []
        self._lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self):
                size = int(self.headers.get('Content-Length') or 0)
                data = json.loads(self.rfile.read(size) or b'{}')
                body = json.dumps(fake.handle(data)).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_POST = _answer

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def _store(data: dict) -> str:
        return str(data.get('browserId') or data.get('browserOauth'))

    def user_data_dir(self, store: str) -> str:
        return str(self.root / f'chrome_{BROWSER_IDS[store]}')

    def spawn(self, code: str, *args: str) -> subprocess.Popen:
        proc = subprocess.Popen([sys.executable, '-c', code, *args])
        self.spawned.append(proc)
        return proc

    def open_window(self, store: str) -> None:
        self.windows[store] = self.spawn(
            self.window_code, f'--user-data-dir={self.user_data_dir(store)}'
        )

    def alive(self, store: str) -> bool:
        proc = self.windows.get(store)
        return proc is not None and proc.poll() is None

    def _browser_list(self) -> list[dict]:
        return [
            {
                'browserId': BROWSER_IDS[s],
                'browserOauth': s,
                'browserName': 'placeholder',
                'browserIp': '',
                'isExpired': False,
                'platform_id': 0,
                'platform_name': 'placeholder',
                'siteId': 0,
            }
            for s in (STORE, SIBLING)
        ]

    def handle(self, data: dict) -> dict:
        with self._lock:
            self.requests.append(data)
            action = data.get('action')
            rid = data.get('requestId')
            if action == 'updateCore':
                return {'statusCode': 0, 'requestId': rid}
            if action == 'getBrowserList':
                if self.list_fails:
                    return {'statusCode': -10000, 'err': {}, 'requestId': rid}
                return {
                    'statusCode': 0,
                    'browserList': self._browser_list(),
                    'requestId': rid,
                }
            store = self._store(data)
            if action == 'stopBrowser':
                if store not in self.wedged and self.alive(store):
                    self.windows[store].terminate()
                    self.windows[store].wait(5)
                return {'statusCode': 0, 'requestId': rid}
            assert action == 'startBrowser', data
            if self.alive(store):
                # The old window is open and cannot be brought to the
                # front: Ziniao's unknown-error answer, no message.
                return {'statusCode': -10000, 'err': {}, 'requestId': rid}
            self.open_window(store)
            return {
                'statusCode': 0,
                'debuggingPort': self.cdp_port,
                'requestId': rid,
            }

    def request_ids(self, action: str) -> list[str]:
        return [
            r.get('requestId') for r in self.requests if r['action'] == action
        ]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        for proc in self.spawned:
            if proc.poll() is None:
                proc.kill()
                proc.wait(5)


@pytest.fixture
def fake(tmp_path, cdp_version_port, monkeypatch):
    ziniao = FakeZiniao(
        tmp_path / 'ziniaobrowser' / 'userdata', cdp_version_port
    )
    monkeypatch.setattr(ziniao_utils, 'is_wsl', lambda: False)
    monkeypatch.setattr(window_mod, 'is_wsl', lambda: False)
    monkeypatch.setattr(ziniao_utils, 'ziniao_host', lambda: '127.0.0.1')
    monkeypatch.setattr('app.browser.ziniao_startup.is_wsl', lambda: False)
    monkeypatch.setattr(
        'app.browser.ziniao_startup.ziniao_host', lambda: '127.0.0.1'
    )
    monkeypatch.setattr(window_mod, 'MEMO_PATH', tmp_path / 'windows.json')
    monkeypatch.setattr(window_mod, 'STOP_EXIT_WAIT_S', 1.0)
    monkeypatch.setattr(window_mod, 'TERM_GRACE_S', 1.0)
    try:
        yield ziniao
    finally:
        ziniao.close()


def _cfg(fake: FakeZiniao, store: str) -> dict:
    return {
        **USER,
        'socket_port': fake.port,
        'browser_oauth': store,
        'proxy_port': fake.cdp_port,
        'store_slug': 'store-slug',
    }


def _launch_patches(tmp_path):
    proxy = mock.MagicMock()
    proxy.return_value.start = mock.AsyncMock()
    proxy.return_value.stop = mock.AsyncMock()
    proxy.return_value.has_active_clients.return_value = False
    proxy.return_value.instance_id = None
    return (
        mock.patch.object(zmod, 'CDPMuxProxy', proxy),
        mock.patch.object(
            ZiniaoBackend,
            '_instrumentation_live',
            new=mock.AsyncMock(return_value=True),
        ),
        mock.patch.object(
            ZiniaoBackend, '_wait_for_target_stability', new=mock.AsyncMock()
        ),
        mock.patch('app.browser.downloads.DOWNLOADS_DIR', tmp_path),
    )


async def _start(fake, store, tmp_path) -> ZiniaoBackend:
    """What BrowserManager does: check the client, then start the store."""
    await ensure_ziniao_running(fake.port, 'ziniao', USER)
    backend = ZiniaoBackend()
    patches = _launch_patches(tmp_path)
    with patches[0], patches[1], patches[2], patches[3]:
        await backend.start(_cfg(fake, store))
    return backend


async def test_stop_closes_the_window_stopbrowser_left_open(
    fake, tmp_path, caplog
):
    client = fake.spawn(_SLEEPER, '--run_type=web_driver')
    helper = fake.spawn(_SLEEPER, '--type=gateway')
    # The user's own browser, with a profile named like a store's but
    # outside Ziniao's directory.
    chrome = fake.spawn(
        _SLEEPER, f'--user-data-dir={tmp_path / "Chrome" / "chrome_41"}'
    )
    fake.window_code = _DEAF_SLEEPER
    backend = await _start(fake, STORE, tmp_path)
    await _start(fake, SIBLING, tmp_path)
    fake.wedged.add(STORE)

    with caplog.at_level(
        logging.INFO, logger='app.browser.ziniao_store_window'
    ):
        await backend.stop(BrowserSessionInfo())

    assert fake.windows[STORE].wait(5) is not None
    # Only this store's window: everything else lives on.
    assert fake.alive(SIBLING)
    assert client.poll() is None
    assert helper.poll() is None
    assert chrome.poll() is None
    assert 'force-closed' in caplog.text
    assert 'placeholder' not in caplog.text
    assert 'placeholder' not in (tmp_path / 'windows.json').read_text(
        encoding='utf-8'
    )


async def test_stop_confirms_a_window_that_closed(fake, tmp_path, caplog):
    backend = await _start(fake, STORE, tmp_path)

    with caplog.at_level(
        logging.INFO, logger='app.browser.ziniao_store_window'
    ):
        await backend.stop(BrowserSessionInfo())

    assert not fake.alive(STORE)
    assert 'window closed (confirmed)' in caplog.text


async def test_start_closes_a_window_left_by_an_earlier_run(fake, tmp_path):
    # The window was opened before anything recorded it (an earlier
    # server, an older release), and Ziniao can no longer stop it.
    fake.open_window(STORE)
    leftover = fake.windows[STORE]
    fake.open_window(SIBLING)
    fake.wedged.add(STORE)

    backend = await _start(fake, STORE, tmp_path)

    assert leftover.poll() is not None
    assert fake.alive(STORE)
    assert fake.windows[STORE] is not leftover
    assert fake.alive(SIBLING)
    starts = fake.request_ids('startBrowser')
    assert len(starts) == 2
    every_id = [r.get('requestId') for r in fake.requests]
    assert None not in every_id
    assert len(set(every_id)) == len(every_id)
    await backend.stop(BrowserSessionInfo())


async def test_a_known_store_is_closed_while_the_list_is_refused(
    fake, tmp_path
):
    await _start(fake, STORE, tmp_path)
    fake.wedged.add(STORE)
    fake.list_fails = True

    backend = await _start(fake, STORE, tmp_path)

    assert fake.alive(STORE)
    assert len(fake.request_ids('startBrowser')) == 3
    await backend.stop(BrowserSessionInfo())
    assert not fake.alive(STORE)


async def test_a_store_configured_by_browser_id(fake, tmp_path):
    fake.open_window(NUMERIC)
    fake.wedged.add(NUMERIC)
    fake.list_fails = True

    backend = await _start(fake, NUMERIC, tmp_path)

    assert fake.alive(NUMERIC)
    await backend.stop(BrowserSessionInfo())
    assert not fake.alive(NUMERIC)


async def test_start_with_a_window_that_cannot_be_closed_fails_typed(
    fake, tmp_path, monkeypatch
):
    fake.open_window(STORE)
    fake.wedged.add(STORE)
    # The window runs with rights this user does not have.
    monkeypatch.setattr(window_mod, '_signal', lambda *a, **k: None)

    with pytest.raises(BrowserStartFailed) as err:
        await _start(fake, STORE, tmp_path)

    message = str(err.value)
    assert "Close this store's Ziniao window" in message
    assert '-10000' in message
    assert '{' not in message
    # No retry against a window that is still open.
    assert len(fake.request_ids('startBrowser')) == 1
    assert fake.alive(STORE)
