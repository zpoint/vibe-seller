"""The 稳卖 store-entry middle page, clicked over raw CDP.

Extracted from :mod:`wenmai_client` (one module, one concern — the
client file grew past the 800-line guard when the stale-client
recovery landed). Everything here talks to the KERNEL's own debug
endpoint with plain HTTP/WebSocket; it holds no client state, so
``after_open`` is a thin delegate (:meth:`RealWenmaiClient.after_open`
stays the engine's hook).

A fresh env opens on ``chrome-extension://<id>/middlePage/...`` (a
店铺信息 card); the store's real page only appears after its 打开店铺
button is clicked — or by itself when 以后自动打开 was ticked. The
click must land before the agent starts, so the engine calls
``after_open`` BEFORE the CDPMuxProxy fronts the env (the proxy's
keep_last_page keeps the produced page alive).
"""

import asyncio
import logging

import aiohttp

from app.browser.adapters.wenmai_dom import (
    CHECK_STATE_JS,
    CLICK_OPEN_STORE_JS,
    MIDDLE_READY_JS,
    RECHECK_JS,
)
from app.browser.inject.client import OpenedStore
from app.browser.inject.errors import CdpUnreachable, StoreUnavailable

logger = logging.getLogger(__name__)

_CHECK_TEXT = (
    '稳卖的店铺网络检测{zh}，店铺没有打开。请在稳卖客户端里手动打开'
    "这个店铺，确认检测通过后再试。/ Wenmai's network check did not {en}, "
    'so the store was not opened. Open the store in the Wenmai client, '
    'make sure the check passes, then try again.'
)
CHECK_FAILED_TEXT = _CHECK_TEXT.format(zh='没有通过', en='pass')
CHECK_PENDING_TEXT = _CHECK_TEXT.format(zh='一直没有完成', en='finish')


async def click_open_store(opened: OpenedStore) -> None:
    """Click 打开店铺 on the middle page, then wait for the store page.

    The middle page renders async: openEnv answers as soon as the
    KERNEL is up, but the page's button (and its click handler)
    appears a moment later. A click fired into a half-loaded page
    is lost and the store page never opens (seen live). So: wait
    for the page to be ready, click, and if the store page still
    does not appear, click again — an early click is silently
    dropped, and clicking when the store page is already open
    never happens (we return first). A target listing that fails,
    or succeeds before the kernel created its initial page, is
    retried — "no middle page" is only concluded after the
    full budget (an early empty listing skipped the click
    entirely, seen live).

    The page also checks the store's network first. A failed check is
    run again ONCE, as a person would (the line can be up seconds
    later). Failing again, or never finishing, raises StoreUnavailable:
    the browser itself is fine, so closing and re-opening it would not
    help. Only a press that landed counts as one.
    """
    clicks = 0
    rechecked = False
    check = ''
    middle: dict | None = None
    for _ in range(15):
        pages = await cdp_pages(opened)
        if pages:
            if store_page(pages):
                return  # auto-open, or a person opened the store
            if middle is None:
                middle = middle_page(pages)
        if middle is not None:
            check = await cdp_eval(middle, CHECK_STATE_JS)
            if check == 'failed':
                if rechecked:
                    raise StoreUnavailable(CHECK_FAILED_TEXT)
                again = await cdp_eval(middle, RECHECK_JS)
                rechecked = again == 'OK'
                logger.info('middlePage check failed; 重新检测 → %s', again)
                await asyncio.sleep(2.0)
                continue
            ready = await cdp_eval(middle, MIDDLE_READY_JS)
            if ready is True and clicks < 2:
                clicked = await cdp_eval(middle, CLICK_OPEN_STORE_JS)
                clicks += clicked == 'OK'
                logger.info(
                    'middlePage 打开店铺 click #%d → %s',
                    clicks,
                    clicked,
                )
        await asyncio.sleep(2.0)
    if middle is None:
        # Never saw a middle page and no store page: the env may
        # open straight to the store in a future client. Loud
        # failure is wrong here (the env IS open and CDP answers)
        # — log and let the agent navigate.
        logger.warning(
            '稳卖 env on %s:%s has no middlePage and no store page; '
            'continuing without clicking 打开店铺',
            opened.cdp_host,
            opened.cdp_port,
        )
        return
    if check == 'checking':
        raise StoreUnavailable(CHECK_PENDING_TEXT)
    if check == 'failed':
        raise StoreUnavailable(CHECK_FAILED_TEXT)
    raise CdpUnreachable(
        'clicked 打开店铺 on the middle page but no store page opened '
        f'({opened.cdp_host}:{opened.cdp_port})'
    )


def store_page(pages: list[dict]) -> dict | None:
    """The first real web page target (the store's platform page)."""
    for p in pages:
        if str(p.get('url', '')).startswith(('http://', 'https://')):
            return p
    return None


def middle_page(pages: list[dict]) -> dict | None:
    """The store-entry middle page target (matched by path)."""
    for p in pages:
        if 'middlepage' in str(p.get('url', '')).lower():
            return p
    return None


async def cdp_pages(opened: OpenedStore) -> list[dict] | None:
    """Page targets from the kernel's CDP ``/json/list``.

    ``None`` means the LISTING failed (transient — the engine has
    already verified /json/version answers); ``[]`` means it
    succeeded and there are no pages. Callers must not read a
    failed listing as "no middle page": that skipped the 打开店铺
    click entirely (seen live — one failed listing made a whole
    scenario run without ever clicking).
    """
    url = f'http://{opened.cdp_host}:{opened.cdp_port}/json/list'
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, timeout=aiohttp.ClientTimeout(total=5)) as r:
                targets = await r.json(content_type=None)
    except (TimeoutError, aiohttp.ClientError, ValueError):
        return None
    if not isinstance(targets, list):
        return None
    return [t for t in targets if t.get('type') == 'page']


async def cdp_eval(target: dict, js: str):
    """Runtime.evaluate ``js`` on one page target's WS endpoint."""
    ws_url = target.get('webSocketDebuggerUrl')
    if not ws_url:
        return 'NOWS'
    try:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(ws_url, max_msg_size=0) as ws:
                await ws.send_json({
                    'id': 1,
                    'method': 'Runtime.evaluate',
                    'params': {
                        'expression': js,
                        'returnByValue': True,
                        'awaitPromise': True,
                    },
                })
                while True:
                    msg = await asyncio.wait_for(ws.receive_json(), timeout=10)
                    if msg.get('id') == 1:
                        res = msg.get('result', {}).get('result', {})
                        return res.get('value')
    except Exception as e:  # best-effort click; the wait loop decides
        logger.warning('middlePage CDP eval failed: %s', e)
        return 'EVALFAIL'
