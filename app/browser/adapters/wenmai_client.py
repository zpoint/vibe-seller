"""Real Wenmai (稳卖) client: a textbook :class:`LocalApiClient`.

List / open / close talk to the client's own local HTTP API (Express,
port 3980, always running on a normal launch) with the vendor's
documented 0.5 s rate limit — the base class owns the request path,
the rate limiter, the pagination loop and the logged-out check; this
subclass is only the shapes (``list_request`` / ``open_request`` /
``close_request`` / ``next_page`` / ``parse_stores`` / ``parse_opened``
/ ``is_logged_out`` / ``map_error``).

Two things still need more than plain HTTP (R2 — the API cannot do
them), so two InjectClient hooks are overridden:

- ``ensure_logged_in``: the official API has no password login (the
  cloud login response is encrypted, and ``uploadToken`` needs a token
  we cannot obtain cleanly), so auto-login drives the client's own
  login page in its renderer through the shared Node inspector
  (:mod:`app.browser.win_inspector`) — the same technique as 悦互联.
- ``after_open``: a fresh env opens on a store-entry middle page whose
  打开店铺 button must be clicked over CDP before the agent starts.

``open_store`` returns the kernel's OWN debug endpoint (the ``selenium``
field): every Chromium kernel launches with ``--remote-debugging-port``,
including stores a person opened by hand, and opening an already-open
store returns the SAME pid and port — so no port injection and no
close/reopen are ever needed (unlike 悦互联 / Ziniao). A kernel whose
debug-port bind silently failed (the client can pick a port in a
Windows reserved range; closeEnv does not clear it) is recovered by
``open_store``: close, re-open, then kill exactly the kernel matching
all three of the port flag, the 稳卖 kernel exe path and this store's
env id — nothing else on the machine is ever touched.

API shapes verified live 2026-11-27 (client v5.1.0715). The official
docs are unreliable (they say 401 for logged-out; the real shapes are
in :meth:`is_logged_out`).

Credential schema: ``company`` (企业名称), ``username`` (企业用户名),
``password`` (企业密码) — enterprise login only; the phone tab has an
image captcha. One account per machine. The keys arrive in
``browser_config`` as the registry injects machine credentials,
``wenmai_<field>`` (see vendor_creds.inject_vendor_config); the spec's
field keys stay ``company`` / ``username`` / ``password`` (declared in
wenmai.py).
"""

import asyncio
from contextlib import asynccontextmanager
import logging
import time
from urllib.parse import urlsplit
import weakref

import aiohttp

from app.browser.adapters import wenmai_mac
from app.browser.adapters.wenmai_cdp import click_open_store
from app.browser.adapters.wenmai_dom import fill_enterprise_login_js
from app.browser.adapters.wenmai_win import WenmaiProcessLayer
from app.browser.inject.client import (
    UNAVAILABLE_NO_DEVICE,
    OpenedStore,
    StoreRef,
)
from app.browser.inject.errors import (
    AccountMismatch,
    CdpUnreachable,
    ClientNotRunning,
    InjectError,
    LoginRequired,
    StoreNotFound,
    StoreUnavailable,
    UnsupportedKernel,
)
from app.browser.local_api_client import LocalApiClient
from app.browser.mac_inspector import MacInspectorSession
from app.browser.win_inspector import (
    InspectorError,
    InspectorSession,
)
from app.browser.ziniao_utils import get_platform

logger = logging.getLogger(__name__)

_LOCALHOST = '127.0.0.1'

# A separate gate for driving the client's GUI (the inspector): a login
# polls for up to 30 s and must not hold the API gate hostage.
_GUI_LOCKS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _gui_lock() -> asyncio.Lock:
    """The per-loop lock serialising drives of the client's one window."""
    loop = asyncio.get_running_loop()
    lock = _GUI_LOCKS.get(loop)
    if lock is None:
        lock = _GUI_LOCKS[loop] = asyncio.Lock()
    return lock


def process_layer(config: dict):
    """The platform's process layer (macOS twin, else Windows).

    One seam for tests of either platform (the established pattern).
    """
    if get_platform() == 'mac':
        return wenmai_mac.WenmaiMacProcessLayer(
            config.get('client_path') or None
        )
    return WenmaiProcessLayer(config.get('client_path') or None)


def inspector_session(proc) -> InspectorSession:
    """The platform's inspector session over that process layer.

    macOS opens the inspector with SIGUSR1 (no PowerShell preamble);
    Windows launches the exe under ``ELECTRON_RUN_AS_NODE``.
    """
    if get_platform() == 'mac':
        return MacInspectorSession()
    return InspectorSession(proc.exe_path_script)


def _parse_running_ids(payload: list) -> set[str]:
    """Env ids from a QueueRunningStoreList array (ids or dicts)."""
    return {str(x.get('id') if isinstance(x, dict) else x) for x in payload}


def _port_held_error(port: int, pid: int, exe: str | None) -> ClientNotRunning:
    """The typed error for a FOREIGN holder of the client's API port.

    One copy for both checks in the stale-client recovery (before the
    kill, and in the wait for the freed socket): the holder is named so
    the operator can close exactly that program — never killed by us.
    """
    return ClientNotRunning(
        f'port {port} (the 稳卖 local API port) is held by pid {pid} '
        f'({exe or "an unreadable executable"}) — the located 稳卖 '
        'client cannot use it. Close that program (or move it off the '
        'port) and retry'
    )


class RealWenmaiClient(LocalApiClient):
    """Drives the real 稳卖 Electron client (Windows, macOS) via its API."""

    # ── the LocalApiClient uniform parts ─────────────────────────────
    vendor_key = 'wenmai'
    api_port = 3980
    # Every call is POST JSON with a `method` field (verified live).
    list_method = 'POST'
    list_path = '/queryEnvV2'
    open_method = 'POST'
    open_path = '/openEnv'
    close_method = 'POST'
    close_path = '/closeEnv'
    # The documented rate limit: one request per 0.5 s.
    min_interval_s = 0.55
    connect_timeout_s = 5.0
    request_timeout_s = 20.0
    #: queryEnvV2's documented maximum page size.
    page_size = 100
    #: Relay readiness budget: the store methods are relayed by the
    #: shell to the main window's web page, so a freshly launched
    #: client answers nothing until that page has loaded.
    relay_timeout_s = 120.0
    relay_poll_s = 2.0

    def __init__(self, browser_config: dict | None = None):
        super().__init__(browser_config)
        cfg = self._cfg
        self._proc = process_layer(cfg)
        # Enterprise-login credentials for auto-login (injected by the
        # manager / enumerate router from the machine credential
        # storage as wenmai_<field>). Empty → no auto-login.
        self._company = cfg.get('wenmai_company') or ''
        self._username = cfg.get('wenmai_username') or ''
        self._password = cfg.get('wenmai_password') or ''

    # ── vendor parts (the shapes) ────────────────────────────────────

    def list_request(self, page: int) -> tuple[str, dict | None]:
        """The list call; the vendor's pageNum is 1-based (a string)."""
        return self.list_path, {
            'method': 'queryEnvV2',
            'pageNum': str(page + 1),
            'pageSize': str(self.page_size),
        }

    def open_request(self, ref: str) -> tuple[str, dict | None]:
        return self.open_path, {
            'method': 'openEnv',
            'id': str(ref),
            'option': 'default',
        }

    def close_request(self, ref: str) -> tuple[str, dict | None]:
        return self.close_path, {'method': 'closeEnv', 'id': str(ref)}

    def next_page(self, payload, page: int) -> int | None:
        """More pages while fewer than ``total`` envs have been read."""
        resp = (payload or {}).get('response') or {}
        try:
            total = int(resp.get('total'))
        except (TypeError, ValueError):
            return None
        if (page + 1) * self.page_size < total:
            return page + 1
        return None

    def parse_stores(self, payload) -> list[StoreRef]:
        """queryEnvV2's ``response`` → StoreRefs.

        Carries the device-bound state: an env with no device bound
        (``ipId`` null) cannot be opened, so it is returned with
        ``available=False`` and the ``no_device`` token (the frontend
        translates it; the vendor's own wording rides in the detail)
        for the UI to grey it out with an explanation.
        """
        resp = (payload or {}).get('response') or {}
        out = []
        for e in resp.get('envs') or []:
            bound = e.get('ipId') is not None
            out.append(
                StoreRef(
                    name=str(e.get('storeName') or e.get('name') or e['id']),
                    platform=str(
                        e.get('platform') or e.get('actualPlatform') or ''
                    ),
                    ref=str(e['id']),
                    available=bound,
                    unavailable_reason=('' if bound else UNAVAILABLE_NO_DEVICE),
                    # W4-3: the vendor's own wording would ride in
                    # unavailable_detail; the payload has no such
                    # field, and a hard-coded literal would show in
                    # the other-language UI (the token is what the
                    # frontend translates).
                    unavailable_detail='',
                )
            )
        return out

    def parse_opened(self, payload) -> OpenedStore:
        """openEnv's ``response`` → the kernel's own CDP endpoint.

        A Firefox-kernel env gets ``webdriverPath: null`` and no debug
        port → UnsupportedKernel.
        """
        resp = (payload or {}).get('response') or {}
        if not resp.get('webdriverPath'):
            # Wording matches docs/browsers.md § 店铺要用 Chrome 内核
            # (the docsHelp link the task error shows).
            raise UnsupportedKernel(
                '这个店铺用的不是 Chrome（Chromium）内核，任务无法打开它；'
                '在稳卖客户端把这个店铺的浏览器内核切换为 Chrome 后重试'
            )
        selenium = str(resp.get('selenium') or '')
        if not selenium.startswith(('http://', 'ws://')):
            raise CdpUnreachable(f'openEnv returned no CDP endpoint: {resp}')
        # The selenium field is an http URL; the ws endpoint it serves
        # is what CDP speaks — host+port are all the engine needs.
        parsed = urlsplit(selenium)
        return OpenedStore(parsed.hostname or _LOCALHOST, parsed.port or 0)

    def is_logged_out(self, status: int, payload) -> bool:
        """True when an API payload says 'not logged in' (either shape).

        The ONE place logged-out is decided (R3). The docs claim 401;
        the client (v5.1.0715) actually answers, verified live:

        - relayed store methods (queryEnvV2 / openEnv / …):
          ``{"method": "...", "msg": "认证失败，无法访问系统资源",
          "status": "error", "code": "400"}`` — at the TOP level;
        - ``getUserInfo``: ``{"response": {"code": 200, "msg": "认证失败…",
          "token": null}}`` — code 200 still means logged out there; the
          tell is ``token`` being null.
        """
        if not isinstance(payload, dict):
            return False
        resp = payload.get('response')
        if isinstance(resp, dict) and 'token' in resp:
            return resp.get('token') is None
        msg = str(payload.get('msg') or '')
        return payload.get('status') == 'error' and '认证失败' in msg

    def map_error(self, status: int, payload) -> InjectError | None:
        """A non-success vendor payload → the shared taxonomy, or None.

        The ONE place vendor responses map to taxonomy errors (R3).
        Product-specific fix hints live HERE (the vendor module), never
        in the shared taxonomy.
        """
        if not isinstance(payload, dict):
            return None
        resp = payload.get('response')
        msg = str((resp or {}).get('msg') or payload.get('msg') or 'unknown')
        if '未绑定' in msg and '设备' in msg:
            return StoreUnavailable(f'{msg} — 在稳卖客户端给这个店铺绑定设备')
        if payload.get('status') == 'error' or (
            isinstance(resp, dict) and resp.get('code') != 200
        ):
            return CdpUnreachable(f'the 稳卖 client refused the call: {msg}')
        return None

    # ── InjectClient hooks the base cannot supply ────────────────────

    async def ensure_running(self) -> None:
        """Up = the API answers, relays to the main window, AND the
        account state is loaded.

        The store methods are relayed over a WebSocket to the main
        window's web page, so a launched-but-still-loading client hangs
        them. Readiness is therefore queryEnvV2 answering at all (the
        logged-out shape counts — that IS an answer), not the shell's
        own endpoints alone — PLUS getUserInfo having loaded the
        account state: a cold-launched client answers queryEnvV2 while
        getUserInfo is still loading (seen 2/2 in a native run after a
        client kill: the first browser/start failed typed
        client_not_running for ~15 s and an immediate retry succeeded).
        A client WE launched must hold that state on TWO consecutive
        polls (its API can bind, answer once, and briefly rebind while
        the boot completes — seen live); a warm client needs one. All
        within the same ``relay_timeout_s`` budget.
        """
        if self._port is None:
            self._port = await self.discover_port()
        if await self._ready():
            return
        # The shell may be up but its window still loading (a normal
        # launch the API hasn't caught up with): only a dead API means
        # the client is not running and needs a launch.
        if not await self._shell_answers():
            if not await asyncio.to_thread(self._proc.launch):
                detail = (
                    self._proc.locate_error
                    or 'could not launch the WenMaiAIBrowser client'
                )
                raise ClientNotRunning(detail)
            # A freshly LAUNCHED client can bind its API, answer
            # getUserInfo definitively once (fast session restore), and
            # then briefly REFUSE connections again while the rest of
            # the boot completes (seen live 2026-11-27: the readiness
            # gate passed ~1 s after our launch, the very next call
            # hit a refused connection, and the start failed typed
            # client_not_running; an immediate retry succeeded). A
            # cold client is therefore ready only after TWO
            # consecutive definitive polls — one answer races the
            # rebind. A warm client (up for a while, no boot in
            # flight) cannot flap this way and stays at one.
            need = 2
        else:
            need = 1
        streak = 0
        deadline = time.monotonic() + self.relay_timeout_s
        while time.monotonic() < deadline:
            if await self._ready():
                streak += 1
                if streak >= need:
                    return
            else:
                streak = 0
            await asyncio.sleep(self.relay_poll_s)
        await self._recover_stale_client()

    async def _recover_stale_client(self) -> None:
        """One kill-and-relaunch round after readiness never came up.

        Live evidence (2026-11-30, native Windows, client v5.1.0715,
        published v0.4.0 — the user-reported "second task fails,
        refresh never helps, quitting the client fixes it"): the client
        runs its local API on the FIXED port 3980; when something else
        holds that port, a freshly launched client SILENTLY falls back
        to a random port (verified: an instance ran its whole API on
        18004) while our probes only ever look at 3980 — so every
        retry, refresh included, fails the same way, and launching
        again is a no-op (Electron single-instance). The client also
        KEEPS RETRYING the bind: the moment 3980 frees, the running
        instance rebinds it (verified: the fallback instance picked up
        3980 within seconds of the holder dying). So the recovery the
        Ziniao startup path taught us applies here too — when the
        client's API never became ready, a stale client is standing in
        the way, and clearing exactly OUR install's processes lets a
        fresh launch take the port.

        The rules (mirroring ``kill_all_ziniao`` / the handoff):

        - A FOREIGN 3980 holder (another program, or a 稳买 install we
          cannot identify as the located one) is NEVER killed — the
          failure becomes a precise, actionable port-conflict error
          instead of the generic launch failure.
        - Only processes whose executable IS the located install's main
          exe are stopped (Electron helpers share it; store kernels run
          from userData and never match; another install never does).
        - A client that IS answering (readiness passed at any point)
          never reaches this code — a healthy manually launched client
          stays untouched. The price, accepted like Ziniao's: a client
          whose API is wedged while one of its kernels is still being
          driven by a running task is restarted, and that task's
          browser dies with it — visible, retryable, and rarer than
          the wedged state this recovers.

        Bounded to ONE round per ``ensure_running``; the relaunch gets
        the same relay budget and the cold-launch two-poll rule.
        """
        main_exe = await asyncio.to_thread(self._proc.exe_path)
        owner = await asyncio.to_thread(self._proc.port_owner, self.api_port)
        if owner is not None:
            owner_pid, owner_exe = owner
            ours = bool(
                main_exe and owner_exe and owner_exe.lower() == main_exe.lower()
            )
            if not ours:
                # Never kill what we cannot prove is ours: another
                # program (or another install) owns the port. Name it.
                raise _port_held_error(self.api_port, owner_pid, owner_exe)
        killed = await asyncio.to_thread(self._proc.kill_main_client)
        if killed:
            logger.warning(
                '稳卖: the client never became ready; stopping %d stale '
                'client process(es) of the located install and '
                'relaunching',
                killed,
            )
            # The freed port is what the relaunch needs; a lingering
            # socket would make the fresh instance fall back again.
            # But the port can also be snatched by something that is
            # NOT the client we stopped (seen live: after the kill a
            # foreign holder owned the port again) — relaunching into
            # that is futile, so surface the port conflict instead.
            for _ in range(5):
                owner = await asyncio.to_thread(
                    self._proc.port_owner, self.api_port
                )
                if owner is None:
                    break
                _pid, exe = owner
                if not (main_exe and exe and exe.lower() == main_exe.lower()):
                    raise _port_held_error(self.api_port, _pid, exe)
                await asyncio.sleep(1.0)
        else:
            logger.warning(
                '稳卖: the client never became ready (no stale client '
                'process of the located install found); relaunching'
            )
        if not await asyncio.to_thread(self._proc.launch):
            detail = (
                self._proc.locate_error
                or 'could not relaunch the WenMaiAIBrowser client'
            )
            raise ClientNotRunning(detail)
        streak = 0
        deadline = time.monotonic() + self.relay_timeout_s
        while time.monotonic() < deadline:
            if await self._ready():
                streak += 1
                if streak >= 2:  # a fresh launch: two consecutive polls
                    logger.info(
                        '稳卖: recovered after the stale-client restart'
                    )
                    return
            else:
                streak = 0
            await asyncio.sleep(self.relay_poll_s)
        raise ClientNotRunning(
            'relaunched the 稳卖 client but its API still did not '
            'finish loading (the main window or the account state did '
            'not come up); retry, or open the client once by hand'
        )

    async def _ready(self) -> bool:
        """Both readiness gates: the relay answers AND the account
        state is loaded."""
        return await self._relay_answers() and await self._account_ready()

    async def _account_ready(self) -> bool:
        """Whether getUserInfo has given a definitive answer yet.

        The two real answers are a token (logged in) and the
        definitive logged-out shape; while the account state is still
        loading the client refuses getUserInfo (an error payload, or
        no answer at all) — neither counts. Decided with the vendor's
        OWN functions, not ``_user_info`` (whose "no response dict →
        {}" would read a loading refusal as a logged-out answer):
        LoginRequired from the call IS the logged-out answer; a
        returned payload is an answer only when ``map_error`` clears
        it.
        """
        try:
            status, payload = await self.api_call(
                'POST', '/getUserInfo', {'method': 'getUserInfo'}
            )
        except LoginRequired:
            return True  # the definitive logged-out answer
        except ClientNotRunning:
            return False
        return self.map_error(status, payload) is None

    async def _relay_answers(self) -> bool:
        path, body = self.list_request(0)
        try:
            await self.api_call(self.list_method, path, json_body=body)
        except ClientNotRunning:
            return False
        except InjectError:
            return True  # the API answered — it is running
        return True

    async def _shell_answers(self) -> bool:
        """GET /getAllInfo — answered by the shell itself (no relay)."""
        try:
            await self.api_call('GET', '/getAllInfo')
        except ClientNotRunning:
            return False
        except InjectError:
            return True
        return True

    async def is_logged_in(self) -> bool:
        """The API token answers this — getUserInfo, not the list.

        (The base's one-page list probe would also work, but the
        account check needs companyName anyway.)
        """
        info = await self._user_info()
        return bool(info and info.get('token'))

    async def ensure_logged_in(self) -> None:
        """Auto-login via 企业登录 when the client is logged out.

        No-op if already logged in (plus the account check: the client
        must be logged into the account whose credentials are saved —
        never log someone out automatically). With stored credentials,
        fill the enterprise form through the inspector and poll; without
        them, raise ``LoginRequired``. The password is only ever in the
        one eval, never logged.
        """
        info = await self._user_info()
        if info is None:
            raise ClientNotRunning('the 稳卖 client API is not answering')
        if info.get('token'):
            # R8 (known issue, user decision 2026-11-27): the client
            # can be signed into another account behind our back — a
            # same-company sub-account switch or a different company.
            # The companyName check below only DETECTS a different
            # company (it never logs anyone out); a sub-account switch
            # silently changes which stores are visible/authorised
            # (store permissions are per member) and is NOT detected.
            # The user configures the client themselves; may be fixed
            # later.
            current = str(info.get('companyName') or '').strip()
            if self._company and current and current != self._company.strip():
                raise AccountMismatch(
                    'the 稳卖 client is logged into a different account '
                    f'(current: {current}); expected {self._company.strip()}'
                )
            return
        if not (self._company and self._username and self._password):
            raise LoginRequired()
        # The login page can be mid-reload when we reach it (a logout
        # or a failed login reloads the window): NOTAB / NOFIELDS are
        # transient then, not a client UI change — let it settle and
        # retry the whole fill a couple of times before failing.
        result = ''
        for attempt in (1, 2, 3):
            try:
                async with self._inspector() as insp:
                    result = str(
                        await insp.eval_in_renderer(
                            fill_enterprise_login_js(
                                self._company,
                                self._username,
                                self._password,
                            )
                        )
                    )
            except InspectorError as e:
                result = f'INSPECTOR: {e}'
            if result == 'OK':
                break
            if attempt == 3:
                raise LoginRequired(
                    f'enterprise-login form could not be driven: {result}'
                )
            await asyncio.sleep(3.0)
        # Poll the API token, NOT the window hash: a successful login
        # reloads the main window, which tears the inspector's target
        # down (handshake 400 / socket close — seen live) and made the
        # hash poll itself the flakiest part of the flow. The token is
        # the source of truth anyway.
        for _ in range(30):
            await asyncio.sleep(1.0)
            if await self.is_logged_in():
                return
        raise LoginRequired(
            'enterprise login submitted but the client stayed '
            'logged out (wrong credentials?)'
        )

    async def _user_info(self) -> dict | None:
        """getUserInfo's response dict (token NEVER logged)."""
        try:
            _status, payload = await self.api_call(
                'POST', '/getUserInfo', {'method': 'getUserInfo'}
            )
        except LoginRequired:
            return {}  # the logged-out shape
        except ClientNotRunning:
            return None
        if not isinstance(payload, dict):
            return None
        resp = payload.get('response')
        return resp if isinstance(resp, dict) else {}

    @asynccontextmanager
    async def _inspector(self):
        # The inspector drives the client's only window: one driver at a
        # time, per loop (store setup's login and a task never click in
        # the same window at once).
        async with _gui_lock():
            pid = await asyncio.to_thread(self._proc.main_pid)
            if not pid:
                raise ClientNotRunning(
                    'no 稳卖 main process found (API port has no listener)'
                )
            insp = inspector_session(self._proc)
            await insp.open(pid)
            try:
                yield insp
            finally:
                await insp.close()

    # ── open_store: the base flow + the wedged-kernel recovery ──────

    async def open_store(self, ref: str) -> OpenedStore:
        """``openEnv`` → the kernel's own CDP endpoint (the base flow).

        Plus one wenmai reality: an id no login can see is
        StoreNotFound (checked against the list, because a wrong id
        and a transient failure must not read alike). The wedged-kernel
        recovery (a kernel the client still lists as open whose
        endpoint never answers) lives in
        :meth:`recover_wedged_env` — the backend runs it when the
        engine's CDP verification fails, keeping this method the pure
        contract shape.
        """
        return await self._open_env(ref)

    async def recover_wedged_env(
        self, ref: str, opened: OpenedStore
    ) -> OpenedStore:
        """Recover a kernel whose debug-port bind silently failed.

        Seen live: the client can pick a port in a Windows reserved
        range, the kernel's bind silently fails, the kernel RUNS with
        no debug port, and closeEnv does not clear it. The recovery:
        close the env, re-open, then kill exactly the kernel matching
        all three of the port flag, the 稳卖 kernel exe path and this
        store's env id — nothing else on the machine is ever touched —
        and open fresh. Raises CdpUnreachable when the env cannot be
        recovered (nothing matched the safe-kill identity: another
        app's browser may hold the port — never guess at a kill).
        """
        logger.warning(
            '稳卖 store %s: endpoint %s:%s never answered; closing it '
            'in the client and re-opening fresh',
            ref,
            opened.cdp_host,
            opened.cdp_port,
        )
        await self.close_store(ref)
        await asyncio.sleep(2.0)
        opened = await self._open_env(ref)
        if await self._endpoint_answers(opened):
            return opened
        logger.warning(
            '稳卖 store %s: endpoint %s:%s still dead after closeEnv; '
            'killing the stuck kernel that holds the port and re-opening',
            ref,
            opened.cdp_host,
            opened.cdp_port,
        )
        killed = await asyncio.to_thread(
            self._proc.kill_kernel_by_debug_port, opened.cdp_port, str(ref)
        )
        if not killed:
            # Nothing matched the three-check kernel identity: do NOT
            # keep guessing at a kill — another app's browser may hold
            # the port. The operator can always close the store in the
            # client by hand.
            raise CdpUnreachable(
                f'store {ref!r}: its kernel holds port '
                f'{opened.cdp_port} but never answers, and the stuck '
                'kernel could not be identified for a safe kill — '
                'close this store in the 稳卖 client and retry'
            )
        for _ in range(10):
            if str(ref) not in await self._running_env_ids():
                break
            await asyncio.sleep(1.0)
        opened = await self._open_env(ref)
        if await self._endpoint_answers(opened):
            return opened
        raise CdpUnreachable(
            f'opened {ref!r} but its CDP endpoint '
            f'{opened.cdp_host}:{opened.cdp_port} never answered, '
            'even after closing and re-opening the env'
        )

    async def _open_env(self, ref: str) -> OpenedStore:
        """The base open flow + the StoreNotFound disambiguation."""
        path, body = self.open_request(ref)
        status, payload = await self.api_call(
            self.open_method, path, json_body=body
        )
        resp = (
            (payload or {}).get('response')
            if isinstance(payload, dict)
            else None
        )
        if not isinstance(resp, dict) or resp.get('code') != 200:
            err = self.map_error(status, payload)
            if err is not None:
                # A wrong id and a transient failure must not read
                # alike: confirm the env exists for this login first.
                if not await self._knows_env(ref):
                    raise StoreNotFound(ref) from err
                raise err
        return self.parse_opened(payload)

    async def _knows_env(self, ref: str) -> bool:
        """Whether ``ref`` (env id) is visible to the current login."""
        try:
            return any(s.ref == str(ref) for s in await self.list_stores())
        except Exception:  # unreadable list → don't mask the real error
            return True

    async def _running_env_ids(self) -> set[str]:
        """Open env ids per ``GET /QueueRunningStoreList``.

        A bare JSON array (verified live).
        """
        try:
            _status, payload = await self.api_call(
                'GET', '/QueueRunningStoreList'
            )
        except InjectError:
            return set()
        if not isinstance(payload, list):
            return set()
        return _parse_running_ids(payload)

    async def env_was_open(self, ref: str) -> bool | None:
        """Whether ``ref`` was already open (the C4 #345 attach signal).

        Membership of ``str(ref)`` in ``GET /QueueRunningStoreList``
        (a bare JSON array). Unlike ``_running_env_ids`` (whose
        swallowing serves the recovery loop), an API that cannot
        answer PROPAGATES — the engine bounds the call and treats a
        raise as NOT ours; an unparseable payload raises too.
        """
        _status, payload = await self.api_call('GET', '/QueueRunningStoreList')
        if not isinstance(payload, list):
            raise ClientNotRunning(
                'QueueRunningStoreList answered an unparseable payload'
            )
        return str(ref) in _parse_running_ids(payload)

    async def _endpoint_answers(
        self, opened: OpenedStore, *, timeout: float = 8.0
    ) -> bool:
        """Does the kernel's CDP endpoint answer within ``timeout``?

        Asked until then: a kernel that was just opened refuses the
        connection for a second or two before it listens.
        """
        url = f'http://{opened.cdp_host}:{opened.cdp_port}/json/version'
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            try:
                async with aiohttp.ClientSession() as s:
                    async with s.get(
                        url, timeout=aiohttp.ClientTimeout(total=left)
                    ) as r:
                        data = await r.json(content_type=None)
                if isinstance(data, dict) and data.get('webSocketDebuggerUrl'):
                    return True
            except (TimeoutError, aiohttp.ClientError, ValueError):
                pass
            await asyncio.sleep(min(0.25, left))
        return False

    # ── after_open: the store-entry middle page ──────────────────────

    async def after_open(self, opened: OpenedStore) -> None:
        """Click 打开店铺 on the store-entry middle page (wenmai_cdp).

        悦互联 lands directly on the store, so the agent must not have
        to discover this step. The whole flow lives in
        :func:`wenmai_cdp.click_open_store`.
        """
        await click_open_store(opened)
