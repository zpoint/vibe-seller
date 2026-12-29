"""Per-store auxiliary browser — a CLEAN, login-less Chromium.

Design (docs/browser.md § Dual browser): every store has exactly two
browsers. The MAIN one (Ziniao for anti-detect stores) carries the
seller account — saved credentials, 2FA auto-fill, the correct IP
environment — but restricts which sites it can open. The AUX one exists
for everything the main browser blocks (public product pages, supplier
sites, search, logistics): an independent Playwright Chromium with its
own per-store profile and NO seller login. It must never be used for
seller-central work.

Lifecycle: LAZY. Nothing starts at boot or at main-browser start; the
store wrapper's ``--session {slug}-aux`` branch calls
``POST /api/stores/{id}/browser/aux/start``, which starts (or returns)
this store's aux Chromium + its own CDPMuxProxy and answers with the
``ws`` endpoint the daemon should attach to. The proxy pins downloads
to ``downloads/{slug}-aux`` and gives the usual multi-client isolation.

Kept separate from BrowserManager: the aux browser has no DB row, no
Ziniao coupling, and no per-task sessions — a module-level registry and
a lock are the whole lifecycle.
"""

from __future__ import annotations

import asyncio
import logging
import socket

from app.browser.cdp_probe import cdp_proxy_alive
from app.browser.chrome import ChromeBackend, _free_port
from app.browser.downloads import KEEP_SINCE_KEY
from app.browser.launch_guards import StopIf, mark_handed_out
from app.browser.proxy_ports import resolve_proxy_base
from app.config import LOCALHOST
from app.models.store import Store

logger = logging.getLogger(__name__)

_backends: dict[str, ChromeBackend] = {}
_ports: dict[str, int] = {}
_lock = asyncio.Lock()

# Hard bounds so a hung browser op can never hold ``_lock`` — and thus
# wedge aux starts for EVERY store — indefinitely. A healthy cold start
# is a few seconds; a start that can't finish in _START_TIMEOUT is
# wedged, so failing fast (and surfacing it) beats blocking forever.
_START_TIMEOUT = 60.0
_STOP_TIMEOUT = 10.0


def _ws(port: int) -> str:
    return f'ws://{LOCALHOST}:{port}/client-aux'


def _aux_port() -> int:
    """A free port for an aux mux — never below this server's base.

    The kernel's ephemeral ports (32768+) sit above every sane base, so
    this is normally a plain ``_free_port()``; the floor only matters
    for a ``VIBE_CDP_PROXY_BASE`` configured inside/above the ephemeral
    range (see proxy_ports.resolve_proxy_base — the per-instance range
    rule covers store, web and aux alike).
    """
    port = _free_port()
    base = resolve_proxy_base()
    if port >= base:
        return port
    port = base
    while port < 65536:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((LOCALHOST, port))
                return port
            except OSError:
                port += 1
    raise RuntimeError('no free aux port above the proxy base')


async def _alive(port: int) -> bool:
    # The shared probe speaks HTTP/1.1: the proxy rejects 1.0 without
    # answering, which once made the reuse branch here unreachable.
    return await cdp_proxy_alive(port)


async def start_aux(
    store: Store, headless: bool, keep_since: float | None = None
) -> dict:
    """Start (or return the running) aux browser for a store.

    *keep_since* is :func:`app.browser.downloads.live_tasks_since` for
    the store: downloads that new are left in place by the start.
    """
    async with _lock:
        port = _ports.get(store.id)
        if port and store.id in _backends and await _alive(port):
            mark_handed_out(_backends[store.id])
            return {'ok': True, 'proxy_port': port, 'ws': _ws(port)}

        # Stale/dead instance — tear down before relaunch. Bounded: a
        # hung teardown must not hold _lock forever. Drop the registry
        # entry up front so a timed-out stop can't leave a dead port
        # advertised.
        old = _backends.pop(store.id, None)
        _ports.pop(store.id, None)
        if old is not None:
            try:
                await asyncio.wait_for(old.stop(), timeout=_STOP_TIMEOUT)
            except Exception:
                logger.warning(
                    'aux stop before relaunch failed/timed out',
                    exc_info=True,
                )

        slug = store.slug
        port = _aux_port()
        backend = ChromeBackend()
        try:
            await asyncio.wait_for(
                backend.start({
                    'proxy_port': port,
                    'store_slug': f'{slug}-aux',
                    'headless': headless,
                    KEEP_SINCE_KEY: keep_since,
                }),
                timeout=_START_TIMEOUT,
            )
        except Exception:
            # Never register a half-started backend, and never hold the
            # lock past the bound. Best-effort cleanup, then surface the
            # failure so the caller retries instead of hanging.
            try:
                await asyncio.wait_for(backend.stop(), timeout=_STOP_TIMEOUT)
            except Exception:
                logger.debug(
                    'aux cleanup after failed start failed', exc_info=True
                )
            raise
        _backends[store.id] = backend
        _ports[store.id] = port
        mark_handed_out(backend)
        logger.info(
            'Aux browser started for store %s (proxy=%d)', store.name, port
        )
        return {'ok': True, 'proxy_port': port, 'ws': _ws(port)}


async def stop_aux(store_id: str, *, only_if: StopIf | None = None) -> bool:
    """Stop a store's aux browser if running. True when one was stopped.

    ``only_if`` is asked under the lock starts take, as in
    ``BrowserManager.stop_session``.
    """
    async with _lock:
        if only_if is not None and not await only_if():
            return False
        backend = _backends.pop(store_id, None)
        _ports.pop(store_id, None)
        if backend is None:
            return False
        try:
            await backend.stop()
        except Exception:
            logger.warning('aux browser stop failed', exc_info=True)
        return True


async def stop_all_aux() -> None:
    """Stop every running aux browser; each starts again when next used."""
    for store_id in list(_backends):
        await stop_aux(store_id)
