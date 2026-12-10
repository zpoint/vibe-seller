"""站斧 after_open: wait out the store-check tab over CDP.

Split out of ``zhanfu`` (the client + spec) per the vendor-module
convention for large adapters. A fresh open lands on an extension
``chrome-extension://…/contentPage/check.html`` store-check tab; with
``isOpenMallIndex:true`` the store page opens beside it (observed
~10 s). The engine runs this BEFORE the proxy (the mux's startup
cleanup would reap an http page that does not exist yet — with
keep_last_page it keeps exactly the one page this waits for);
focusing it makes the agent land on the store tab, not the check
tab.
"""

from __future__ import annotations

import asyncio
import logging

import aiohttp

from app.browser.inject.client import OpenedStore

logger = logging.getLogger(__name__)

#: How long to wait for the store page to appear beside the check tab
#: (observed live: ~10 s).
ATTEMPTS = 15
DELAY_S = 2.0


async def cdp_pages(host: str, port: int) -> list[dict]:
    """The kernel's page targets (``/json/list``; [] on any error)."""
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f'http://{host}:{port}/json/list',
                timeout=aiohttp.ClientTimeout(total=5),
            ) as resp:
                targets = await resp.json(content_type=None)
        return [t for t in targets if t.get('type') == 'page']
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError):
        return []


async def activate_page(host: str, port: int, page: dict) -> None:
    """Bring one page target to the front (``Target.activateTarget``
    on the browser websocket) so the agent lands on the store tab."""
    target_id = page.get('id')
    if not target_id:
        return
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f'http://{host}:{port}/json/version',
                timeout=aiohttp.ClientTimeout(total=5),
            ) as resp:
                ws_url = (await resp.json(content_type=None)).get(
                    'webSocketDebuggerUrl'
                )
            if not ws_url:
                return
            async with session.ws_connect(
                ws_url,
                timeout=aiohttp.ClientWSTimeout(ws_close=10),
            ) as ws:
                await ws.send_json({
                    'id': 1,
                    'method': 'Target.activateTarget',
                    'params': {'targetId': target_id},
                })
                try:
                    await asyncio.wait_for(ws.receive(), timeout=3)
                except TimeoutError:
                    pass
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError) as e:
        logger.debug('activate page on %s:%s failed: %s', host, port, e)


async def wait_for_store_page(opened: OpenedStore) -> None:
    """Wait until an http(s) page exists beside the check tab, then
    focus it. Bounded: a check tab that never resolves logs one
    warning and lets the open proceed (the agent can still work)."""
    for attempt in range(1, ATTEMPTS + 1):
        pages = await cdp_pages(opened.cdp_host, opened.cdp_port)
        http_pages = [
            p
            for p in pages
            if str(p.get('url', '')).startswith(('http://', 'https://'))
        ]
        if http_pages:
            await activate_page(opened.cdp_host, opened.cdp_port, http_pages[0])
            return
        if attempt < ATTEMPTS:
            await asyncio.sleep(DELAY_S)
    logger.warning(
        'store %s:%s: no http(s) page appeared beside the check '
        'tab within %.0f s — proceeding anyway',
        opened.cdp_host,
        opened.cdp_port,
        ATTEMPTS * DELAY_S,
    )
