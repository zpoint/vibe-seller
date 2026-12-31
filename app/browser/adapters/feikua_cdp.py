"""飞跨 over CDP: pass the store-check page, and fill the sign-in form.

Split out of ``feikua`` (the client + spec) per the vendor-module
convention.

**The check page.** Every opened store first shows 飞跨检测页, an
extension page that verifies the store's network, and nothing else:
the store page opens only from its 「打开店铺」 button (or by itself,
when the user ticked 自动打开店铺网页). The page's own state decides
what happens here: the store is opened only once the page says the
check PASSED (``data-level="success"`` and an enabled button carrying
the store URL). A failed check is reported with the page's own words —
never bypassed, since that would open the store on the wrong network.

**The sign-in form.** 飞跨 has no sign-in API (its docs ask the user to
sign in on the web page), so on Windows the form is filled in a window
of 飞跨's own program (R2: the page is used only for what the API
cannot do).
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging

import aiohttp

from app.browser.inject.client import OpenedStore
from app.browser.inject.errors import StoreUnavailable

logger = logging.getLogger(__name__)

_CALL_TIMEOUT_S = 10.0

#: The check normally passes in a few seconds; the page retries a slow
#: network by itself, so a failure is final only at the deadline.
CHECK_DEADLINE_S = 60.0
#: A failed check is run again ONCE, as a person would: the first one
#: can fail on a network line that is up seconds later (seen live).
RECHECK_DEADLINE_S = 30.0
#: After the check passed: the page may open the store by itself.
AUTO_OPEN_GRACE_S = 2.0
_POLL_S = 0.5

CHECK_FAILED_TEXT = (
    '飞跨的店铺环境检测没有通过，店铺没有打开：{reason}。请在飞跨客户端里'
    "手动打开这个店铺，确认检测通过后再试。/ Feikua's store check did not "
    'pass, so the store was not opened. Open the store in the Feikua '
    'client, make sure the check passes, then try again.'
)
CHECK_TIMEOUT_REASON = '检测一直没有完成'

_CHECK_STATE_JS = """(() => {
  const b = document.querySelector('#open-store');
  const s = document.querySelector('#detect-bottom-status');
  if (!b || !s) return '';
  return JSON.stringify({
    level: s.dataset.level || '',
    text: s.innerText.trim(),
    disabled: b.classList.contains('disabled-btn'),
    href: b.getAttribute('href') || '',
  });
})()"""


#: The page's own 「重新检测」 button, shown once a check has failed.
_RECHECK_JS = """(() => {
  const b = document.querySelector('#run-detect');
  if (!b) return '';
  b.click();
  return 'clicked';
})()"""


def _enter_url(state: dict) -> str:
    """The store's address, only once the check has passed."""
    if state['level'] != 'success' or state['disabled']:
        return ''
    href = state['href']
    return href if href.startswith(('http://', 'https://')) else ''


class CdpSession:
    """One small CDP websocket session (browser or page target)."""

    def __init__(self, ws):
        self._ws = ws
        self._ids = itertools.count(1)

    async def call(self, method: str, **params) -> dict:
        """One command → its result; raises ValueError on a CDP error."""
        msg_id = next(self._ids)
        await self._ws.send_json({
            'id': msg_id,
            'method': method,
            'params': params,
        })
        async with asyncio.timeout(_CALL_TIMEOUT_S):
            while True:
                msg = await self._ws.receive()
                if msg.type is not aiohttp.WSMsgType.TEXT:
                    raise ConnectionError('the CDP connection closed')
                body = json.loads(msg.data)
                if body.get('id') != msg_id:
                    continue  # an event, or an older answer
                if 'error' in body:
                    raise ValueError(f'{method} was refused')
                return body.get('result') or {}

    async def evaluate(self, expression: str):
        """The value of one JS expression."""
        result = await self.call(
            'Runtime.evaluate', expression=expression, returnByValue=True
        )
        return (result.get('result') or {}).get('value')


#: What a CDP step can fail with; callers retry or report, never crash.
CDP_ERRORS = (
    aiohttp.ClientError,
    ConnectionError,
    TimeoutError,
    OSError,
    ValueError,
)


async def _get_json(session, host: str, port: int, path: str):
    async with session.get(
        f'http://{host}:{port}{path}', timeout=aiohttp.ClientTimeout(total=5)
    ) as resp:
        return await resp.json(content_type=None)


async def pages(session, host: str, port: int) -> list[dict]:
    """The page targets ([] when the endpoint does not answer)."""
    try:
        targets = await _get_json(session, host, port, '/json/list')
    except CDP_ERRORS:
        return []
    return [t for t in targets if t.get('type') == 'page']


async def browser_call(session, host: str, port: int, method: str, **params):
    """One command on the BROWSER target."""
    version = await _get_json(session, host, port, '/json/version')
    async with session.ws_connect(version['webSocketDebuggerUrl']) as ws:
        return await CdpSession(ws).call(method, **params)


def _store_page(targets: list[dict]) -> dict | None:
    for t in targets:
        if str(t.get('url', '')).startswith(('http://', 'https://')):
            return t
    return None


async def _on_check_page(session, targets: list[dict], js: str) -> str:
    """One expression on the check page ('' when it is not there)."""
    for t in targets:
        if not str(t.get('url', '')).startswith('chrome-extension://'):
            continue
        try:
            async with session.ws_connect(t['webSocketDebuggerUrl']) as ws:
                raw = await CdpSession(ws).evaluate(js)
        except CDP_ERRORS:
            continue
        if raw:
            return raw
    return ''


async def _check_state(session, targets: list[dict]) -> dict | None:
    """The check page's own state; None when it is not showing yet."""
    raw = await _on_check_page(session, targets, _CHECK_STATE_JS)
    return json.loads(raw) if raw else None


async def enter_store(opened: OpenedStore) -> None:
    """From the check page to the store page, in front.

    Runs before the CDP proxy exists. Raises StoreUnavailable with the
    page's own reason when the check does not pass.
    """
    host, port = opened.cdp_host, opened.cdp_port
    loop = asyncio.get_running_loop()
    deadline = loop.time() + CHECK_DEADLINE_S
    passed_at = 0.0
    requested = False
    rechecked = False
    reason = ''
    # Loopback only: no proxy from the environment is ever read here.
    async with aiohttp.ClientSession(trust_env=False) as session:
        while loop.time() < deadline:
            targets = await pages(session, host, port)
            store = _store_page(targets)
            if store is not None:
                try:
                    await browser_call(
                        session,
                        host,
                        port,
                        'Target.activateTarget',
                        targetId=store['id'],
                    )
                except CDP_ERRORS as e:
                    logger.info('feikua: store tab not focused: %s', e)
                return
            state = None if requested else await _check_state(session, targets)
            if state is not None:
                failed = state['level'] == 'fail'
                reason = state['text'] if failed else ''
                if (
                    failed
                    and not rechecked
                    and await _on_check_page(session, targets, _RECHECK_JS)
                ):
                    logger.info('feikua: store check failed, checking again')
                    rechecked = True
                    deadline = max(deadline, loop.time() + RECHECK_DEADLINE_S)
                url = _enter_url(state)
                if url:
                    passed_at = passed_at or loop.time()
                    if loop.time() - passed_at >= AUTO_OPEN_GRACE_S:
                        # The button's own link. Opening it directly
                        # skips the sign-up advert the click can show.
                        try:
                            await browser_call(
                                session,
                                host,
                                port,
                                'Target.createTarget',
                                url=url,
                            )
                            requested = True
                        except CDP_ERRORS as e:
                            logger.info('feikua: store tab not opened: %s', e)
                else:
                    passed_at = 0.0
            await asyncio.sleep(_POLL_S)
    raise StoreUnavailable(
        CHECK_FAILED_TEXT.format(reason=reason or CHECK_TIMEOUT_REASON)
    )


# ── the sign-in form ─────────────────────────────────────────────────

SIGN_IN_URL = 'https://www.feikua.net/login.html'

_SHOW_MEMBER_FORM_JS = """(() => {
  if (!location.pathname.endsWith('/login.html')) return '';
  const shown = [...document.querySelectorAll('input[name=subpassword]')]
    .some(e => e.offsetParent);
  if (!shown) document.querySelector('a.to-team')?.click();
  return shown ? 'ready' : 'waiting';
})()"""

_FOCUS_JS = """(() => {
  const e = [...document.querySelectorAll('input[name=%s]')]
    .find(e => e.offsetParent);
  if (!e) return false;
  e.focus(); e.select();
  return true;
})()"""

_SUBMIT_JS = """(() => {
  const b = document.querySelector('#subLoginBtn');
  if (!b) return false;
  b.click();
  return true;
})()"""

_ALERT_JS = """(document.querySelector('.qg-alert.error')?.innerText || '')
  .trim().slice(0, 80)"""


async def member_form_ready(page: CdpSession) -> bool:
    """Whether the 团队成员登录 form shows (asks for it when not)."""
    return await page.evaluate(_SHOW_MEMBER_FORM_JS) == 'ready'


async def submit_member_form(
    page: CdpSession, team_name: str, username: str, password: str
) -> bool:
    """Type the three values and submit; False when the form changed.

    The password travels as one ``Input.insertText`` argument over the
    loopback socket: never on a command line and never logged.
    """
    for name, value in (
        ('mainusername', team_name),
        ('submobile', username),
        ('subpassword', password),
    ):
        if not await page.evaluate(_FOCUS_JS % name):
            return False
        await page.call('Input.insertText', text=value)
    return bool(await page.evaluate(_SUBMIT_JS))


async def sign_in_alert(page: CdpSession) -> str:
    """The form's error text (飞跨's own words), or ''."""
    return str(await page.evaluate(_ALERT_JS) or '')
