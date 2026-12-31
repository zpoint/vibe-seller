"""
Multi-client CDP WebSocket multiplexing proxy.

Allows multiple browser-harness daemons to share a single browser
by routing CDP messages based on request IDs and session ownership.

Architecture:
    browser-use CLI (task 1) --ws-->  CDPMuxProxy  --ws-->  Browser
    browser-use CLI (task 2) --ws-->       |
    browser-use CLI (task 3) --ws-->       |

Isolation mechanisms (borrowed from https://github.com/dyyz1993/cdp-tunnel):
  1. Request ID rewriting — each client's msg.id is remapped to a
     global counter so responses route back to the correct client.
  2. Session-based event routing — CDP sessionId maps to the owning
     client; page events only go to the tab owner.
  3. Target filtering — getTargets() responses are stripped of other
     clients' targets; cross-client attachToTarget is blocked.

No browser-context isolation: CDP's Target.createBrowserContext creates
incognito-like contexts with a fresh cookie jar (verified by test), so
tasks share the default profile context to inherit pre-logged-in sessions.

Download path override (``download_dir``):
  macOS sends SIGTERM to the browser-harness daemon process after 3-5 min
  of background execution (PPID=1, stdout/stderr=/dev/null, no
  terminal).  This is standard macOS behavior for idle background
  processes with no UI — we cannot prevent it.  Each daemon restart
  creates a fresh BrowserProfile whose model validator generates a
  random ``/tmp/browser-use-downloads-{uuid}/`` directory and calls
  ``Browser.setDownloadBehavior`` with it.  Because setDownloadBehavior
  is browser-wide (last writer wins), the download path changes on
  every restart, and files end up in an unpredictable temp dir.

  Fix: when ``download_dir`` is set, the proxy intercepts every
  ``Browser.setDownloadBehavior`` AND ``Page.setDownloadBehavior`` call
  from any client and rewrites ``downloadPath`` to the stable per-store
  directory.  This makes downloads deterministic regardless of how many
  times the daemon restarts, and ENFORCES the pin: a client (typically a
  task agent following a stale hardcoded path) that tries to redirect
  downloads outside the store's pinned dir is rewritten — not refused —
  and the attempt is logged. See ``cdp_mux_routing`` for why rewrite
  beats refuse.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
import logging
import time
from typing import Any

import websockets

from app.browser.cdp_mux_routing import _RoutingMixin
from app.browser.cdp_mux_types import (
    DUPLICATE_CLIENT_CLOSE_CODE,
    ClientState,
    RequestMapping,
    short_cid,
)
from app.browser.cdp_mux_upstream import _UpstreamMixin
from app.config import LOCALHOST

# Re-export for backwards compatibility.
__all__ = [
    'DUPLICATE_CLIENT_CLOSE_CODE',
    'CDPMuxProxy',
    'ClientState',
    'RequestMapping',
    'short_cid',
]

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# One store's proxy serves: one client per concurrent TASK on this store
# (MAX_AGENT_CONCURRENCY, default 2), plus each task's parallel worker
# slots (VIBE_BROWSER_WORKER_SLOTS, default 3 — see worker_slots.py),
# plus the chrome-backend `client-aux`. That is 2*(1+3)+1 = 9 at the
# defaults; the headroom above it covers a reconnecting daemon that
# briefly overlaps its predecessor. The cap bounds resource use, not
# correctness — but it must not be the thing that silently denies a
# worker slot the wrapper just told an agent it could have.
DEFAULT_MAX_CLIENTS = 16
PENDING_CACHE_TTL = 30.0  # seconds before pending events are discarded
# Grace period before closing a disconnected client's tabs.
# If the same client_id reconnects within this window, it
# recovers its tabs instead of starting from about:blank.
# The browser-harness daemon disconnects after ~4 min idle;
# 480s (8 min) gives enough headroom for reconnection.
DEFAULT_CLEANUP_GRACE = 480.0  # seconds


# ---------------------------------------------------------------------------
# CDPMuxProxy
# ---------------------------------------------------------------------------


class CDPMuxProxy(_UpstreamMixin, _RoutingMixin):
    """WebSocket-level CDP multiplexing proxy."""

    def __init__(
        self,
        listen_port: int,
        target_port: int,
        target_host: str = LOCALHOST,
        max_clients: int = DEFAULT_MAX_CLIENTS,
        cleanup_grace: float = DEFAULT_CLEANUP_GRACE,
        download_dir: str | None = None,
        keep_last_page: bool = False,
        relaunch_upstream: Callable[[], Awaitable[tuple[int, str] | int | None]]
        | None = None,
        instance_id: str | None = None,
        listen_sock=None,
        draw_while_hidden: bool = False,
    ):
        self.listen_port = listen_port
        self.target_port = target_port
        self.target_host = target_host
        # Ownership signal (PR C1): the id of the server instance this
        # proxy belongs to, served on ``GET /vibe/instance``. The
        # manager and the wrappers probe it before reusing or attaching
        # to a listener on a proxy port, so two vibe-seller servers on
        # one machine (and agent-spawned CDP bridges squatting in the
        # proxy range) can never be mistaken for each other. ``None``
        # (e.g. the aux browsers, which listen on ephemeral ports)
        # serves no id — every ownership probe then reads "foreign".
        self.instance_id = instance_id
        # Pre-bound listening socket handed over by the manager's
        # allocator (bind-before-use, PR C1): when set, ``start()``
        # serves on THIS socket instead of binding ``listen_port``
        # itself. The allocator binds the port at allocation time, so
        # two servers allocating "the same free port" at the same
        # moment cannot both win — one bind fails and that server
        # walks to the next port. The socket is transferred, not
        # copied: after ``start()`` it belongs to this server object
        # and is closed by ``stop()``.
        self._listen_sock = listen_sock
        # Self-heal hook: when reconnecting to the current upstream fails
        # for good (the browser died / its debugging port rotated — e.g.
        # after a Ziniao restart), this relaunches the upstream browser
        # and returns its fresh (port, host) (or just a port). Without it
        # an exhausted reconnect stops the proxy and every /json/version
        # then 502s until a task re-triggers browser/start. Injected by
        # the backend so this stays decoupled + unit-testable.
        self._relaunch_upstream = relaunch_upstream
        self.max_clients = max_clients
        self.cleanup_grace = cleanup_grace
        self.download_dir = download_dir
        # When True, the startup orphan-tab cleanup never closes the
        # final page. Required for Ziniao: its env opens on a single
        # launcher page that IS the environment's window — closing the
        # last page closes the browser and tears the whole env down
        # (6.26.x: network SDK aborts with 'ContainerId is missing').
        self.keep_last_page = keep_last_page
        # See ``BrowserVendorSpec.draw_while_hidden``.
        self.draw_while_hidden = draw_while_hidden

        # Upstream connection to browser
        self._upstream: websockets.ClientConnection | None = None
        # Identity of the upstream browser (the GUID from its
        # webSocketDebuggerUrl), recorded at first connect and compared
        # on every reconnect — see ``_connect_upstream``. A port
        # re-served by a DIFFERENT browser (a vendor rotating debug
        # ports under us) is refused, never attached to.
        self._upstream_browser_id: str | None = None

        # Downstream clients
        self._clients: dict[str, ClientState] = {}

        # Request ID de-multiplexing
        self._global_id_counter: int = 0
        self._global_request_map: dict[int, RequestMapping] = {}

        # Ownership maps
        self._session_to_client: dict[str, str] = {}
        self._target_to_client: dict[str, str] = {}
        # (client_id, target_id) of the tab kept in front, if any —
        # see _RoutingMixin._kept_behind.
        self._front_hold: tuple[str, str] | None = None

        # Race-condition buffers (attachedToTarget before createTarget)
        # Stored as {targetId: (timestamp, msg)} with TTL cleanup.
        self._pending_attached: dict[str, tuple[float, dict]] = {}
        self._pending_created: dict[str, tuple[float, dict]] = {}

        # Server handle
        self._server: websockets.asyncio.server.Server | None = None
        self._upstream_task: asyncio.Task | None = None
        self._running = False
        self._reconnecting = False

        # Deferred cleanup: client_id → (asyncio.Task, ClientState)
        # Holds disconnected clients' state during grace period.
        self._deferred_cleanups: dict[
            str, tuple[asyncio.Task, ClientState]
        ] = {}

        # Last observed browser activity (monotonic): any client CDP
        # message, client connect, or upstream Target.* event (the
        # latter also captures a human using the window — new tabs /
        # navigations surface as target events). The idle-browser
        # sweeper reads this via idle_seconds(); it is deliberately
        # NOT bumped by HTTP health probes (/json/version), which are
        # infrastructure, not use.
        self.last_activity: float = time.monotonic()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Start the proxy: connect upstream, listen for clients."""
        self._running = True
        await self._connect_upstream_and_cleanup()

        # Disable WebSocket keepalive on the client-facing side. The
        # proxy listens on 127.0.0.1; daemons are local processes. There
        # is no NAT or flaky-network scenario for keepalive to detect,
        # and a daemon waiting between agent commands is silent on the
        # wire — pinging it just produced false-positive disconnects
        # (`code=1011 keepalive ping timeout`) mid-task that triggered
        # destructive `/browser/start` recovery via manager._cdp_alive.
        # TCP-level RST/FIN still detects a genuinely dead daemon
        # (websockets raises ConnectionClosed when the next write/read
        # hits a closed socket).
        # A pre-bound socket from the allocator arrives NOT listening
        # (the reservation window must refuse probes with ECONNREFUSED
        # instead of accepting them into a backlog — see
        # proxy_ports._reserve_socket). Start listening only now, a
        # moment before websockets takes the socket over; the window
        # between listen and serve is microseconds in this process.
        if self._listen_sock is not None:
            self._listen_sock.listen(16)
        self._server = await websockets.serve(
            self._handle_client_ws,
            LOCALHOST if self._listen_sock is None else None,
            self.listen_port if self._listen_sock is None else None,
            sock=self._listen_sock,
            process_request=self._process_http,
            ping_interval=None,
            ping_timeout=None,
        )
        # The socket is now owned by the server; forget our reference
        # so nothing closes it out from under the listener.
        self._listen_sock = None

        logger.info(
            'CDPMuxProxy listening: %s:%d -> %s:%d (instance=%s, '
            'max_clients=%d)',
            LOCALHOST,
            self.listen_port,
            self.target_host,
            self.target_port,
            self.instance_id or '<none>',
            self.max_clients,
        )

    async def stop(self) -> None:
        """Stop proxy and disconnect all clients."""
        self._running = False
        if self._upstream_task:
            self._upstream_task.cancel()
            self._upstream_task = None
        if self._upstream:
            await self._upstream.close()
            self._upstream = None
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        self._clients.clear()
        self._global_request_map.clear()
        self._session_to_client.clear()
        self._target_to_client.clear()
        self._front_hold = None
        self._pending_attached.clear()
        self._pending_created.clear()
        for task, _ in self._deferred_cleanups.values():
            task.cancel()
        self._deferred_cleanups.clear()
        logger.info('CDPMuxProxy stopped (port %d)', self.listen_port)

    def has_active_clients(self) -> bool:
        return bool(self._clients)

    def mark_activity(self) -> None:
        self.last_activity = time.monotonic()

    def idle_seconds(self) -> float:
        """Seconds since the last client message / target event."""
        return time.monotonic() - self.last_activity

    # ------------------------------------------------------------------
    # Client cleanup
    # ------------------------------------------------------------------

    async def _defer_cleanup(self, client_id: str, client: ClientState) -> None:
        """Schedule deferred tab cleanup after grace period.

        The browser-harness daemon may disconnect briefly (idle timeout,
        reconnect) and come back with the same client_id. Immediate
        cleanup would destroy tabs the daemon still expects to own.

        ``client`` is the state of the connection that just closed, and
        the registry entry must still BE that object for cleanup to
        apply. When a newer connection has claimed the id (see the
        collision path in ``_handle_client_ws``) the entry is either
        gone or someone else's, and the targets have already been
        transferred — proceeding would close the live client's tabs.
        """
        current = self._clients.get(client_id)
        if current is not client:
            logger.info(
                'CDPMuxProxy client %s closed but no longer owns its id '
                '(superseded by a newer connection) — no cleanup',
                short_cid(client_id, 16),
            )
            return
        del self._clients[client_id]

        if not client.target_ids and not client.session_ids:
            # Nothing to preserve — clean up immediately.
            logger.info(
                'CDPMuxProxy client %s disconnected (empty) — '
                'no deferred cleanup needed',
                short_cid(client_id, 16),
            )
            return

        async def _deferred() -> None:
            try:
                await asyncio.sleep(self.cleanup_grace)
            except asyncio.CancelledError:
                return
            # Guard: client may have reconnected during sleep.
            current = self._deferred_cleanups.get(client_id)
            if current is None or current[0] is not task:
                return
            if client_id in self._clients:
                return
            self._deferred_cleanups.pop(client_id, None)
            await self._cleanup_client_state(client)

        task = asyncio.create_task(_deferred())
        # Cancel any prior deferred cleanup for same id
        old = self._deferred_cleanups.pop(client_id, None)
        if old:
            old[0].cancel()
        self._deferred_cleanups[client_id] = (task, client)
        logger.info(
            'CDPMuxProxy client %s disconnected — deferred '
            'cleanup in %ds (targets=%d, sessions=%d)',
            client_id,
            int(self.cleanup_grace),
            len(client.target_ids),
            len(client.session_ids),
        )

    async def _cleanup_client_state(self, client: ClientState) -> None:
        """Close tabs and remove mappings for a ClientState."""
        client_id = client.client_id

        logger.info(
            'CDPMuxProxy cleaning up client %s (targets=%d, sessions=%d)',
            client_id,
            len(client.target_ids),
            len(client.session_ids),
        )

        # Close client's tabs
        for target_id in list(client.target_ids):
            try:
                gid = self._next_global_id()
                await self._send_upstream({
                    'id': gid,
                    'method': 'Target.closeTarget',
                    'params': {'targetId': target_id},
                })
            except Exception:
                pass
            self._target_to_client.pop(target_id, None)
            self._pending_attached.pop(target_id, None)
            self._pending_created.pop(target_id, None)

        # Remove session mappings
        for session_id in client.session_ids:
            self._session_to_client.pop(session_id, None)

        # Remove pending requests for this client
        stale_gids = [
            gid
            for gid, m in self._global_request_map.items()
            if m.client_id == client_id
        ]
        for gid in stale_gids:
            self._global_request_map.pop(gid, None)

        logger.info(
            'CDPMuxProxy client %s cleaned up (remaining: %d)',
            client_id,
            len(self._clients),
        )

    async def disconnect_client(self, client_id: str) -> None:
        """Force-disconnect a specific client."""
        client = self._clients.get(client_id)
        if client:
            await client.ws.close(4000, 'Disconnected by server')
            # _cleanup_client fires via the handler's finally

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _next_global_id(self) -> int:
        self._global_id_counter += 1
        return self._global_id_counter

    def _sweep_pending_caches(self) -> None:
        """Remove stale entries from pending event caches."""
        now = time.monotonic()
        for cache in (self._pending_attached, self._pending_created):
            stale = [
                k
                for k, (ts, _) in cache.items()
                if now - ts > PENDING_CACHE_TTL
            ]
            for k in stale:
                cache.pop(k, None)

    async def _send_client(self, client: ClientState, msg: dict) -> None:
        """Send a JSON message to a client."""
        try:
            await client.ws.send(json.dumps(msg))
        except websockets.ConnectionClosed:
            pass

    async def _send_client_error(
        self,
        client_id: str,
        request_id: int | None,
        session_id: str | None,
        message: str,
    ) -> None:
        """Send a CDP error response to a client."""
        logger.debug(
            'CDP error -> client %s: %s',
            short_cid(client_id) if client_id else '?',
            message,
        )
        client = self._clients.get(client_id)
        if not client or request_id is None:
            return
        err: dict[str, Any] = {
            'id': request_id,
            'error': {'code': -32600, 'message': message},
        }
        if session_id:
            err['sessionId'] = session_id
        await self._send_client(client, err)
