"""Opening a store's consent link in the store's own browser.

The consent screen has to see the seller's own Amazon session, which
lives in the store's browser (the anti-detect vendor's store window, or
the store's Chrome profile) — so the link is opened there, the same
browser every task of the store drives, not in the person's everyday
browser. Opening it is a convenience: the copied link stays the way in,
and nothing here decides whether the consent happened (the ads service
does, app/ads_consent.py).

**No agent and no browser-use.** The server starts (or reuses) the store
browser exactly as a task would, connects to the store's CDP proxy as a
client of its own, and creates the tab: ``Target.createTarget``, then
``Target.activateTarget`` to bring it forward. A running task is not
disturbed — the proxy keeps each client's tabs to itself, so the task's
tab and this one never see each other. Nor does the task bury it: the
tab holds the front (``VibeMux.holdFront``), so while it is open a
task's own tab raises are answered but not carried out.

**The tab is held, not dropped.** The proxy closes a client's tabs some
minutes after the client leaves, and a task's tab recovery closes tabs
nobody owns. So the connection is kept for the link's lifetime: the tab
survives a slow sign-in, and the connection is how its address is read
(every couple of seconds) — at Amazon's sign-in, at the consent screen,
back at the service's result page (the consent watcher is told to look
now), or gone because the person closed it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
import logging
from urllib.parse import urlsplit

import aiohttp

from app import ads_consent
from app.browser.base import is_antidetect
from app.browser.cdp_mux_types import HOLD_FRONT
from app.browser.manager import browser_manager
from app.events.bus import event_bus
from app.models.app_settings import AppSettings
from app.models.store import Store

logger = logging.getLogger(__name__)

#: The SSE event carrying where the consent tab is.
STATUS_EVENT = 'ads_consent'
#: How often the tab's address is read.
WATCH_SECONDS = 2.0
#: How long one CDP command may take.
COMMAND_TIMEOUT = 15.0

OPENED = 'opened'
LOGIN = 'login'
CONSENT = 'consent'
RETURNED = 'returned'
CLOSED = 'closed'

_tabs: dict[str, _Tab] = {}


class OpenError(Exception):
    """The browser could not be opened; the copied link remains."""

    def __init__(self, code: str, detail: str = ''):
        super().__init__(detail or code)
        self.code = code


def where(url: str) -> str | None:
    """Which step of the consent *url* is at, from its path alone."""
    path = urlsplit(url).path
    if path.endswith('/ads-binding/callback'):
        return RETURNED
    if path.startswith('/ap/oa'):
        return CONSENT
    if path.startswith('/ap/'):
        # signin, mfa, cvf — Amazon asking who this is first.
        return LOGIN
    return None


@dataclass
class _Tab:
    store_id: str
    port: int
    url: str
    ends: datetime
    target_id: str = ''
    status: str = OPENED
    _http: aiohttp.ClientSession | None = None
    _ws: aiohttp.ClientWebSocketResponse | None = None
    _next_id: int = 0
    _replies: dict[int, asyncio.Future] = field(default_factory=dict)
    _reader: asyncio.Task | None = None
    _watcher: asyncio.Task | None = None

    def alive(self) -> bool:
        return (
            self._ws is not None
            and not self._ws.closed
            and self.status != CLOSED
        )

    async def start(self) -> None:
        self._http = aiohttp.ClientSession()
        # Bounded here rather than by ws_connect's own timeout, whose
        # form differs across the aiohttp versions installs carry.
        self._ws = await asyncio.wait_for(
            self._http.ws_connect(
                f'ws://127.0.0.1:{self.port}/ads-consent-{self.store_id}',
                max_msg_size=0,
            ),
            COMMAND_TIMEOUT,
        )
        self._reader = asyncio.create_task(self._read())
        created = await self.command('Target.createTarget', {'url': self.url})
        self.target_id = str(created.get('targetId') or '')
        # Stay in front while tasks keep working in the same window: the
        # proxy holds the front for this tab until it closes or this
        # connection ends (app/browser/cdp_mux_routing.py).
        await self.command(HOLD_FRONT, {'targetId': self.target_id})
        await self.activate()
        self._watcher = asyncio.create_task(self._watch())

    async def activate(self) -> None:
        if self.target_id:
            await self.command(
                'Target.activateTarget', {'targetId': self.target_id}
            )

    async def command(self, method: str, params: dict) -> dict:
        assert self._ws is not None
        self._next_id += 1
        ident = self._next_id
        reply = asyncio.get_running_loop().create_future()
        self._replies[ident] = reply
        await self._ws.send_json({
            'id': ident,
            'method': method,
            'params': params,
        })
        try:
            answer = await asyncio.wait_for(reply, COMMAND_TIMEOUT)
        finally:
            self._replies.pop(ident, None)
        if 'error' in answer:
            raise OpenError('cdp', str(answer['error']))
        return answer.get('result') or {}

    async def _read(self) -> None:
        assert self._ws is not None
        async for message in self._ws:
            if message.type != aiohttp.WSMsgType.TEXT:
                continue
            try:
                data = message.json()
            except ValueError:
                continue
            reply = self._replies.get(data.get('id'))
            if reply is not None and not reply.done():
                reply.set_result(data)
        for reply in self._replies.values():
            if not reply.done():
                reply.set_result({'error': 'connection closed'})

    async def _watch(self) -> None:
        try:
            while datetime.now(UTC) < self.ends and self.alive():
                await asyncio.sleep(WATCH_SECONDS)
                try:
                    info = await self.command(
                        'Target.getTargetInfo', {'targetId': self.target_id}
                    )
                except (OpenError, TimeoutError):
                    await self._set(CLOSED)
                    break
                step = where(str((info.get('targetInfo') or {}).get('url')))
                if step and step != self.status:
                    await self._set(step)
                if step == RETURNED:
                    # Amazon sent the person back: the rest is the
                    # service's to report, and closing the tab now is
                    # not a consent left unfinished.
                    break
        finally:
            await self.close()

    async def _set(self, status: str) -> None:
        self.status = status
        await event_bus.emit(
            STATUS_EVENT, {'store_id': self.store_id, 'status': status}
        )
        if status == RETURNED:
            ads_consent.poke(self.store_id)

    async def close(self) -> None:
        if self._ws is not None and not self._ws.closed:
            await self._ws.close()
        if self._http is not None and not self._http.closed:
            await self._http.close()
        if self._reader is not None and not self._reader.done():
            self._reader.cancel()


async def _headless_chrome(store: Store, db) -> bool:
    """A store Chrome running without a window: nothing to show."""
    if is_antidetect(store.browser_backend):
        return False
    row = await db.get(AppSettings, 'browser_headless')
    return bool(row and row.value == 'true')


async def open_tab(db, store_id: str) -> str:
    """Open (or bring forward) the store's consent tab.

    Returns ``opened`` or ``focused``.

    Raises:
        OpenError: no link is waiting, the store's browser is headless,
            or it could not be started or reached.
    """
    entry = await ads_consent.link(db, store_id)
    if entry is None:
        raise OpenError('no_link')
    tab = _tabs.get(store_id)
    if tab is not None and tab.alive() and tab.url == entry['url']:
        try:
            await tab.activate()
            return 'focused'
        except (OpenError, TimeoutError):
            await tab.close()
    store = await db.get(Store, store_id)
    if store is None:
        raise OpenError('no_store')
    if await _headless_chrome(store, db):
        raise OpenError('headless')
    try:
        session = await browser_manager.start_session(store, db)
    except Exception as exc:
        raise OpenError('browser', str(exc)) from exc
    port = getattr(session, 'proxy_port', None)
    if not port:
        raise OpenError('browser', 'the store browser has no proxy port')
    if tab is not None:
        if tab.alive() and tab.target_id:
            # A tab still showing an older link: it can only fail.
            try:
                await tab.command(
                    'Target.closeTarget', {'targetId': tab.target_id}
                )
            except (OpenError, TimeoutError):
                pass
        await tab.close()
    tab = _Tab(
        store_id=store_id,
        port=int(port),
        url=entry['url'],
        ends=datetime.fromisoformat(entry['expires_at']),
    )
    try:
        await tab.start()
    except Exception as exc:
        await tab.close()
        if isinstance(exc, OpenError):
            raise
        raise OpenError('browser', str(exc)) from exc
    _tabs[store_id] = tab
    await tab._set(OPENED)
    return OPENED


async def close_all() -> None:
    for tab in list(_tabs.values()):
        await tab.close()
    _tabs.clear()
