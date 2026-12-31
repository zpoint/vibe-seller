"""飞跨 auto-login on Windows/WSL: the saved team member account, typed
into 飞跨's own sign-in page.

- Attempted ONLY when the client reports no signed-in account, so a
  session the user started is never replaced.
- 飞跨 has no sign-in API, so the page is filled in a window of its own
  program, on a profile Vibe Seller keeps per saved account. That
  profile keeps the session: after a client restart, opening the
  window is enough and no password is typed (seen live, ~4 s).
- The window closes as soon as the client reports the account; the
  client keeps the session.
- One password submission per flow. A refused pair is remembered (by a
  salted digest) and not tried again until it is re-saved, or someone
  signs in; a submission is not repeated within 15 minutes either.
- macOS is not covered: 飞跨's Mac app refuses a debugging port, so the
  user signs in there by hand (``feikua.MAC_SIGN_IN_HINT``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import hashlib
import hmac
import json
import logging
import ntpath
import os
from pathlib import Path
import secrets
import time

import aiohttp

from app.browser.adapters import feikua_cdp as cdp, feikua_process as process
from app.browser.inject.errors import LoginRequired

logger = logging.getLogger(__name__)

_LOCALHOST = '127.0.0.1'
_STATE_FILE = Path('vendors') / 'feikua' / 'login-state.json'
_RESUBMIT_GUARD_S = 15 * 60

#: Opening the window, a restored session, and the page load.
_FORM_DEADLINE_S = 40.0
#: A kept session signs in by itself this long after the page shows.
_RESTORE_GRACE_S = 6.0
#: From submitting to the client reporting the account.
_SUBMIT_DEADLINE_S = 25.0
#: Normally under 5 s. The page can be signed in without having told
#: the client (seen live); loading a signed-in page tells it again.
_RELOAD_AFTER_S = 10.0
_POLL_S = 0.5

NO_CREDENTIALS_HINT = (
    '飞跨浏览器未登录，也没有保存的账号。请在设置里填写飞跨的团队名称、'
    '用户名和密码，或在飞跨客户端里手动登录。'
)
WRONG_CREDENTIALS_HINT = (
    '飞跨没有接受保存的账号：{msg}。请在设置里重新填写团队名称、用户名和'
    '密码（保存后会再自动登录一次），或在飞跨客户端里手动登录。'
)
PAUSED_HINT = (
    '飞跨刚刚自动登录过，但现在又是未登录状态，自动登录已暂停。请在飞跨'
    '客户端里手动登录一次，然后重试。'
)
AUTO_LOGIN_FAILED_HINT = (
    '飞跨自动登录没有成功。请打开飞跨客户端，用「团队成员登录」手动登录'
    '一次，然后重试。'
)


@dataclass(frozen=True)
class Credentials:
    """The saved team member account."""

    team_name: str = ''
    username: str = ''
    password: str = ''

    def complete(self) -> bool:
        return bool(self.team_name and self.username and self.password)


class LoginState:
    """What earlier auto-logins taught us (blocking file I/O: call the
    methods through ``asyncio.to_thread``).

    Only salted digests of the credentials are stored. A torn or
    missing file reads as "nothing known", which at worst allows one
    more attempt.
    """

    def __init__(self, path: Path):
        self._path = path
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            data = {}
        self._data: dict = data if isinstance(data, dict) else {}

    def _write(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + '.tmp')
        tmp.write_text(json.dumps(self._data), encoding='utf-8')
        os.replace(tmp, self._path)

    def _key(self, creds: Credentials) -> str:
        salt = self._data.setdefault('salt', secrets.token_hex(16))
        raw = '\0'.join((creds.team_name, creds.username, creds.password))
        return hmac.new(
            salt.encode(), raw.encode('utf-8'), hashlib.sha256
        ).hexdigest()[:16]

    def refusal(self, creds: Credentials) -> str | None:
        """The hint saying why this pair must not be tried now."""
        key = self._key(creds)
        if self._data.get('refused') == key:
            return WRONG_CREDENTIALS_HINT.format(
                msg=self._data.get('refused_msg') or ''
            )
        if (
            self._data.get('submitted') == key
            and time.time() - float(self._data.get('submitted_at') or 0)
            < _RESUBMIT_GUARD_S
        ):
            return PAUSED_HINT
        return None

    def record_submitted(self, creds: Credentials) -> None:
        self._data['submitted'] = self._key(creds)
        self._data['submitted_at'] = time.time()
        self._write()

    def record_refused(self, creds: Credentials, msg: str) -> None:
        self._data['refused'] = self._key(creds)
        self._data['refused_msg'] = msg
        self._write()

    def record_signed_in_by_user(self) -> None:
        """A session exists that this flow did not have to create."""
        if {'refused', 'submitted'} & self._data.keys():
            for key in ('refused', 'refused_msg', 'submitted', 'submitted_at'):
                self._data.pop(key, None)
            self._write()


def load_login_state(vibe_home: Path) -> LoginState:
    return LoginState(vibe_home / _STATE_FILE)


def sign_in_profile(vibe_home: Path, creds: Credentials, wsl: bool) -> str:
    """The kept profile of ONE saved account (another account never
    inherits its session). WSL drives a Windows program, which needs a
    Windows folder: a name placed under ``%LOCALAPPDATA%``."""
    who = f'{creds.team_name}\0{creds.username}'.encode()
    name = f'signin-{hashlib.sha256(who).hexdigest()[:12]}'
    if wsl:
        return ntpath.join('VibeSeller', 'feikua', name)
    return str(vibe_home / 'vendors' / 'feikua' / name)


async def auto_login(
    creds: Credentials,
    state: LoginState,
    profile: str,
    signed_in: Callable[[], Awaitable[bool]],
) -> None:
    """Bring the client to signed-in, or raise LoginRequired.

    ``signed_in`` asks the client's own API — the only judge of
    success. Every failure ends the task (``is_terminal``): the same
    account is not submitted again, so only a person can go on.
    """
    if not creds.complete():
        raise LoginRequired(NO_CREDENTIALS_HINT)
    folder = await asyncio.to_thread(
        process.open_sign_in_window, profile, cdp.SIGN_IN_URL
    )
    if folder is None:
        raise LoginRequired(AUTO_LOGIN_FAILED_HINT)
    async with aiohttp.ClientSession(trust_env=False) as session:
        try:
            await _sign_in(session, folder, creds, state, signed_in)
        finally:
            await _close_window(session, folder, profile)


async def _sign_in(session, folder, creds, state, signed_in) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _FORM_DEADLINE_S
    ready_since = 0.0
    while loop.time() < deadline:
        if await signed_in():
            return  # the kept session came back; nothing was typed
        port = await asyncio.to_thread(process.debugging_port, folder)
        targets = await cdp.pages(session, _LOCALHOST, port) if port else []
        for target in targets:
            if not str(target.get('url', '')).startswith(cdp.SIGN_IN_URL):
                continue
            try:
                async with session.ws_connect(
                    target['webSocketDebuggerUrl']
                ) as ws:
                    page = cdp.CdpSession(ws)
                    if not await cdp.member_form_ready(page):
                        continue
                    ready_since = ready_since or loop.time()
                    if loop.time() - ready_since < _RESTORE_GRACE_S:
                        continue
                    await _submit(page, creds, state, signed_in)
                    return
            except cdp.CDP_ERRORS as e:
                logger.info(
                    'feikua sign-in page not usable: %s', type(e).__name__
                )
        await asyncio.sleep(_POLL_S)
    raise LoginRequired(AUTO_LOGIN_FAILED_HINT)


async def _submit(page, creds, state, signed_in) -> None:
    """ONE submission, then the client (or the form) decides."""
    refusal = await asyncio.to_thread(state.refusal, creds)
    if refusal:
        raise LoginRequired(refusal)
    await asyncio.to_thread(state.record_submitted, creds)
    if not await cdp.submit_member_form(
        page, creds.team_name, creds.username, creds.password
    ):
        raise LoginRequired(AUTO_LOGIN_FAILED_HINT)
    loop = asyncio.get_running_loop()
    reload_at = loop.time() + _RELOAD_AFTER_S
    deadline = loop.time() + _SUBMIT_DEADLINE_S
    while loop.time() < deadline:
        await asyncio.sleep(_POLL_S)
        if await signed_in():
            return
        try:
            if loop.time() >= reload_at:
                reload_at = deadline
                await page.call('Page.reload')
            msg = await cdp.sign_in_alert(page)
        except cdp.CDP_ERRORS:
            continue  # the page is navigating after a good sign-in
        if msg:
            await asyncio.to_thread(state.record_refused, creds, msg)
            raise LoginRequired(WRONG_CREDENTIALS_HINT.format(msg=msg))
    raise LoginRequired(AUTO_LOGIN_FAILED_HINT)


async def _close_window(session, folder: str, profile: str) -> None:
    """Close the window we opened; its session stays in the client."""
    port = await asyncio.to_thread(process.debugging_port, folder)
    if port:
        try:
            await cdp.browser_call(session, _LOCALHOST, port, 'Browser.close')
        except cdp.CDP_ERRORS:
            pass  # the socket often closes before the answer
    await asyncio.to_thread(process.end_sign_in_window, profile)
