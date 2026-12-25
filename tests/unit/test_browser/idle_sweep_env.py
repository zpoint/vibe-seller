"""Store, ``web`` and aux browsers for the idle-sweep tests.

Not a test module. The start, stop and sweep code, both locks, the port
allocator, the mux with its listening socket and the wrapper directory
are real. The browser process, the liveness probe and the clock the mux
reads are fake.
"""

import asyncio
import socket
import time
from unittest import mock

from app.browser import aux_browser, idle_sweep
from app.browser.base import BrowserSessionInfo
from app.browser.cdp_mux_proxy import CDPMuxProxy
from app.browser.manager import WEB_BROWSER_SLUG, BrowserManager
from app.env_options import Options

KINDS = ('store', 'web', 'aux')
WINDOW_S = 300
# Guards against a hang only; no ordering depends on it.
HANG_S = 10


class Clock:
    """The ``time`` module as the mux sees it, moved by hand."""

    def __init__(self):
        self.now = 1000.0

    def __getattr__(self, name):
        return getattr(time, name)

    def monotonic(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Step:
    """A point where the code under test stops until the test lets go."""

    def __init__(self):
        self.reached = asyncio.Event()
        self.go = asyncio.Event()

    async def __call__(self):
        self.reached.set()
        await self.go.wait()


class WatchedLock(asyncio.Lock):
    """Says when somebody has to queue for it."""

    def __init__(self):
        super().__init__()
        self.queued = asyncio.Event()

    async def acquire(self):
        if self.locked():
            self.queued.set()
        return await super().acquire()


class FakeBackend:
    """A backend whose proxy exists, and listens, once it has started."""

    def __init__(self, step=None):
        self._proxy = None
        self._step = step
        self.port = None
        self.stopped = False

    async def start(self, cfg):
        self.port = cfg['proxy_port']
        if self._step is not None:
            await self._step()
        proxy = CDPMuxProxy(
            listen_port=self.port,
            target_port=0,
            instance_id=cfg.get('vibe_instance_id'),
            listen_sock=cfg.get('proxy_socket'),
        )
        proxy._connect_upstream_and_cleanup = mock.AsyncMock()
        await proxy.start()
        self._proxy = proxy
        return BrowserSessionInfo(cdp_port=1)

    async def stop(self, info=None):
        self.stopped = True
        if self._proxy is not None:
            await self._proxy.stop()
            self._proxy = None


def port_is_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(('127.0.0.1', port))
        except OSError:
            return False
        return True


class Browsers:
    """A fresh manager and aux registry whose launches are fake."""

    def __init__(self, monkeypatch, bin_dir):
        self.monkeypatch = monkeypatch
        self.bin_dir = bin_dir
        self.clock = Clock()
        self.manager = BrowserManager()
        self.manager._lock._lock = WatchedLock()
        # The next launches, in order; a plain backend once it is empty.
        self.next_backends = []
        self.started = []

        def _write_wrapper(*_args, slug, **_kwargs):
            (bin_dir / slug).mkdir(parents=True, exist_ok=True)

        def _get_backend(key, _type):
            if key not in self.manager._backends:
                self.manager._backends[key] = self._launch()
            return self.manager._backends[key]

        monkeypatch.setenv(Options.BROWSER_IDLE_S.env_var, str(WINDOW_S))
        monkeypatch.setattr('app.browser.cdp_mux_proxy.time', self.clock)
        monkeypatch.setattr('app.browser.wrapper_files._BIN_DIR', bin_dir)
        monkeypatch.setattr(
            'app.browser.manager.write_browser_use_wrapper', _write_wrapper
        )
        monkeypatch.setattr(self.manager, '_get_backend', _get_backend)
        monkeypatch.setattr(idle_sweep, 'browser_manager', self.manager)
        monkeypatch.setattr(aux_browser, 'ChromeBackend', self._launch)
        monkeypatch.setattr(aux_browser, '_backends', {})
        monkeypatch.setattr(aux_browser, '_ports', {})
        monkeypatch.setattr(aux_browser, '_lock', WatchedLock())

        async def _alive():
            return True

        self.probe(_alive)

    def _launch(self):
        queued = self.next_backends
        backend = queued.pop(0) if queued else FakeBackend()
        self.started.append(backend)
        return backend

    def probe(self, alive):
        """Replace the "does the running browser answer" probe."""

        async def _probe(_port, *_args, **_kwargs):
            return await alive()

        self.monkeypatch.setattr(self.manager, '_cdp_alive_with_retry', _probe)
        self.monkeypatch.setattr(aux_browser, '_alive', _probe)

    def lock(self, kind):
        if kind == 'aux':
            return aux_browser._lock
        return self.manager._lock._lock

    def registered(self, kind, store_id):
        if kind == 'aux':
            return aux_browser._backends.get(store_id)
        key = WEB_BROWSER_SLUG if kind == 'web' else store_id
        return self.manager._backends.get(key)

    async def sweep_during(self, kind, start, step):
        """Sweep while *start* waits at *step*, then finish both."""
        start = asyncio.create_task(start)
        await asyncio.wait_for(step.reached.wait(), HANG_S)
        sweep = asyncio.create_task(idle_sweep.sweep_idle_browsers())
        # The sweep has decided once it returns or queues for the lock.
        queued = asyncio.create_task(self.lock(kind).queued.wait())
        decided, _ = await asyncio.wait(
            {sweep, queued},
            timeout=HANG_S,
            return_when=asyncio.FIRST_COMPLETED,
        )
        assert decided
        queued.cancel()
        step.go.set()
        started = await asyncio.wait_for(start, HANG_S)
        return started, await asyncio.wait_for(sweep, HANG_S)

    async def close(self):
        for backend in self.started:
            await FakeBackend.stop(backend)
        for sock in self.manager.ports.sockets.values():
            sock.close()


class SweepEnv(Browsers):
    """``Browsers`` over an in-memory stand-in for the DB."""

    def __init__(self, monkeypatch, bin_dir):
        super().__init__(monkeypatch, bin_dir)
        self.stores = {}
        self.rows = {}
        # What _live_task_bindings answers: (store ids, any store-less).
        self.held = (set(), False)

        async def _bindings():
            return self.held

        async def _no_live_task(*_args):
            return None

        monkeypatch.setattr(idle_sweep, 'async_session', lambda: self)
        monkeypatch.setattr(idle_sweep, '_live_task_bindings', _bindings)
        monkeypatch.setattr(
            'app.browser.manager.live_tasks_since', _no_live_task
        )
        monkeypatch.setattr(
            'app.browser.manager.create_token', lambda *_a, **_k: 'token'
        )

    # -- the session the code under test talks to --

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def get(self, _model, key):
        return self.stores.get(key)

    async def execute(self, query):
        (store_id,) = query.compile().params.values()
        row = self.rows.get(store_id)
        return mock.Mock(scalar_one_or_none=mock.Mock(return_value=row))

    def add(self, row):
        if hasattr(row, 'store_id'):
            self.rows[row.store_id] = row

    async def commit(self):
        return None

    async def refresh(self, _row):
        return None

    # -- the three browsers behind one interface --

    def store(self, store_id='store-a'):
        if store_id not in self.stores:
            store = mock.Mock(
                id=store_id,
                slug=store_id,
                browser_backend='chrome',
                browser_config=None,
            )
            store.name = store_id
            self.stores[store_id] = store
        return self.stores[store_id]

    async def start(self, kind, store_id='store-a'):
        store = self.store(store_id)
        if kind == 'aux':
            return await aux_browser.start_aux(store, headless=True)
        if kind == 'web':
            return await self.manager.start_web_session(self)
        return await self.manager.start_session(store, self)

    async def running(self, kind, store_id='store-a'):
        """Start a browser that somebody has used, and return it."""
        await self.start(kind, store_id)
        backend = self.registered(kind, store_id)
        self.use(backend)
        return backend

    def use(self, backend):
        self.clock.advance(1)
        backend._proxy.mark_activity()

    def is_open(self, kind, store_id='store-a'):
        return self.registered(kind, store_id) is not None
