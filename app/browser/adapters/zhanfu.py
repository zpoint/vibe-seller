"""站斧 (Zhanfu) — a local-API anti-detect browser backend (Ziniao-owned).

站斧's Windows/macOS client serves its automation API on
``http://127.0.0.1:<httpport>`` **on every normal launch** (verified
live on client 5.3.19 — no Ziniao-style web_driver relaunch: the
``--run_type=web_driver`` flags of the official automation docs change
nothing observable on this client line), so this vendor is a
:class:`~app.browser.local_api_client.LocalApiClient` subclass: no GUI
injection and no Node inspector for ANY flow (R2), login included — an
expired session is auto-logged-in through the client's own OFFICIAL
``Login`` action with the stored account + password (the BitBrowser
design; see :mod:`app.browser.adapters.zhanfu_login` for the refusal
policy that keeps the account off the 5-wrong-passwords lockout).

Facts pinned by the live probe (2026-12-10, client 5.3.19; shapes
mirrored in this module's contract fixture):

- The port lives in ``%APPDATA%\\ZhanFu\\Http.ini`` and the client
  REWRITES it on every change — including the foreign-holder
  fallback — so file discovery is always current. The client is
  Electron single-instance (a launch while running is a no-op), so
  ``ensure_running`` keeps the bounded stop-ours-then-relaunch
  recovery round.
- The envelope is ``POST /`` with
  ``{"action", "module": "WebDriverModule", "args": "<JSON string>",
  "browserId": "<string>"}``; ``ret`` 200 covers business failures —
  ``returnObj.success`` is the verdict. Types are strict: the
  ``mall_id`` rides as a STRING.
- Logged out: ``GetBrowserList`` answers ``success:true`` with
  ``data: null`` (vs ``data: {total: 0, ...}`` for a member with no
  authorised store); ``OpenBrowser`` deceptively answers ``true``
  even logged out — the webdriver poll decides.
- Open is two-step: ``OpenBrowser`` (attach-or-spawn; reopening an
  open store answers the SAME ``WebDriverPort`` — the ATTACH
  contract), then poll ``GetBrowserWebDriver`` until it carries the
  kernel's CDP port (Chromium). A store that never comes up keeps
  answering ``success:false 超时未获取到`` → bounded retries, then
  STORE_NOT_FOUND.
- **``GetBrowserWebDriver`` must never be a state probe**: on a
  settled-closed store it blocks ~30 s, and a call racing a close was
  observed bringing the store back alive. ``env_was_open`` therefore
  reads the PROCESS table instead (the kernel carries
  ``--browser_id=<mall_id>``).
- ``CloseBrowser`` answers ``ret:200`` with NO returnObj — it
  "succeeds" unconditionally. From a settled open it closes the
  kernel and it stays closed; **a close during the store-check page
  can leave the kernel alive / let it come back** → ``close_store``
  verifies the kernel process is gone (only for a store THIS client
  opened) and retries the close, bounded.
- The first page after open is an extension check.html store-check
  tab; the store page opens beside it → ``after_open``
  (:mod:`app.browser.adapters.zhanfu_cdp`) waits and focuses it.
- Kernels live under ``%LOCALAPPDATA%\\zhanfubrowser``; the list
  rows carry NO kernel field, so a non-Chromium kernel is refused at
  open by the engine's CDP identity check, like HubStudio.
- No plan/API gate was observed (a plain member account lists and
  opens): the API is on by default.

R8, known issue (not detected): if the client is signed into
ANOTHER account behind our back, bound stores fail with
STORE_NOT_FOUND (the ``mall_id`` no longer exists for that login).
"""

from __future__ import annotations

import asyncio
import json
import logging

from app.browser.adapters import zhanfu_cdp, zhanfu_login as login
from app.browser.adapters.zhanfu_process import (  # noqa: F401
    HTTP_INI_NAME,
    ZHANFU_WIN_APP,
    api_answers,
    client_httpport_from_argv,
    client_listener_ports,
    client_main_pid,
    kernel_browser_id_running,
    kill_kernel_tree,
    launch_exe,
    launch_mac,
    locate_and_launch,
    mac_app_descriptor,
    pick_free_port,
    read_httpport,
    resolve_http_ini,
    stop_processes_mac,
    stop_processes_win,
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
from app.browser.ziniao_utils import get_platform
from app.config import VIBE_SELLER_DIR

logger = logging.getLogger(__name__)

_LOCALHOST = '127.0.0.1'

# The launch poll: after starting the exe, discovery is re-run this
# often for this long (a cold start takes a few seconds; the client
# writes Http.ini once its HTTP child binds).
_LAUNCH_POLL_ATTEMPTS = 15
_LAUNCH_POLL_DELAY_S = 2.0

# The webdriver poll inside open_store: GetBrowserWebDriver answers
# the port once the kernel is up; a store that never comes up makes
# each answer cost ~30 s server-side, so a small number of attempts
# bounds the wait (a slow kernel download still fits; a bogus id
# never does).
_WEBDRIVER_ATTEMPTS = 3
_WEBDRIVER_RETRY_DELAY_S = 1.0

# close_store's verification: rounds of (close → settle → check).
_CLOSE_ROUNDS = 3
_CLOSE_SETTLE_S = 3.0

_SUPPORTED_PLATFORMS = frozenset({'windows', 'wsl', 'mac'})

#: The open-flow verdict (recorded live): OpenBrowser answers a bare
#: ``true`` even for a bogus id, and a store that never comes up makes
#: GetBrowserWebDriver answer ``超时未获取到`` — this is what the task
#: layer shows for it.
STORE_NOT_FOUND_TEXT = (
    '站斧里找不到这个店铺，或它一直没能打开：可能被删了，或者不在'
    '当前登录账号的可授权范围内。/ Zhanfu does not know this store, '
    'or it never came up: deleted, or not visible to the signed-in '
    'account.'
)

# ── the client ───────────────────────────────────────────────────────


class ZhanfuClient(LocalApiClient):
    """Drives the real 站斧 client through its local HTTP API."""

    # ── the LocalApiClient uniform parts ────────────────────────────
    vendor_key = 'zhanfu'
    # Every port is dynamic (Http.ini records the live one), so there
    # is no fixed default: discovery is the only source.
    api_port = 0
    discovery = 'file'  # discover_port overrides: Http.ini is an INI
    auth = 'none'
    # All actions POST to the root with the action envelope.
    list_method = 'POST'
    list_path = '/'
    open_method = 'POST'
    open_path = '/'
    close_method = 'POST'
    close_path = '/'
    # The server child allows 16 concurrent deals / 64 connections;
    # no per-second limit is documented — this only spaces pages.
    min_interval_s = 0.2
    connect_timeout_s = 5.0
    # GetBrowserWebDriver blocks ~30 s server-side before answering
    # 超时未获取到 — the request timeout must outlive that.
    request_timeout_s = 40.0

    #: GetBrowserList's page size (page is 1-based, limit ≤ this).
    LIST_PAGE_SIZE = 100

    def __init__(self, browser_config: dict | None = None):
        super().__init__(browser_config)
        # Stored account + password (zhanfu_username/_password), the
        # persisted login policy under VIBE_HOME, the ref THIS client
        # opened (close_store verifies only its own opens), and the
        # located install dir for the recovery round's identity check.
        self._login_username = str(self._cfg.get('zhanfu_username') or '')
        self._login_password = str(self._cfg.get('zhanfu_password') or '')
        self._login_state = login.load_login_state(VIBE_SELLER_DIR)
        self._opened_ref: str | None = None
        self._located_install = ''

    # ── the action envelope ─────────────────────────────────────────

    def _envelope(
        self, action: str, args: dict | None = None, browser_id: str = ''
    ) -> dict:
        """One action body: args is a JSON STRING, browserId a top-level
        STRING (types are strict — 字符型传数字会不通, verified)."""
        body: dict = {
            'action': action,
            'module': 'WebDriverModule',
            'args': json.dumps(args or {}),
        }
        if browser_id:
            body['browserId'] = str(browser_id)
        return body

    # ── the LocalApiClient vendor parts ─────────────────────────────

    def list_request(self, page: int) -> tuple[str, dict | None]:
        """GetBrowserList, 1-based ``page`` of LIST_PAGE_SIZE rows."""
        return (
            self.list_path,
            self._envelope(
                'GetBrowserList',
                {'page': page + 1, 'limit': self.LIST_PAGE_SIZE},
            ),
        )

    def open_request(self, ref: str) -> tuple[str, dict | None]:
        return (
            self.open_path,
            self._envelope(
                'OpenBrowser',
                {
                    'isDownLoadConfirm': False,
                    'isOpenMallIndex': True,
                    'isSwitchDynamicNetwork': False,
                },
                ref,
            ),
        )

    def close_request(self, ref: str) -> tuple[str, dict | None]:
        # The documented body carries an EMPTY args string.
        return (
            self.close_path,
            {
                'action': 'CloseBrowser',
                'module': 'WebDriverModule',
                'args': '',
                'browserId': str(ref),
            },
        )

    def next_page(self, payload, page: int) -> int | None:
        """Continue while the documented ``page_count`` says pages
        remain (``total``/rows as the fallback when it is missing)."""
        data = ((payload or {}).get('returnObj') or {}).get('data') or {}
        page_count = data.get('page_count')
        if isinstance(page_count, int) and page_count > page + 1:
            return page + 1
        rows = data.get('mall_list') or []
        total = data.get('total')
        if (
            not isinstance(page_count, int)
            and isinstance(total, int)
            and len(rows) >= self.LIST_PAGE_SIZE
            and (page + 1) * self.LIST_PAGE_SIZE < total
        ):
            return page + 1
        return None

    def parse_stores(self, payload) -> list[StoreRef]:
        """GetBrowserList's ``mall_list`` → StoreRefs.

        ``ref`` is the ``mall_id`` (the stable id a store binds and
        reopens by, as a STRING in every action); the display carries
        the id and the mall's own name. Every row is ``available=True``:
        the list carries NO kernel field, so a non-Chromium kernel is
        refused at open with ``UnsupportedKernel`` instead of greyed
        out here. Nothing else is copied off a row (R4).
        """
        rows = ((payload or {}).get('returnObj') or {}).get('data') or {}
        out: list[StoreRef] = []
        for m in rows.get('mall_list') or []:
            mall_id = m.get('mall_id')
            if mall_id in (None, ''):
                continue
            name = str(m.get('mall_name') or mall_id)
            out.append(
                StoreRef(
                    name=name,
                    platform=str(m.get('platform_name') or ''),
                    remote_env=f'#{mall_id} {name}',
                    ref=str(mall_id),
                    available=True,
                )
            )
        return out

    def is_logged_out(self, status: int, payload) -> bool:
        """True for the logged-out shape (verified live).

        A logged-out GetBrowserList answers ``success:true`` with
        ``data: null`` — logged in with zero stores it is
        ``data: {total: 0, ...}``. Only this action's shape counts:
        every other action keeps its own (often deceptive) body.
        """
        if not isinstance(payload, dict):
            return False
        if payload.get('action') != 'GetBrowserList':
            return False
        ro = payload.get('returnObj')
        return (
            isinstance(ro, dict)
            and ro.get('success') is True
            and ro.get('data') is None
        )

    def map_error(self, status: int, payload) -> InjectError | None:
        """A non-success vendor payload → the shared taxonomy (R3).

        ``ret:400`` is the malformed-request path; a ``success:false``
        ``returnObj`` carries the vendor's own message (recorded:
        ``超时未获取到``, ``未找到店铺或请求失败``). OpenBrowser's
        ``returnObj:true`` is NOT an error — it lies (verified) — so
        it never maps.
        """
        if not isinstance(payload, dict):
            return None
        if payload.get('ret') == 400:
            return StoreUnavailable('站斧: 异常请求 (ret=400)')
        ro = payload.get('returnObj')
        if isinstance(ro, dict) and ro.get('success') is False:
            msg = str(ro.get('msg') or '')
            if msg:
                return StoreUnavailable(f'站斧: {msg}')
        return None

    # ── port discovery: the client's own Http.ini ───────────────────

    async def discover_port(self) -> int | None:
        """The port the client's API answers on, from three read-only
        sources in order — every candidate is VERIFIED with a
        GetBrowserList probe (a stale record must never dial a foreign
        holder; a JSON body echoing our action is the API):

        1. ``Http.ini`` — the client's own record, rewritten on every
           port change (always-on-API builds);
        2. the RUNNING client's ``--httpport=N`` argv (survives our
           server restarts);
        3. the running client main's OWN listeners — the fallback for
           a client that silently moved off its asked-for port
           (recorded live on Windows).
        """
        ini = await resolve_http_ini()
        if ini:
            port = await asyncio.to_thread(read_httpport, ini)
            if port and await api_answers(self._base, port):
                return port
        argv_port = await asyncio.to_thread(client_httpport_from_argv)
        if argv_port and await api_answers(self._base, argv_port):
            return argv_port
        pid = await asyncio.to_thread(client_main_pid)
        if pid is not None:
            for port in await asyncio.to_thread(client_listener_ports, pid):
                if await api_answers(self._base, port):
                    return port
        return None

    # ── the InjectClient contract (vendor overrides) ───────────────

    async def ensure_running(self) -> None:
        """Find the API; when it is not being served, bring the ONE
        client up serving it (the 紫鸟 model, user decision).

        An explicitly configured ``api_port`` (tests, a pinned
        setup) pins the whole machinery. Otherwise:

        - discovery (Http.ini → argv → the client's own listeners)
          answers → done, the client is never touched;
        - nothing answers → if the client is RUNNING without an API
          (a build whose normal launch serves none — the current mac
          5.2.15), QUIT it first (only the located install's own
          processes, identity by install path — a launch beside a
          running instance is a single-instance NO-OP; the user's
          normally-opened client closes once, like 紫鸟);
        - relaunch with the official automation flags on a free port
          WE pick, then poll discovery; ONE bounded recovery round
          for a half-dead client (main alive, API gone)."""
        if self._port is not None:
            path, body = self.list_request(0)
            try:
                await self.api_call(self.list_method, path, json_body=body)
            except ClientNotRunning:
                raise ClientNotRunning(
                    f'the 站斧 local API on port {self._port} is not answering'
                ) from None
            except InjectError:
                pass  # the API answered — it is running
            return
        port = await self.discover_port()
        if port is not None:
            self._port = port
            return
        # A running client without a serving API must be quit first
        # (single-instance): our launch alone would be a no-op.
        running = await asyncio.to_thread(client_main_pid)
        if running is not None and await self._stop_client_processes():
            logger.info(
                'zhanfu: the running client served no API — quit it '
                '(install-identity) for a flagged relaunch'
            )
            await asyncio.sleep(2)
        await self.launch_client()
        if await self._poll_for_port():
            return
        if await self._stop_client_processes():
            await self.launch_client()
            if await self._poll_for_port():
                return
        raise ClientNotRunning(
            'the 站斧 client did not come up within '
            f'{_LAUNCH_POLL_ATTEMPTS * _LAUNCH_POLL_DELAY_S:.0f} s of '
            'launching it'
        )

    async def _poll_for_port(self) -> bool:
        """Poll discovery until a port answers (bounded)."""
        for _ in range(_LAUNCH_POLL_ATTEMPTS):
            await asyncio.sleep(_LAUNCH_POLL_DELAY_S)
            port = await self.discover_port()
            if port is not None:
                self._port = port
                return True
        return False

    async def _stop_client_processes(self) -> bool:
        """Stop the located install's own client processes (best
        effort; True when something was stopped). Identity rule: a
        process counts as ours only when its executable lives under
        the install we located. Without a located install there is
        nothing we can prove ours: False, and the caller fails
        without killing."""
        install = getattr(self, '_located_install', '')
        if not install:
            return False
        if get_platform() == 'mac':
            return await asyncio.to_thread(stop_processes_mac, install)
        return await asyncio.to_thread(stop_processes_win, install)

    async def launch_client(self) -> None:
        """Locate the exe/bundle and launch it detached (the test
        seam: patched so tests never launch the real client). The
        body lives in :mod:`app.browser.adapters.zhanfu_process`
        (:func:`locate_and_launch` / :func:`launch_mac`); the located
        install dir is remembered here for the recovery round's
        identity check."""
        port = await asyncio.to_thread(pick_free_port)
        if get_platform() == 'mac':
            self._located_install = await launch_mac(
                (self._cfg.get('client_path') or '').strip(), port
            )
            return
        self._located_install = await locate_and_launch(
            self._cfg.get('client_path'), port
        )

    async def ensure_logged_in(self) -> None:
        """Auto-login a logged-out client through the OFFICIAL ``Login``
        action (the BitBrowser design, minus the inspector: the local
        API is the login surface — R2). The ONE place auto-login runs:

        1. already signed in → return (and lift every refusal);
        2. classify the refusal first (the saved pair already failed,
           a device conflict, ping-pong) → LOGIN_REQUIRED, never a
           loop and never a fifth burned lockout try;
        3. otherwise ONE ``Login`` attempt with the persisted isboss
           flag; a no-counter wrong-creds failure may be a wrong FLAG
           → exactly one flip (persisted when it works), a counter
           shape never retries;
        4. ANY well-formed refusal is PERSISTED against the saved
           pair (only transport failures stay unpersisted), and the
           hint follows the msg's SHAPE — the wrong-credentials marks
           get the re-enter advice, anything else (a rate limit, a
           lock) the neutral auto-login-paused advice;
        5. success is decided by the API, never assumed.
        """
        if await self.is_logged_in():
            self._login_state.record_signed_in()
            return
        creds = self._login_state.creds_key(
            self._login_username, self._login_password
        )
        refusal = self._login_state.refuse_auto_login(creds)
        if refusal == 'wrong-credentials':
            # The recorded msg decides the fix hint (wrong-credentials
            # shape vs a neutral rate-limit/lock reply).
            raise LoginRequired(
                login.compose_login_failure(
                    self._login_state.wrong_credentials_msg()
                )
            )
        if refusal is not None:  # kick or ping-pong — never loop
            self._login_state.record_kick()
            raise LoginRequired(login.KICK_HINT)
        if not (self._login_username and self._login_password):
            raise LoginRequired(login.NO_CREDENTIALS_HINT)
        user = self._login_state.user_key(self._login_username)
        isboss = self._login_state.isboss(user)
        ok, msg = await self._login_action(isboss)
        if (
            not ok
            and login.is_wrong_credentials(msg)
            and not login.has_lockout_counter(msg)
        ):
            # The no-counter shape: the FLAG may be wrong — one flip.
            ok, msg = await self._login_action(not isboss)
            if ok:
                self._login_state.record_isboss(not isboss, user)
        if not ok:
            if msg:
                # ANY well-formed vendor refusal (a msg came back)
                # persists against the saved pair: an unknown shape
                # (e.g. an account-locked message) must not be retried
                # on every task start — only re-saving the account or
                # a sign-in we did not do re-enables an attempt.
                self._login_state.record_wrong_credentials(creds, msg)
                raise LoginRequired(login.compose_login_failure(msg))
            # A transport failure (no JSON / ret!=200): retrying later
            # is safe — nothing was refused.
            raise LoginRequired(login.AUTO_LOGIN_FAILED_PREFIX)
        # Decided by the API, never assumed from the Login response.
        if not await self.is_logged_in():
            raise LoginRequired(login.AUTO_LOGIN_FAILED_PREFIX)
        self._login_state.record_auto_login()
        self._login_state.record_signed_in()

    async def _login_action(self, isboss: bool) -> tuple[bool, str]:
        """One official ``Login`` attempt → (success, msg).

        The credentials ride THIS one request body and nowhere else;
        the shared response path never logs payloads (R4). The msg is
        站斧's own text (the lockout counter is not a credential) and
        may be surfaced to the user."""
        status, payload = await self.api_call(
            'POST',
            '/',
            json_body=self._envelope(
                'Login',
                {
                    'username': self._login_username,
                    'password': self._login_password,
                    'isboss': isboss,
                },
            ),
        )
        if not isinstance(payload, dict):
            return False, ''  # transport-shaped: never persisted
        ro = payload.get('returnObj')
        if not isinstance(ro, dict):
            return False, ''  # a malformed answer, not a refusal
        return bool(ro.get('success')), str(ro.get('msg') or '')

    async def env_was_open(self, ref: str) -> bool:
        """Whether the store's kernel was ALREADY running (the C4
        attach signal; open ATTACHES — verified: reopening an open
        store answers the same WebDriverPort).

        The process truth, never GetBrowserWebDriver (it can block
        ~30 s and was observed racing a close into a relaunch): the
        kernel's command line carries ``--browser_id=<mall_id>``.
        True/False from the process table; RAISE when the check
        cannot answer (the engine then treats the env as NOT ours).
        """
        running = await asyncio.to_thread(kernel_browser_id_running, ref)
        if running is None:
            raise StoreUnavailable(
                'could not check whether the 站斧 store kernel is '
                'running (the process query failed)'
            )
        return running

    async def open_store(self, ref: str) -> OpenedStore:
        """OpenBrowser (attach-or-spawn), then poll GetBrowserWebDriver.

        OpenBrowser answers ``returnObj:true`` even for a bogus id
        (verified live), so the ONLY verdict is the webdriver poll:
        the kernel answers its ``WebDriverPort`` (the CDP port,
        Chromium — verified) once it is up; a store that never comes
        up keeps answering the fast no-port shape / ``success:false
        超时未获取到`` → bounded retries, then STORE_NOT_FOUND.

        Orphan self-heal (recorded live): a kernel orphaned by a close
        that raced an in-flight open flow wedges the store — the
        client answers no port forever while the kernel process lives,
        and no API call recovers it. When the poll is exhausted AND
        the kernel process exists, that orphan is killed (precise
        ``--browser_id`` identity; a fresh open over the killed
        profile was verified to work) and the whole open retried
        ONCE. A healthy hand-opened store never lands here: the client
        serves its port (attach, verified).
        """
        path, body = self.open_request(ref)
        status, payload = await self.api_call(
            self.open_method, path, json_body=body
        )
        err = self.map_error(status, payload)
        if err is not None:
            raise err
        for heal in (False, True):
            port = await self._poll_webdriver_port(ref)
            if port:
                self._opened_ref = str(ref)
                return OpenedStore(_LOCALHOST, port)
            if not heal:
                alive = await asyncio.to_thread(kernel_browser_id_running, ref)
                if alive is True:
                    logger.warning(
                        'open %s: the kernel process lives but the '
                        'client serves no port (an orphan from a close '
                        'that raced an open) — killing the orphan and '
                        'retrying the open once',
                        ref,
                    )
                    await asyncio.to_thread(kill_kernel_tree, ref)
                    path, body = self.open_request(ref)
                    await self.api_call(self.open_method, path, json_body=body)
                    continue
        raise StoreNotFound(STORE_NOT_FOUND_TEXT)

    async def _poll_webdriver_port(self, ref: str) -> int:
        """Poll GetBrowserWebDriver until it carries a WebDriverPort
        (0 when it never does within the bounded attempts)."""
        for attempt in range(1, _WEBDRIVER_ATTEMPTS + 1):
            status, payload = await self.api_call(
                self.open_method,
                self.open_path,
                json_body=self._envelope('GetBrowserWebDriver', None, ref),
            )
            port = self._webdriver_port(payload)
            if port:
                return port
            if attempt < _WEBDRIVER_ATTEMPTS:
                await asyncio.sleep(_WEBDRIVER_RETRY_DELAY_S)
        return 0

    @staticmethod
    def _webdriver_port(payload) -> int:
        """The ``WebDriverPort`` of a GetBrowserWebDriver answer (0
        when absent — the no-port shapes mean not-up-yet or closed)."""
        ro = (
            (payload or {}).get('returnObj')
            if isinstance(payload, dict)
            else None
        )
        if not isinstance(ro, dict):
            return 0
        try:
            return int(ro.get('WebDriverPort') or 0)
        except (TypeError, ValueError):
            return 0

    async def after_open(self, opened: OpenedStore) -> None:
        """Wait out the store-check tab, then focus the store page
        (:mod:`app.browser.adapters.zhanfu_cdp` — the engine runs this
        BEFORE the proxy, so the page it produces exists when the
        mux's startup cleanup keeps the env's last page)."""
        await zhanfu_cdp.wait_for_store_page(opened)

    async def close_store(self, ref: str) -> None:
        """CloseBrowser, VERIFIED (bounded retries + an orphan kill) —
        never raises.

        CloseBrowser answers ``ret:200`` with no returnObj, so it
        "succeeds" unconditionally; from a settled open it closes the
        kernel and it stays closed, but a close that races an
        in-flight open flow can ORPHAN the kernel (recorded live: the
        client drops the session, the kernel process lives on, and no
        API call recovers the store — every later open wedges). So for
        a store THIS client opened: close → settle → check the kernel
        process, retry while it lives; when the client provably cannot
        clear it, kill the orphan (precise ``--browser_id`` identity;
        a fresh open over the killed profile was verified to work). A
        check that cannot answer ends the retries (the close was
        sent). A store this client did not open gets the bare
        best-effort close.
        """
        try:
            for round_ in range(1, _CLOSE_ROUNDS + 1):
                path, body = self.close_request(ref)
                await self.api_call(self.close_method, path, json_body=body)
                if self._opened_ref != str(ref):
                    return
                if round_ == _CLOSE_ROUNDS:
                    break
                await asyncio.sleep(_CLOSE_SETTLE_S)
                alive = await asyncio.to_thread(kernel_browser_id_running, ref)
                if alive is not True:
                    return  # gone, or the check cannot answer
                logger.info(
                    'close_store(%s): the 站斧 kernel is still alive '
                    'after close round %d/%d — retrying',
                    ref,
                    round_,
                    _CLOSE_ROUNDS,
                )
            if self._opened_ref == str(ref):
                alive = await asyncio.to_thread(kernel_browser_id_running, ref)
                if alive is True:
                    logger.warning(
                        'close_store(%s): CloseBrowser could not clear '
                        'the kernel — killing the orphan (the client '
                        'no longer tracks it; a fresh open works)',
                        ref,
                    )
                    await asyncio.to_thread(kill_kernel_tree, ref)
        except Exception as e:  # cleanup must never raise
            logger.info('close_store(%s) failed (ignored): %s', ref, e)


# ── the vendor declaration ───────────────────────────────────────────


def make_client(browser_config: dict) -> ZhanfuClient:
    """Build the real client (tests swap this seam for a fake)."""
    return ZhanfuClient(browser_config)


# One login per machine (R8): the client is a single login per
# process (the official Login action switches accounts and closes
# every open store). The stored account + password auto-log-in an
# expired session (the BitBrowser design); a member (员工) account
# sees only the stores the boss authorized to it.
ZHANFU_VENDOR = BrowserVendorSpec(
    key='zhanfu',
    display_name_en='Zhanfu',
    display_name_zh='站斧',
    kind=KIND_ANTIDETECT,
    platforms=_SUPPORTED_PLATFORMS,
    account_cardinality=CARDINALITY_SINGLE,
    credential_fields=(
        VendorCredentialField('username', 'settings.zhanfuUsername'),
        VendorCredentialField(
            'password', 'settings.zhanfuPassword', secret=True
        ),
    ),
    lists_profiles=True,
    profiles_scope=PROFILES_LOGIN,
    picker_kind=PICKER_GENERIC,
    client_kind=CLIENT_LOCAL_API,
    i18n_prefix='vendors.zhanfu',
    login_notes=login.LOGIN_NOTES,
    docs={
        'setup': VendorDocsLink(
            topic='zhanfuSetup',
            zh='https://docs.vibe-sellers.com/zhanfu/',
            en='https://docs.vibe-sellers.com/en/zhanfu/',
        ),
        'errors': VendorDocsLink(
            topic='zhanfuErrors',
            zh='https://docs.vibe-sellers.com/zhanfu/#常见提示--报错',
            en=(
                'https://docs.vibe-sellers.com/en/zhanfu/'
                '#common-messages--errors'
            ),
        ),
        'one_account': VendorDocsLink(
            topic='zhanfuOneAccount',
            zh=('https://docs.vibe-sellers.com/zhanfu/#一台机器只支持一个账号'),
            en=(
                'https://docs.vibe-sellers.com/en/zhanfu/'
                '#one-zhanfu-login-per-machine'
            ),
        ),
    },
    client_factory=make_client,
    win_app=ZHANFU_WIN_APP,
    client_path_setting='zhanfu_client_path',
    # The task-agent guard (C3): the Electron userData dir
    # ('ZhanFu' — config.json, logs, the login session), the kernel
    # store ('zhanfubrowser' — every store's browser profile lives
    # under it, plus 'kernalv5' its kernel layout) — matched as whole
    # path segments, any location (the install dir is also 'ZhanFu').
    private_paths=('ZhanFu', 'zhanfubrowser', 'kernalv5'),
    # All local ports are DYNAMIC (the API port lives in Http.ini and
    # moves with the client; kernel/xray ports are per-launch), so
    # there is no fixed port to declare — the guard's generic CDP and
    # path rules cover the rest.
    local_ports=(),
)


class ZhanfuBackend(InjectCdpBackend):
    """Route-B backend for the 站斧 anti-detect browser."""

    def __init__(self, client_factory: ClientFactory | None = None):
        super().__init__(client_factory or (lambda cfg: make_client(cfg)))

    async def start(self, browser_config: dict) -> BrowserSessionInfo:
        platform = get_platform()
        supported = ZHANFU_VENDOR.platforms
        if platform not in supported:
            names = '/'.join(sorted(supported))
            raise UnsupportedPlatform(
                f'zhanfu supports {names}; this machine is {platform}'
            )
        return await super().start(browser_config)
