"""HubStudio — a pure local-API anti-detect browser backend.

HubStudio's Windows/macOS client serves a local HTTP API on
``http://127.0.0.1:6873`` (always on from V3.35; no launch mode), with
POST+JSON calls, list / start(containerCode) → ``debuggingPort`` /
stop — so this vendor is a
:class:`~app.browser.local_api_client.LocalApiClient` subclass: no GUI
injection and no Node inspector for ANY flow (R2), including login —
the client's own ``/api/v1/user/login`` accepts an ``appKey`` /
``appSecret`` / ``loginGroupCode`` triple (client 3.60+), so an
expired session is auto-logged-in through the same API that drives
the browsers. The credentials are the API 用户凭证 from the client's
开发者中心 (a per-team APP ID/Secret pair, NOT the account password),
stored Fernet-encrypted through the generic machine-scope route.

Facts pinned by the live probe (2026-11-30, client 3.61.2, VIP plan;
shapes mirrored in this module's contract fixture):

- The envelope is ``{code, msg, requestId, timestamp, data}`` and
  ``code`` is ``0`` on success — an INT for business codes (``-1``,
  ``26``) but a STRING for the ``E…`` family (``"E010009"``), so every
  comparison goes through ``str(code)``.
- ``containerCode`` (环境ID) is an INT in env/list rows and a STRING
  in start/status bodies — parsed to ``str`` everywhere.
- Start is IDEMPOTENT-ATTACH: an env already open (by hand or by us)
  answers ``code:0`` with the SAME ``debuggingPort``; nothing reopens
  or rotates. A fresh open picks a new random port per session.
- A fresh open lands on a single ``about:blank`` page — no workbench
  or store-info intermediate page, so ``after_open`` stays the base
  no-op and the agent simply navigates.
- The paid gate: a free-plan team answers
  ``code:26 团队当前套餐为免费版，无法使用API`` on every call
  (→ ``PlanRequired``). VIP (¥99/月) includes 500 opens/day and 1 API
  坐席; the daily quota is visible via ``/api/v1/team/open-count``.
- Logged out: ``code:"E010009" 登录已过期，请重新登录`` (→ the
  logged-out shape). Wrong APP ID on login: ``"E110215" 非法的APP ID``.
- **The port can silently move.** 6873 held by another process at
  client start → the client binds a RANDOM port and never rebinds
  (verified live). The real port is discoverable: the client's
  httpServer child writes ``Server running at http://127.0.0.1:<p>/``
  to ``%APPDATA%\\hubstudio-client\\logs\\api-child-reports\\
  httpServer-child-<pid>.log`` — discovery parses the newest logs and
  probes, so a moved API is found WITHOUT killing or relaunching
  anything (better than the kill-and-relaunch round a fixed-port-only
  vendor needs).
- Kernels are Chromium (``env-kit\\Core\\chrome_*\\hubstudio.exe``
  runs ``--remote-debugging-port``); the vendor also ships a Firefox
  kernel (FireBrowser) whose envs the engine's CDP identity check
  refuses. The list rows carry no kernel field, so profiles are not
  greyed out — refused at open with ``UNSUPPORTED_KERNEL``.
- The start response's ``downloadPath`` shows each env downloads to
  its own ``Desktop\\Hubstudio\\<envName>`` dir by default; the CDP
  mux's download pin redirects that, as for every vendor.

R8, known issue (not detected, not auto-resolved): if the client is
signed into ANOTHER team behind our back, bound stores fail with
STORE_NOT_FOUND (the containerCodes no longer exist for that login).
One account per machine.
"""

from __future__ import annotations

import asyncio
import logging
import ntpath
import os

from app.browser import mac_app_locator as _mac_locator
from app.browser.adapters.hubstudio_launch import (  # noqa: F401
    _CLIENT_DATA_DIR,
    _MAX_LOG_FILES,
    _SERVER_RUNNING_RE,
    _api_answers,
    _child_reports_dir,
    _launch_exe,
    _stop_processes_mac,
    _stop_processes_win,
    _windows_appdata,
    _wsl_child_reports_dir,
)
from app.browser.base import BrowserSessionInfo
from app.browser.inject.client import OpenedStore, StoreRef
from app.browser.inject.engine import ClientFactory, InjectCdpBackend
from app.browser.inject.errors import (
    CdpUnreachable,
    ClientNotRunning,
    InjectError,
    LoginRequired,
    PlanRequired,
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
from app.browser.win_app_locator import (
    WinAppSpec,
    locate as locate_win_app,
)
from app.browser.ziniao_utils import get_platform

logger = logging.getLogger(__name__)

_LOCALHOST = '127.0.0.1'

# The launch poll: after starting the exe, the API is probed this
# often for this long (the client binds its port in a few seconds; a
# cold start with a kernel download takes longer).
_LAUNCH_POLL_ATTEMPTS = 15
_LAUNCH_POLL_DELAY_S = 2.0

# How many newest httpServer-child logs discovery parses (each launch
# writes a new one; older files point at ports of dead instances).

_SUPPORTED_PLATFORMS = frozenset({'windows', 'wsl', 'mac'})

#: The paid-gate message (recorded live on a free-plan team): the API
#: itself is plan-gated, not switchable in the client's settings.
PLAN_REQUIRED_TEXT = (
    'HubStudio 的本地 API 需要付费套餐：在客户端「费用」→「团队账户」'
    '升级 VIP 或以上（含 API 权限与 API 坐席）后重试。/ The HubStudio '
    'local API needs a paid plan: upgrade to VIP or above in the client '
    '(费用 → 团队账户), then retry.'
)

# The client's userData dir name on every OS (verified live on
# Windows; the macOS Electron default is the same name under
# ~/Library/Application Support).

# The line the httpServer child writes once it listens:
#   [INFO] [API LOG] Server running at http://127.0.0.1:60930/
# ── Windows app descriptor (any install location) ────────────────────

HUBSTUDIO_WIN_APP = WinAppSpec(
    key='hubstudio',
    display_name='HubStudio',
    exe_names=('Hubstudio.exe',),
    match_tokens=('hubstudio',),
    dir_names=('Hubstudio',),
)

# The macOS bundle (verified live on the mac pass, client 3.61.2:
# CFBundleIdentifier com.hubstudio.client, CFBundleExecutable
# Hubstudio, /Applications/Hubstudio.app); the locator also falls back
# to an /Applications name match.


def mac_app_descriptor():
    """The HubStudio MacAppSpec for the shared macOS locator."""
    return _mac_locator.MacAppSpec(
        key='hubstudio',
        display_name='HubStudio',
        bundle_ids=('com.hubstudio.client',),
        app_names=('HubStudio.app', 'Hubstudio.app'),
    )


# ── the client ───────────────────────────────────────────────────────


class HubStudioClient(LocalApiClient):
    """Drives the real HubStudio client through its local HTTP API."""

    # ── the LocalApiClient uniform parts ────────────────────────────
    vendor_key = 'hubstudio'
    api_port = 6873
    discovery = 'fixed'  # discover_port overrides with log parsing
    auth = 'none'
    list_method = 'POST'
    list_path = '/api/v1/env/list'
    open_method = 'POST'
    open_path = '/api/v1/browser/start'
    close_method = 'POST'
    close_path = '/api/v1/browser/stop'
    # The documented limit is 100 requests per minute per endpoint;
    # ~0.7 s between calls stays safely under it for any one flow.
    min_interval_s = 0.7
    connect_timeout_s = 5.0
    request_timeout_s = 30.0

    # ── vendor constants the base has no attribute for ─────────────
    #: env/list's documented maximum page size.
    LIST_PAGE_SIZE = 200
    #: The status endpoint answers per-code state ints (verified live):
    #: 1-开启中 0-已开启 2-关闭中 3-已关闭.
    P_STATUS = '/api/v1/browser/all-browser-status'
    P_LOGIN = '/api/v1/user/login'

    def __init__(self, browser_config: dict | None = None):
        super().__init__(browser_config)
        cfg = self._cfg
        # The auto-login triple, spec-injected as hubstudio_<field>.
        self._app_key = str(cfg.get('hubstudio_app_key') or '')
        self._app_secret = str(cfg.get('hubstudio_app_secret') or '')
        self._group_code = str(cfg.get('hubstudio_group_code') or '')
        # The install dir of the last launch (the recovery round's
        # kill-identity check; empty until a launch located one).
        self._located_install = ''

    # ── the LocalApiClient vendor parts ─────────────────────────────

    def list_request(self, page: int) -> tuple[str, dict | None]:
        """env/list, 1-based ``current`` page of LIST_PAGE_SIZE rows."""
        return (
            self.list_path,
            {'current': page + 1, 'size': self.LIST_PAGE_SIZE},
        )

    def open_request(self, ref: str) -> tuple[str, dict | None]:
        return (self.open_path, {'containerCode': str(ref)})

    def close_request(self, ref: str) -> tuple[str, dict | None]:
        return (self.close_path, {'containerCode': str(ref)})

    def next_page(self, payload, page: int) -> int | None:
        """Continue while the documented ``total`` says rows remain."""
        data = (payload or {}).get('data') or {}
        total = data.get('total')
        rows = data.get('list') or []
        if not isinstance(total, int):
            return None
        if len(rows) >= self.LIST_PAGE_SIZE and (
            (page + 1) * self.LIST_PAGE_SIZE < total
        ):
            return page + 1
        return None

    def parse_stores(self, payload) -> list[StoreRef]:
        """env/list's ``data.list`` → StoreRefs.

        ``ref`` is the ``containerCode`` (环境ID) — the stable id a
        store binds and reopens by. The display shows the serial and
        the env's own name; ``platform`` carries the first bound
        platform-account label (a hint, not a URL). Every env is
        ``available=True``: the list carries NO kernel field, so a
        FireBrowser (Firefox) env is refused at open with
        ``UnsupportedKernel`` instead of greyed out here.
        """
        rows = ((payload or {}).get('data') or {}).get('list') or []
        out: list[StoreRef] = []
        for e in rows:
            code = str(e.get('containerCode') or '')
            if not code:
                continue
            name = str(e.get('containerName') or code)
            display = name
            serial = e.get('serialNumber')
            if serial:
                display = f'#{serial} {display}'
            accounts = e.get('accounts') or []
            platform = ''
            if accounts and isinstance(accounts[0], dict):
                platform = str(accounts[0].get('platformName') or '')
            out.append(
                StoreRef(
                    name=name,
                    platform=platform,
                    remote_env=display,
                    ref=code,
                    available=True,
                )
            )
        return out

    def parse_opened(self, payload) -> OpenedStore:
        """start's ``data`` → the kernel's CDP endpoint.

        ``debuggingPort`` is a STRING port (host is always loopback —
        the kernel's ``--remote-debugging-port`` was verified live).
        A code-0 answer without a port carries the vendor's ``err``
        (an env that opened but exposed no endpoint).
        """
        data = (payload or {}).get('data') or {}
        try:
            port = int(str(data.get('debuggingPort') or ''))
        except ValueError:
            port = 0
        if not port:
            raise StoreUnavailable(
                'HubStudio 打开了环境但没有返回调试端口：'
                f'{data.get("err") or "no debuggingPort in the response"}'
            )
        return OpenedStore(_LOCALHOST, port)

    def is_logged_out(self, status: int, payload) -> bool:
        """True for the session-expired shape (verified live).

        ``code`` is the STRING ``"E010009"`` with
        ``msg 登录已过期，请重新登录``; the code is the stable
        signal, the message text is the fallback.
        """
        if not isinstance(payload, dict):
            return False
        if str(payload.get('code') or '') == 'E010009':
            return True
        return '登录已过期' in str(payload.get('msg') or '')

    def map_error(self, status: int, payload) -> InjectError | None:
        """A non-success vendor payload → the shared taxonomy (R3).

        Every message below was recorded live (2026-11-30). The
        ``code`` field is an int for business codes and a string for
        the E-family, so comparisons go through ``str()``.
        """
        if not isinstance(payload, dict):
            return None
        code = payload.get('code')
        if code == 0 or code is None:
            return None
        msg = str(payload.get('msg') or '')
        if code == 26 or '免费版' in msg:
            # The paid gate (verified live on a free-plan team): the
            # API itself is plan-gated, not switchable in settings.
            return PlanRequired(PLAN_REQUIRED_TEXT)
        if code == -1 and '未找到环境' in msg:
            return StoreNotFound(
                'HubStudio 里找不到这个环境：可能被删了，或者不在当前'
                '登录团队的可授权范围内。/ HubStudio does not know this '
                'env: deleted, or not visible to the signed-in team.'
            )
        if msg:
            return StoreUnavailable(f'HubStudio: {msg}')
        return StoreUnavailable(f'HubStudio: code {code}')

    # ── port discovery: 6873, else the client's own server logs ─────

    async def discover_port(self) -> int | None:
        """The first ANSWERING port among 6873 and the log-recorded ones.

        The client silently moves to a random port when 6873 is held
        (verified live) and never rebinds; its httpServer child writes
        the real port to the newest ``httpServer-child-*.log``, so a
        moved API is found without touching the client. A candidate
        counts only when ``GET /`` answers HubStudio's JSON envelope
        (any foreign holder of 6873 — or another HTTP server on a
        stale log's port — is skipped, never killed).
        """
        candidates = [self.api_port]
        candidates += await self._ports_from_logs()
        for port in dict.fromkeys(candidates):  # de-duped, in order
            if port and await _api_answers(self._base, port):
                return port
        return None

    async def _ports_from_logs(self) -> list[int]:
        """Ports recorded by the client's newest httpServer child logs.

        Newest-first by mtime, at most ``_MAX_LOG_FILES``; each file's
        LAST ``Server running at`` line is its final port.
        """
        reports_dir = await self._resolve_reports_dir()
        if not reports_dir:
            return []

        def _read() -> list[int]:
            out: list[int] = []
            try:
                files = sorted(
                    (
                        f
                        for f in os.scandir(reports_dir)
                        if f.name.startswith('httpServer-child-')
                        and f.name.endswith('.log')
                        and f.is_file()
                    ),
                    key=lambda f: f.stat().st_mtime,
                    reverse=True,
                )[:_MAX_LOG_FILES]
            except OSError:
                return []
            for entry in files:
                try:
                    with open(
                        entry.path, encoding='utf-8', errors='replace'
                    ) as fh:
                        text = fh.read()
                except OSError:
                    continue
                found = _SERVER_RUNNING_RE.findall(text)
                if found:
                    out.append(int(found[-1]))
            return out

        return await asyncio.to_thread(_read)

    async def _resolve_reports_dir(self) -> str | None:
        """The api-child-reports dir as a LOCAL path (the test seam).

        windows/mac: a direct path (read off-loop); wsl: the Windows
        ``%APPDATA%`` resolved through PowerShell first (the
        win_app_locator technique), then mapped through /mnt.
        """
        if get_platform() == 'wsl':
            return await _wsl_child_reports_dir()
        return await asyncio.to_thread(_child_reports_dir)

    # ── the InjectClient contract (vendor overrides) ────────────────

    async def ensure_running(self) -> None:
        """Probe the API; launch the client when nothing answers.

        A client that ANSWERS with an error payload (logged out, paid
        gate) is running — those concerns surface later in the flow.
        An explicitly configured ``api_port`` (tests, a pinned setup)
        pins the whole discovery/launch machinery: probe THIS port and
        fail when it is down — the operator said where the API is, so
        "it moved" or "launch it" are not ours to decide. Otherwise
        discovery already covers a silently-moved port, so this only
        launches when no port answers at all; the poll re-runs the
        full discovery (a fresh launch may land on 6873 or write a new
        child log when 6873 is held).
        """
        if self._port is not None:
            path, body = self.list_request(0)
            try:
                await self.api_call(self.list_method, path, json_body=body)
            except ClientNotRunning:
                raise ClientNotRunning(
                    f'the HubStudio local API on port {self._port} is '
                    'not answering'
                ) from None
            except InjectError:
                pass  # the API answered — it is running
            return
        port = await self.discover_port()
        if port is not None:
            self._port = port
            return
        await self.launch_client()
        if await self._poll_for_port():
            return
        # ONE bounded recovery round. A relaunch of this Electron
        # client is a single-instance NO-OP while ANY of its processes
        # survive, so a half-dead client (the main alive but the
        # httpServer child gone, or orphaned children after a crash —
        # both reproduced live) never comes back by launching alone:
        # every launch lands as a no-op and no port ever answers. Only
        # the located install's OWN processes are stopped (never the
        # env-kit kernels, never anything foreign), and only because
        # nothing answered the probe — a client that answers is never
        # touched.
        if await self._stop_client_processes():
            await self.launch_client()
            if await self._poll_for_port():
                return
        raise ClientNotRunning(
            'the HubStudio client did not come up within '
            f'{_LAUNCH_POLL_ATTEMPTS * _LAUNCH_POLL_DELAY_S:.0f} s of '
            'launching it'
        )

    async def _poll_for_port(self) -> bool:
        """Poll the full discovery until a port answers, bounded."""
        for _ in range(_LAUNCH_POLL_ATTEMPTS):
            await asyncio.sleep(_LAUNCH_POLL_DELAY_S)
            port = await self.discover_port()
            if port is not None:
                self._port = port
                return True
        return False

    async def _stop_client_processes(self) -> bool:
        """Stop the located install's own client processes (best
        effort; True when something was stopped).

        The identity rule (PR #383's contract): a process counts as
        ours only when its executable lives under the install we
        located — the client exe on Windows, the .app bundle on mac.
        The env-kit KERNELS (a different path, and lowercase
        ``hubstudio.exe`` which a by-name stop would also match) are
        never touched. Without a located install there is nothing we
        can prove ours: False, and the caller fails without killing.
        """
        install = getattr(self, '_located_install', '')
        if not install:
            return False
        if get_platform() == 'mac':
            return await asyncio.to_thread(_stop_processes_mac, install)
        return await asyncio.to_thread(_stop_processes_win, install)

    async def launch_client(self) -> None:
        """Locate the exe/bundle and launch it detached.

        Raises CLIENT_NOT_RUNNING with the install hint when nothing
        is found on disk. A separate method (the test seam: patched so
        tests never launch the real client). Windows/WSL locate the
        exe (the Windows app descriptor, or the saved client path);
        mac locates the app bundle through the shared macOS locator.
        The launch sets the install dir as the working directory —
        the client's children inherit the launcher's cwd (verified
        live: a WSL UNC cwd reached the child's report JSON), and a
        UNC cwd is not a valid Windows working dir. The located
        install dir is remembered for the recovery round's identity
        check.
        """
        if get_platform() == 'mac':
            await self._launch_client_mac()
            return
        exe = await asyncio.to_thread(
            locate_win_app,
            HUBSTUDIO_WIN_APP,
            configured_path=self._cfg.get('client_path'),
        )
        if exe is None:
            raise ClientNotRunning(
                'could not find the HubStudio client — install it '
                'from hubstudio.cn, or save its install path in '
                'Settings.'
            )
        self._located_install = ntpath.dirname(exe.exe_path)
        if not await asyncio.to_thread(_launch_exe, exe.exe_path):
            raise ClientNotRunning(
                f'could not launch the HubStudio client at '
                f'{exe.exe_path} (located via {exe.hint})'
            )

    async def _launch_client_mac(self) -> None:
        """Locate + ``open`` the app bundle via the shared locator."""
        located = await asyncio.to_thread(
            _mac_locator.locate,
            mac_app_descriptor(),
            (self._cfg.get('client_path') or '').strip() or None,
        )
        if located is None:
            raise ClientNotRunning(
                _mac_locator.not_found_message(mac_app_descriptor())
            )
        self._located_install = located.app_path
        await asyncio.to_thread(_mac_locator.launch, located)

    async def ensure_logged_in(self) -> None:
        """Auto-login with the stored API credentials, else refuse.

        The client's own ``/api/v1/user/login`` accepts the APP ID /
        APP Secret / 团队ID triple (client 3.60+; verified live: the
        round trip logout → login → list works without touching the
        GUI), so an expired session is recovered in-API — the
        credentials are the API 用户凭证 (开发者中心), never the
        account password. Without stored credentials the plain
        LOGIN_REQUIRED advice stands: open the client and sign in.
        """
        if await self.is_logged_in():
            return
        if not (self._app_key and self._app_secret and self._group_code):
            raise LoginRequired(
                'HubStudio 客户端未登录，且没有保存自动登录凭据。请在'
                '设置里填好 APP ID / APP Secret / 团队ID（客户端'
                '「开发者中心」→「浏览器&云手机API」，团队ID 在「用户'
                '中心」→「团队信息」），或打开 HubStudio 客户端手动登录，'
                '然后重试。/ The HubStudio client is signed out and no '
                'auto-login credentials are stored. Fill in the APP ID / '
                'APP Secret / team code in Settings (client: 开发者中心 → '
                '浏览器&云手机API; team code: 用户中心 → 团队信息), or '
                'sign in inside the client, then retry.'
            )
        group_code = self._group_code.strip()
        try:
            group_code = str(int(group_code))
        except ValueError:
            raise LoginRequired(
                'HubStudio 的团队ID 应为一串数字（客户端「用户中心」→'
                '「团队信息」里查看），当前填的不是数字。/ The HubStudio '
                'team code is a number (用户中心 → 团队信息); the stored '
                'value is not one.'
            ) from None
        status, payload = await self.api_call(
            'POST',
            self.P_LOGIN,
            json_body={
                'appKey': self._app_key,
                'appSecret': self._app_secret,
                'loginGroupCode': int(group_code),
            },
        )
        # The login endpoint's own failures (verified live: a wrong
        # APP ID answers code "E110215" 非法的APP ID) are login
        # failures, never store errors — checked here, not in
        # map_error.
        if not isinstance(payload, dict) or payload.get('code') != 0:
            msg = (
                str(payload.get('msg') or 'unknown error')
                if isinstance(payload, dict)
                else 'no JSON answer'
            )
            raise LoginRequired(
                f'HubStudio 自动登录失败：{msg}。请核对 APP ID / APP '
                'Secret（客户端「开发者中心」→「浏览器&云手机API」）和'
                '团队ID（「用户中心」→「团队信息」）。/ HubStudio '
                f'auto-login failed: {msg}. Check the APP ID / APP '
                'Secret (开发者中心 → 浏览器&云手机API) and the team '
                'code (用户中心 → 团队信息).'
            )
        if not await self.is_logged_in():
            raise LoginRequired(
                'HubStudio 自动登录后仍未登录——请打开客户端查看状态。'
                '/ Still signed out after HubStudio auto-login; open '
                'the client to check its state.'
            )

    async def env_was_open(self, ref: str) -> bool:
        """Whether the env was open BEFORE our start (the C4 attach
        signal; start attaches to a running env, verified live).

        ``all-browser-status {containerCodes:[ref]}`` answers a
        per-code state int: 0-已开启 or 1-开启中 → open (never close a
        window the user is opening); 2-关闭中 / 3-已关闭 → not open.
        ANY error RAISES (transport, mapped vendor errors, or a
        missing/unrecognized status row): the engine treats a raise as
        NOT ours — no close, one WARNING. NEVER returns None.
        """
        status, payload = await self.api_call(
            'POST',
            self.P_STATUS,
            json_body={'containerCodes': [str(ref)]},
        )
        err = self.map_error(status, payload)
        if err is not None:
            raise err
        containers = ((payload or {}).get('data') or {}).get('containers') or []
        for row in containers:
            if str(row.get('containerCode') or '') == str(ref):
                state = row.get('status')
                if state in (0, 1):
                    return True
                if state in (2, 3):
                    return False
                raise CdpUnreachable(
                    f'HubStudio status for {ref!r} is not a known '
                    f'state: {state!r}'
                )
        raise CdpUnreachable(f'HubStudio status answered no row for {ref!r}')


# ── the vendor declaration ───────────────────────────────────────────


def make_client(browser_config: dict) -> HubStudioClient:
    """Build the real client (tests swap this seam for a fake)."""
    return HubStudioClient(browser_config)


# One login per machine (R8): the local API acts as the single signed
# -in team. The stored triple is the API 用户凭证 (a per-team APP
# ID/Secret from the client's 开发者中心) plus the 团队ID — never the
# account password.
HUBSTUDIO_VENDOR = BrowserVendorSpec(
    key='hubstudio',
    display_name_en='HubStudio',
    display_name_zh='HubStudio',
    kind=KIND_ANTIDETECT,
    platforms=_SUPPORTED_PLATFORMS,
    account_cardinality=CARDINALITY_SINGLE,
    credential_fields=(
        VendorCredentialField(
            'app_key', 'settings.hubstudioAppKey', required=True
        ),
        VendorCredentialField(
            'app_secret', 'settings.hubstudioAppSecret', secret=True
        ),
        VendorCredentialField(
            'group_code', 'settings.hubstudioGroupCode', required=True
        ),
    ),
    lists_profiles=True,
    profiles_scope=PROFILES_LOGIN,
    picker_kind=PICKER_GENERIC,
    client_kind=CLIENT_LOCAL_API,
    i18n_prefix='vendors.hubstudio.',
    docs={
        'setup': VendorDocsLink(
            topic='hubstudioSetup',
            zh='https://docs.vibe-sellers.com/hubstudio/',
            en='https://docs.vibe-sellers.com/en/hubstudio/',
        ),
        'errors': VendorDocsLink(
            topic='hubstudioErrors',
            zh=('https://docs.vibe-sellers.com/hubstudio/#常见提示--报错'),
            en=(
                'https://docs.vibe-sellers.com/en/hubstudio/'
                '#common-messages--errors'
            ),
        ),
        'one_account': VendorDocsLink(
            topic='hubstudioOneAccount',
            zh=(
                'https://docs.vibe-sellers.com/hubstudio/'
                '#一台机器只支持一个账号'
            ),
            en=(
                'https://docs.vibe-sellers.com/en/hubstudio/'
                '#one-hubstudio-login-per-machine'
            ),
        ),
    },
    client_factory=make_client,
    win_app=HUBSTUDIO_WIN_APP,
    client_path_setting='hubstudio_client_path',
    # The task-agent guard (C3): the client's data dirs and kernels.
    # 'hubstudio-client' is the Electron userData dir (the sdk\cache
    # tree holds every env's browser profile — Cookies, Login Data);
    # 'hubstudio-client-updater' the updater; 'env-kit' the kernel
    # store (Core\chrome_*\hubstudio.exe runs with the env's
    # --user-data-dir). Matched as whole path segments, any location.
    private_paths=(
        'hubstudio-client',
        'hubstudio-client-updater',
        'env-kit',
    ),
    local_ports=(6873,),
)


class HubStudioBackend(InjectCdpBackend):
    """Route-B backend for the HubStudio anti-detect browser."""

    def __init__(self, client_factory: ClientFactory | None = None):
        super().__init__(client_factory or (lambda cfg: make_client(cfg)))

    async def start(self, browser_config: dict) -> BrowserSessionInfo:
        platform = get_platform()
        supported = HUBSTUDIO_VENDOR.platforms
        if platform not in supported:
            names = '/'.join(sorted(supported))
            raise UnsupportedPlatform(
                f'hubstudio supports {names}; this machine is {platform}'
            )
        return await super().start(browser_config)
