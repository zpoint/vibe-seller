"""飞跨 (Feikua): a local-API anti-detect browser backend.

飞跨's client serves its own HTTP API on 127.0.0.1 (no key, no plan
gate, always on), so this vendor is a
:class:`~app.browser.local_api_client.LocalApiClient` subclass. Two
things the API does not do live beside it: passing the store-check page
(``feikua_cdp``) and signing in (``feikua_login``, Windows/WSL only).

Verified live (Windows client 7.2.17, Mac client 0.17.34):

- ``GET /stores`` → ``data.stores[{shop_id, shop_name, status}]``;
  ``POST /stores/start`` → ``data.debugger_port`` (a new port each
  time; ~11 s on Windows, under 1 s on a Mac); ``POST /stores/stop``.
- **Signed out differs per system.** On Windows every call still
  answers 200 with EMPTY lists, so ``/accounts`` (7.2+) is what tells
  "signed out" from "no stores". On a Mac the API is not served at all
  until the user signs in, and there is no ``/accounts``: a running
  client without an API IS the signed-out state there.
- Starting an open store answers 409 and no port (never attaches), and
  a store opened by hand has no debugging port, so an open store is
  closed and started again (``reopens_hand_opened``). A Mac refuses to
  close a store the API did not open; the user is asked to close it.
- An opened store shows only a check page first (``feikua_cdp``).

R8, known issue (not detected): when the client is signed in to another
account than the saved one, stores that account cannot see fail with
STORE_NOT_FOUND. One account per machine: the API's "current account"
is one switch for the whole client, not a per-call argument.
"""

from __future__ import annotations

import asyncio
import logging
import ntpath

from app.browser import mac_app_locator as _mac_locator
from app.browser.adapters import (
    feikua_cdp as cdp,
    feikua_login as login,
    feikua_process as process,
)
from app.browser.base import BrowserSessionInfo
from app.browser.inject.client import OpenedStore, StoreRef
from app.browser.inject.engine import ClientFactory, InjectCdpBackend
from app.browser.inject.errors import (
    ClientNotRunning,
    InjectError,
    LoginRequired,
    StoreNotFound,
    StoreUnavailable,
    UnsupportedPlatform,
)
from app.browser.local_api_client import LocalApiClient
from app.browser.vendors import (
    CARDINALITY_SINGLE,
    CLIENT_LOCAL_API,
    KIND_ANTIDETECT,
    PICKER_GENERIC,
    PROFILES_LOGIN,
    BrowserVendorSpec,
    VendorCredentialField,
    VendorDocsLink,
)
from app.browser.win_app_locator import locate as locate_win_app
from app.browser.ziniao_utils import get_platform
from app.config import VIBE_SELLER_DIR

logger = logging.getLogger(__name__)

_LOCALHOST = '127.0.0.1'
_SUPPORTED_PLATFORMS = frozenset({'windows', 'wsl', 'mac'})

# After launching the client: how long its API may take to come up.
_LAUNCH_POLL_ATTEMPTS = 15
_LAUNCH_POLL_DELAY_S = 2.0
# A client that is already up (or just came up) restores its session a
# few seconds after it starts; before that it looks signed out.
_SESSION_POLL_ATTEMPTS = 8
_SESSION_POLL_DELAY_S = 1.0
# After closing a store: how long until the client lists it as closed.
_STOP_POLL_ATTEMPTS = 10
_STOP_POLL_DELAY_S = 1.0

MAC_SIGN_IN_HINT = (
    '飞跨浏览器还没有登录。请在这台 Mac 上打开飞跨客户端，用「团队成员'
    '登录」登录，然后重试。/ Feikua is not signed in. Open the Feikua '
    'client on this Mac, sign in, then retry.'
)
STORE_NOT_FOUND_TEXT = (
    '飞跨里找不到这个店铺：可能被删了，或者没有授权给当前登录的账号。'
    '/ Feikua does not know this store: deleted, or not visible to the '
    'signed-in account.'
)
STORE_BUSY_TEXT = (
    '这个店铺已经在飞跨里手动打开了，Vibe Seller 没法接管。请先在飞跨里'
    '关闭这个店铺的窗口，然后重试。/ This store is already open in '
    'Feikua. Close its window there, then retry.'
)


class FeikuaClient(LocalApiClient):
    """Drives the real 飞跨 client through its local HTTP API."""

    vendor_key = 'feikua'
    api_port = process.DEFAULT_PORT
    list_path = f'{process.API_PREFIX}/stores'
    open_path = f'{process.API_PREFIX}/stores/start'
    close_path = f'{process.API_PREFIX}/stores/stop'
    P_ACCOUNTS = f'{process.API_PREFIX}/accounts'
    # A start waits for the kernel (11 s seen; a kernel download or a
    # slow machine takes longer).
    request_timeout_s = 90.0

    def __init__(self, browser_config: dict | None = None):
        super().__init__(browser_config)
        self._creds = login.Credentials(
            team_name=str(self._cfg.get('feikua_team_name') or '').strip(),
            username=str(self._cfg.get('feikua_username') or '').strip(),
            password=str(self._cfg.get('feikua_password') or ''),
        )

    # ── shapes ──────────────────────────────────────────────────────

    def open_request(self, ref: str) -> tuple[str, dict | None]:
        return self.open_path, {'shop_id': str(ref)}

    def close_request(self, ref: str) -> tuple[str, dict | None]:
        return self.close_path, {'shop_id': str(ref)}

    def parse_stores(self, payload) -> list[StoreRef]:
        """``data.stores`` → StoreRefs, bound by the stable shop_id."""
        out = []
        for row in _data(payload).get('stores') or []:
            shop_id = str(row.get('shop_id') or '')
            if not shop_id:
                continue
            name = str(row.get('shop_name') or shop_id)
            out.append(StoreRef(name=name, remote_env=name, ref=shop_id))
        return out

    def parse_opened(self, payload) -> OpenedStore:
        try:
            port = int(_data(payload).get('debugger_port') or 0)
        except (TypeError, ValueError):
            port = 0
        if not port:
            raise StoreUnavailable('飞跨打开了店铺，但没有返回调试端口。')
        return OpenedStore(_LOCALHOST, port)

    def is_logged_out(self, status: int, payload) -> bool:
        """An EMPTY account list (Windows), or an account that signed
        out while a store was starting."""
        data = _data(payload)
        return (
            data.get('accounts') == []
            or data.get('reason') == 'ACCOUNT_CHANGED_OR_LOGGED_OUT'
        )

    def map_error(self, status: int, payload) -> InjectError | None:
        """Any refusal, in 飞跨's own words. The words are only shown,
        never matched: the Windows client answers in English, the Mac
        one in Chinese."""
        if isinstance(payload, dict) and payload.get('code') == 0:
            return None
        msg = str(payload.get('msg') or '') if isinstance(payload, dict) else ''
        return StoreUnavailable(f'飞跨: {msg or f"HTTP {status}"}')

    # ── running ─────────────────────────────────────────────────────

    async def discover_port(self) -> int | None:
        return await process.find_api_port(self._base)

    async def ensure_running(self) -> None:
        """Find the API, starting the client when it is not up.

        A pinned ``api_port`` (tests, an operator's setup) is only
        probed. On a Mac "running but no API" means signed out.
        """
        if self._port is not None:
            if not await process.api_answers(self._base, self._port):
                raise ClientNotRunning(
                    f'the 飞跨 API on port {self._port} is not answering'
                )
            return
        self._port = await self.discover_port()
        if self._port is not None:
            return
        if get_platform() == 'mac':
            await self._ensure_running_mac()
        else:
            await self._ensure_running_win()

    async def _ensure_running_mac(self) -> None:
        located = await asyncio.to_thread(
            _mac_locator.locate,
            process.mac_app_descriptor(),
            (self._cfg.get('client_path') or '').strip() or None,
        )
        if located is None:
            raise ClientNotRunning(
                _mac_locator.not_found_message(process.mac_app_descriptor())
            )
        if await asyncio.to_thread(process.mac_client_running, located):
            # Maybe started a moment ago: give its session time.
            found = await self._poll_for_port(
                _SESSION_POLL_ATTEMPTS, _SESSION_POLL_DELAY_S
            )
        else:
            await asyncio.to_thread(_mac_locator.launch, located)
            found = await self._poll_for_port(
                _LAUNCH_POLL_ATTEMPTS, _LAUNCH_POLL_DELAY_S
            )
        if found:
            return
        if await asyncio.to_thread(process.mac_client_running, located):
            # Nothing Vibe Seller has stored can sign a Mac in, so this
            # is final until the user does.
            raise LoginRequired(MAC_SIGN_IN_HINT)
        raise ClientNotRunning(f'could not start {located.app_path}')

    async def _ensure_running_win(self) -> None:
        exe = await asyncio.to_thread(
            locate_win_app,
            process.FEIKUA_WIN_APP,
            configured_path=self._cfg.get('client_path'),
        )
        if exe is None:
            raise ClientNotRunning(
                'could not find the 飞跨 client — install it from '
                'feikua.net, or save its install path in Settings.'
            )
        # Round 2 clears a half-dead service (alive, no API), beside
        # which a launch is a single-instance no-op.
        for attempt in range(2):
            if attempt and not await asyncio.to_thread(
                process.stop_service, ntpath.dirname(exe.exe_path)
            ):
                break
            if not await asyncio.to_thread(
                process.launch_service, exe.exe_path
            ):
                break
            if await self._poll_for_port(
                _LAUNCH_POLL_ATTEMPTS, _LAUNCH_POLL_DELAY_S
            ):
                return
        raise ClientNotRunning(
            f'could not start the 飞跨 client at {exe.exe_path} '
            f'(located via {exe.hint})'
        )

    async def _poll_for_port(self, attempts: int, delay: float) -> bool:
        for _ in range(attempts):
            await asyncio.sleep(delay)
            self._port = await self.discover_port()
            if self._port is not None:
                return True
        return False

    # ── signed in ───────────────────────────────────────────────────

    async def is_logged_in(self) -> bool:
        """Ask ``/accounts``; a client without that route (every Mac,
        Windows before 7.2) is served only what it can answer."""
        try:
            await self.api_call('GET', self.P_ACCOUNTS)
        except LoginRequired:
            return False
        return True

    async def ensure_logged_in(self) -> None:
        for attempt in range(_SESSION_POLL_ATTEMPTS):
            if attempt:
                await asyncio.sleep(_SESSION_POLL_DELAY_S)
            if await self.is_logged_in():
                state = await asyncio.to_thread(
                    login.load_login_state, VIBE_SELLER_DIR
                )
                await asyncio.to_thread(state.record_signed_in_by_user)
                return
        state = await asyncio.to_thread(login.load_login_state, VIBE_SELLER_DIR)
        profile = login.sign_in_profile(
            VIBE_SELLER_DIR, self._creds, wsl=get_platform() == 'wsl'
        )
        await login.auto_login(self._creds, state, profile, self.is_logged_in)

    async def list_stores(self) -> list[StoreRef]:
        """An empty list counts only when an account is signed in."""
        stores = await super().list_stores()
        if not stores and not await self.is_logged_in():
            raise LoginRequired()
        return stores

    # ── open ────────────────────────────────────────────────────────

    async def _is_running(self, ref: str) -> bool:
        """The store's state in the client's list; a store that is not
        listed does not exist for this account."""
        path, body = self.list_request(0)
        status, payload = await self.api_call(self.list_method, path, body)
        err = self.map_error(status, payload)
        if err is not None:
            raise err
        rows = _data(payload).get('stores') or []
        for row in rows:
            if str(row.get('shop_id')) == str(ref):
                return row.get('status') != 'idle'
        if not rows and not await self.is_logged_in():
            raise LoginRequired()
        raise StoreNotFound(STORE_NOT_FOUND_TEXT)

    async def open_store(self, ref: str) -> OpenedStore:
        """Start the store; one that is already open is closed first
        (an open store never reports its debugging port)."""
        if await self._is_running(ref):
            await self.close_store(ref)
            for _ in range(_STOP_POLL_ATTEMPTS):
                if not await self._is_running(ref):
                    break
                await asyncio.sleep(_STOP_POLL_DELAY_S)
        path, body = self.open_request(ref)
        status, payload = await self.api_call(self.open_method, path, body)
        if status == 409:
            raise StoreUnavailable(STORE_BUSY_TEXT)
        err = self.map_error(status, payload)
        if err is not None:
            raise err
        return self.parse_opened(payload)

    async def after_open(self, opened: OpenedStore) -> None:
        await cdp.enter_store(opened)


def _data(payload) -> dict:
    """The envelope's ``data`` object ({} for anything else)."""
    data = payload.get('data') if isinstance(payload, dict) else None
    return data if isinstance(data, dict) else {}


# ── the vendor declaration ───────────────────────────────────────────


def make_client(browser_config: dict) -> FeikuaClient:
    """Build the real client (tests swap this seam for a fake)."""
    return FeikuaClient(browser_config)


_DOCS_ZH = 'https://docs.vibe-sellers.com/feikua/'
_DOCS_EN = 'https://docs.vibe-sellers.com/en/feikua/'

FEIKUA_VENDOR = BrowserVendorSpec(
    key='feikua',
    display_name_en='Feikua',
    display_name_zh='飞跨浏览器',
    kind=KIND_ANTIDETECT,
    platforms=_SUPPORTED_PLATFORMS,
    account_cardinality=CARDINALITY_SINGLE,
    credential_fields=(
        VendorCredentialField('team_name', 'settings.feikuaTeamName'),
        VendorCredentialField('username', 'settings.feikuaUsername'),
        VendorCredentialField(
            'password', 'settings.feikuaPassword', secret=True
        ),
    ),
    lists_profiles=True,
    profiles_scope=PROFILES_LOGIN,
    picker_kind=PICKER_GENERIC,
    client_kind=CLIENT_LOCAL_API,
    i18n_prefix='vendors.feikua.',
    docs={
        'setup': VendorDocsLink('feikuaSetup', zh=_DOCS_ZH, en=_DOCS_EN),
        'errors': VendorDocsLink(
            topic='feikuaErrors',
            zh='https://docs.vibe-sellers.com/feikua/#常见提示--报错',
            en=(
                'https://docs.vibe-sellers.com/en/feikua/'
                '#common-messages--errors'
            ),
        ),
        'one_account': VendorDocsLink(
            topic='feikuaOneAccount',
            zh='https://docs.vibe-sellers.com/feikua/#一台机器只支持一个账号',
            en=(
                'https://docs.vibe-sellers.com/en/feikua/'
                '#one-feikua-account-per-machine'
            ),
        ),
    },
    client_factory=make_client,
    win_app=process.FEIKUA_WIN_APP,
    client_path_setting='feikua_client_path',
    reopens_hand_opened=True,
    draw_while_hidden=True,
    login_notes=(
        'the user saves the account and password in the Feikua client under '
        '「编辑店铺」 (「店铺账号」, 「店铺密码」) and the 2FA key under '
        '「店铺管理 → 二步验证」, then the store has to be opened again. On '
        'macOS the script can press the hosted passkey only while the screen '
        'is unlocked and when macOS allows Vibe Seller to control the '
        'computer (Accessibility): name both when it could not. A page '
        'saying 「该网站暂不支持访问」 is not a login problem: the Feikua '
        'account needs real-name verification to open that website.'
    ),
    # Store profiles, kernels and config live under ``feikua`` on both
    # systems; the main window's and the service's own data beside it.
    private_paths=(
        '~/AppData/Local/feikua',
        'Feikua_Browser',
        'Feikua_Service',
        'FeikuaBrowser',
    ),
    local_ports=(process.DEFAULT_PORT,),
)


class FeikuaBackend(InjectCdpBackend):
    """Route-B backend for the 飞跨 anti-detect browser."""

    def __init__(self, client_factory: ClientFactory | None = None):
        super().__init__(client_factory or (lambda cfg: make_client(cfg)))

    async def start(self, browser_config: dict) -> BrowserSessionInfo:
        platform = get_platform()
        if platform not in FEIKUA_VENDOR.platforms:
            names = '/'.join(sorted(FEIKUA_VENDOR.platforms))
            raise UnsupportedPlatform(
                f'feikua supports {names}; this machine is {platform}'
            )
        return await super().start(browser_config)
