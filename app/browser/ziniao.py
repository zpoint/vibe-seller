"""
Ziniao anti-detect browser backend.

Communicates with the ziniao client via HTTP API to start/stop browser profiles,
then starts a CDP proxy so the agent's MCP Playwright can connect.

Credentials are loaded from ZiniaoAccount (via ziniao_account_id on the Store)
and passed in through the browser_config dict from BrowserManager.
"""

import asyncio
import json
import logging
import uuid

import aiohttp

from app.browser.base import BrowserBackend, BrowserSessionInfo
from app.browser.cdp_mux_proxy import CDPMuxProxy
from app.browser.downloads import KEEP_SINCE_KEY, prepare_download_dir
from app.browser.vendors import (
    CARDINALITY_MULTI,
    CLIENT_LAUNCH_MODE,
    KIND_ANTIDETECT,
    PICKER_CUSTOM,
    PROFILES_ACCOUNT,
    BrowserVendorSpec,
    VendorDocsLink,
)
from app.browser.win_app_locator import WinAppSpec
from app.browser.ziniao_answers import (
    leftover_window_failure,
    needs_human_login,
    with_request_id,
)
from app.browser.ziniao_processes import clear_singleton_locks
from app.browser.ziniao_store_window import (
    SURVIVED,
    confirm_closed,
    learn_user_data_dir,
    recall_window,
    remember_window,
)
from app.browser.ziniao_utils import (
    is_wsl,
    try_connect_ziniao,
    ziniao_host,
)
from app.config import LOCALHOST

logger = logging.getLogger(__name__)

#: Seconds one ``startBrowser`` call to the Ziniao client may take.
#: Ziniao's WebDriver guide asks for at least 120 s on its calls; cold
#: starts were seen at 10-33 s. Capped below the wrapper's start phase
#: (``app/browser/wrapper_start.START_PHASE_BUDGET_S``, 110 s, itself
#: under the agent's 120 s per-command ceiling) so one call fits in one
#: phase; a launch that outlives the agent's call still finishes, and
#: the agent's next run finds the browser up.
ZINIAO_START_BROWSER_TIMEOUT_S = 100

# Ziniao's install descriptor, carried on the spec so the locator serves
# it from the registry (win_app_locator's ZINIAO_SPEC attribute resolves
# here).
ZINIAO_WIN_APP = WinAppSpec(
    key='ziniao',
    display_name='Ziniao',
    exe_names=('ziniao.exe',),
    match_tokens=('ziniao', '紫鸟'),
    dir_names=('ziniao', '紫鸟', '紫鸟浏览器'),
)

# Metadata ONLY (the refactor's R6): ziniao's flows, credential storage
# and picker UI stay on their own paths. The spec records the SHAPE so
# the later migration needs no redesign: an account list (multi) with
# per-account credentials, profiles listed per selected account, and a
# launch-mode client. See ~/vendor-refactor-glm/REPORT.md § "How ziniao
# would map onto the spec".
#
# private_paths / local_ports (agent guard metadata): the install dirs
# by name (ziniao / 紫鸟 / 紫鸟浏览器), and the client's local API port
# — 16851 is the default socket_port a store's browser_config carries
# (a custom port is a documented limit: the adapter talks to it, and a
# task agent must not talk to any of them).
ZINIAO_VENDOR = BrowserVendorSpec(
    key='ziniao',
    display_name_en='Ziniao',
    display_name_zh='紫鸟',
    kind=KIND_ANTIDETECT,
    account_cardinality=CARDINALITY_MULTI,
    lists_profiles=True,
    profiles_scope=PROFILES_ACCOUNT,
    picker_kind=PICKER_CUSTOM,
    client_kind=CLIENT_LAUNCH_MODE,
    win_app=ZINIAO_WIN_APP,
    private_paths=('ziniao', '紫鸟', '紫鸟浏览器'),
    local_ports=(16851,),
    docs={
        'setup': VendorDocsLink(
            topic='ziniaoSetup',
            zh='https://docs.vibe-sellers.com/ziniao/',
            en='https://docs.vibe-sellers.com/en/ziniao/',
        ),
    },
)

# updateCore downloads all browser kernels. Run it once per process,
# serialized so concurrent fan-out starts don't each loop the API, and
# best-effort/bounded so a slow or unreachable client can't block a start
# (kernels missing → startBrowser stales → per-store retry handles it).
_core_updated = False
_core_lock = asyncio.Lock()


async def update_ziniao_core(socket_port: int, user_info: dict) -> None:
    """Download browser kernels once before opening stores (best-effort).

    Mirrors the official demo's ``update_core``. Bounded and serialized so
    it can never multi-minute-block concurrent starts; see
    docs/ziniao-concurrency.md.
    """
    global _core_updated
    async with _core_lock:
        if _core_updated:
            return
        data = {'action': 'updateCore', **user_info}
        for _ in range(6):
            result, _h = await try_connect_ziniao(
                socket_port, with_request_id(data), timeout=15
            )
            if result is None:
                await asyncio.sleep(2)
                continue
            code = str(result.get('statusCode'))
            if code in ('0', '-10003'):
                _core_updated = True  # done, or client too old to support it
                return
            await asyncio.sleep(2)


class ZiniaoBackend(BrowserBackend):
    """Start/stop ziniao browser profiles and connect via CDP."""

    def __init__(self):
        self._proxy: CDPMuxProxy | None = None
        # Per-store stopBrowser payload + control-app port, captured at
        # start() so stop() can actually terminate the Ziniao env (not
        # just the mux proxy). Per-store safe: stopBrowser closes THIS
        # env only, never the shared Ziniao client.
        self._stop_data: dict | None = None
        self._socket_port: int | None = None
        # This store's window, by its profile directory (learned at a
        # successful start, remembered across restarts): what stop()
        # and a failed start check is really closed.
        self._store_key: str | None = None
        self._window_dir: str | None = None

    async def _close_own_window(self) -> str | None:
        """stopBrowser this store, then make sure its window is gone.

        Ziniao's answer alone proves nothing (a wedged client answers
        and leaves the window open), so the store's own processes are
        checked and, past a bounded wait, closed — only this store's,
        matched by its profile directory. Returns the outcome
        (``ABSENT`` / ``EXITED`` / ``FORCE_CLOSED`` / ``SURVIVED``), or
        None when the window cannot be checked (directory unknown).
        """
        result, _h = await try_connect_ziniao(
            self._socket_port, with_request_id(self._stop_data), timeout=10
        )
        return await confirm_closed(self._window_dir, result)

    async def start(self, browser_config: dict) -> BrowserSessionInfo:
        """Start this store, cleaning up its env if any launch stage fails.

        BrowserManager discards a failed backend before the immediate retry,
        so the backend itself must close a half-started proxy and this store's
        env. ``stop`` only sends this profile's stopBrowser payload; it never
        stops another store or the shared Ziniao client.
        """
        try:
            return await self._start(browser_config)
        except BaseException:
            # Preserve the launch error (including cancellation); stop() is
            # best-effort and already guards each cleanup phase.
            await self.stop(BrowserSessionInfo())
            raise

    async def _start(self, browser_config: dict) -> BrowserSessionInfo:
        # Credentials come from ZiniaoAccount (injected by BrowserManager)
        company = browser_config.get('company', '')
        username = browser_config.get('username', '')
        password = browser_config.get('password', '')
        socket_port = int(browser_config.get('socket_port', 16851))
        browser_oauth = browser_config.get('browser_oauth', '')
        proxy_port = int(browser_config.get('proxy_port', 9222))

        user_info = {
            'company': company,
            'username': username,
            'password': password,
        }

        # The client is already up: BrowserManager.start_session runs
        # ensure_ziniao_running BEFORE taking the global launch lock, so a
        # client (re)start — up to minutes — never runs in here and never
        # starves other stores. If it died since, startBrowser fails for
        # this store only and the next start brings it back.

        # Download all browser kernels once (before opening any store) so a
        # per-store startBrowser never blocks on a kernel download. Mirrors
        # the official ziniao_webdriver demo. Best-effort.
        await update_ziniao_core(socket_port, user_info)

        # Start browser profile via ziniao API
        start_data = {
            'action': 'startBrowser',
            'isWaitPluginUpdate': 0,
            'isHeadless': 0,
            'isWebDriverReadOnlyMode': 0,
            'cookieTypeLoad': 0,
            'cookieTypeSave': 0,
            'runMode': '1',
            'isLoadUserPlugin': False,
            'pluginIdType': 1,
            'privacyMode': 0,
            'notPromptForDownload': 1,
            **user_info,
        }
        if browser_oauth.isdigit():
            start_data['browserId'] = browser_oauth
        else:
            start_data['browserOauth'] = browser_oauth

        # Ziniao's startBrowser is flaky: it can return statusCode 0 + a
        # debuggingPort whose DevTools never initialises ("stale launch").
        # This is NONDETERMINISTIC and PER-STORE (verified — see
        # docs/ziniao-concurrency.md). Recover per store: stopBrowser this
        # env and retry startBrowser. NEVER restart the shared Ziniao client
        # here — a client kill destroys every OTHER store's live browser and
        # cascades into a machine-wide outage. We probe the raw port after
        # each startBrowser, bounded to MAX_ZINIAO_ATTEMPTS.
        stop_data: dict = {'action': 'stopBrowser', **user_info}
        if browser_oauth.isdigit():
            stop_data['browserId'] = browser_oauth
        else:
            stop_data['browserOauth'] = browser_oauth
        self._stop_data = stop_data
        self._socket_port = socket_port
        self._store_key = browser_oauth
        self._window_dir = await asyncio.to_thread(recall_window, browser_oauth)
        MAX_ZINIAO_ATTEMPTS = 4
        cdp_port = None
        target_host = None
        for attempt in range(1, MAX_ZINIAO_ATTEMPTS + 1):
            logger.info(
                'Starting ziniao browser (oauth=%s, port=%d, attempt %d/%d)',
                browser_oauth,
                socket_port,
                attempt,
                MAX_ZINIAO_ATTEMPTS,
            )
            # try_connect_ziniao handles mirrored (127.0.0.1) and NAT
            # (gateway IP) modes on WSL.
            result, host_used = await try_connect_ziniao(
                socket_port,
                with_request_id(start_data),
                timeout=ZINIAO_START_BROWSER_TIMEOUT_S,
            )
            if not result or str(result.get('statusCode')) != '0':
                # Typically this store's window is still open from an
                # earlier run (Ziniao then answers -10000: it cannot take
                # the old window over). Close it — stopBrowser, then this
                # store's own processes if they outlive it — and retry
                # once. A window that cannot be closed fails every retry
                # the same way, so it ends the start with what to do.
                logger.warning(
                    'startBrowser failed (%s), closing this store window '
                    'and retrying',
                    json.dumps(result, ensure_ascii=False)
                    if result
                    else 'no response',
                )
                if await self._close_own_window() == SURVIVED:
                    human = needs_human_login(result)
                    if human is not None:
                        raise human
                    raise leftover_window_failure(result)
                result, host_used = await try_connect_ziniao(
                    socket_port,
                    with_request_id(start_data),
                    timeout=ZINIAO_START_BROWSER_TIMEOUT_S,
                )
                if not result or str(result.get('statusCode')) != '0':
                    detail = (
                        json.dumps(result, ensure_ascii=False)
                        if result
                        else 'no response'
                    )
                    human = needs_human_login(result)
                    if human is not None:
                        raise human
                    raise RuntimeError(
                        f'Ziniao startBrowser failed after '
                        f'stopBrowser retry: {detail}'
                    )
            logger.info('Connected to Ziniao via %s', host_used)

            cdp_port = result.get('debuggingPort')
            if not cdp_port:
                raise RuntimeError(
                    f'Ziniao response missing debuggingPort: {result}'
                )
            # Resolve the host where Ziniao's CDP is listening: 127.0.0.1
            # in mirrored mode, else the gateway IP (NAT mode).
            target_host = (
                LOCALHOST
                if host_used == LOCALHOST
                else await asyncio.to_thread(ziniao_host)
            )
            logger.info(
                'Ziniao browser started, CDP port: %s (host %s)',
                cdp_port,
                target_host,
            )

            # Verify the browser ACTUALLY came up on that port before we
            # build the proxy against it, AND that Ziniao finished
            # wiring its own instrumentation into it (see
            # _instrumentation_live — a port-only check passes for an
            # env whose SBP layer never loaded, which is unusable).
            if await self._cdp_port_reachable(target_host, int(cdp_port)):
                if await self._instrumentation_live(target_host, int(cdp_port)):
                    break
                logger.warning(
                    'Ziniao env on %s:%s came up WITHOUT its instrumentation '
                    '(SBP not injected: navigator.webdriver leaks true, so '
                    'no account auto-fill / OTP / passkey overlay, and the '
                    'platform will treat the session as a bot) — attempt '
                    '%d/%d.',
                    target_host,
                    cdp_port,
                    attempt,
                    MAX_ZINIAO_ATTEMPTS,
                )
            else:
                logger.warning(
                    'Ziniao reported startBrowser success but CDP %s:%s is '
                    'unreachable (stale launch) — attempt %d/%d.',
                    target_host,
                    cdp_port,
                    attempt,
                    MAX_ZINIAO_ATTEMPTS,
                )
            if attempt >= MAX_ZINIAO_ATTEMPTS:
                raise RuntimeError(
                    f'Ziniao reported a browser on {target_host}:{cdp_port} '
                    f'but it never came up healthy (unreachable, or up '
                    f'without its instrumentation layer) after '
                    f'{MAX_ZINIAO_ATTEMPTS} startBrowser attempts. This '
                    f'store failed to launch; other stores are unaffected. '
                    f'Retry the task — if it persists, the Ziniao client may '
                    f'need a restart: close it completely and the next '
                    f'start relaunches it.'
                )
            # Per-store recovery: close THIS env and let the loop retry
            # startBrowser. Deliberately no shared-client restart — that
            # would tear down every other store's live browser.
            await self._learn_window(int(cdp_port), result)
            await self._close_own_window()
            # A common cause of stale launches: an earlier unclean shutdown
            # (crash / SIGKILL) left stale Chrome SingletonLock/Socket/Cookie
            # files in this store's user-data dir, so Chrome comes up without
            # binding its debug port. stopBrowser closed the env, so it's now
            # safe to clear them before retrying. See docs/ziniao-concurrency.md.
            clear_singleton_locks(result.get('userData'))
        # cdp_port / target_host now point at a reachable browser.
        await self._learn_window(int(cdp_port), result)

        # Stable per-store download directory so every browser-use
        # CLI invocation saves files to the same place (instead of
        # each creating a random /tmp/browser-use-downloads-*/ dir).
        slug = browser_config.get('store_slug', 'default')
        dl_dir = await asyncio.to_thread(
            prepare_download_dir, slug, browser_config.get(KEEP_SINCE_KEY)
        )

        # Start multi-client CDP proxy: listens on 127.0.0.1:proxy_port,
        # connects upstream (WebSocket) to target_host:cdp_port.
        # Multiple browser-use CLI processes connect via
        # ws://127.0.0.1:{proxy_port}/client-{task_id}.
        # keep_last_page=True: Ziniao opens each env on a single
        # launcher/seller-central page that IS the environment's window.
        # The mux's startup orphan-tab cleanup must never close the last
        # page — closing it closes the browser and tears the whole
        # environment down on Ziniao 6.26.x (network SDK aborts with
        # 'ContainerId is missing', CDP dies ~15s later). Verified:
        # closing the env's last page kills it even 25s after it is fully
        # established; keeping any one page open keeps the env alive.
        async def _relaunch_upstream() -> tuple[int, str] | None:
            """Self-heal hook for the mux proxy — re-open THIS store only.

            Ziniao's ``debuggingPort`` rotates on every startBrowser and
            dies when the browser goes away (e.g. a server restart tore down
            the in-process proxy and the upstream port is now stale), so a
            proxy that only retries the original port serves 502 forever.
            This re-opens *this store's* env (stopBrowser + startBrowser) and
            returns the FRESH reachable ``(port, host)`` so the proxy can
            repoint. It deliberately does NOT restart the shared Ziniao
            client — that would tear down every OTHER store's live browser
            and cascade (see docs/ziniao-concurrency.md). Returns None when
            it cannot recover.
            """
            try:
                await self._close_own_window()
                result, host_used = await try_connect_ziniao(
                    socket_port,
                    with_request_id(start_data),
                    timeout=ZINIAO_START_BROWSER_TIMEOUT_S,
                )
                if not result or str(result.get('statusCode')) != '0':
                    return None
                new_port = result.get('debuggingPort')
                if not new_port:
                    return None
                new_host = (
                    LOCALHOST
                    if host_used == LOCALHOST
                    else await asyncio.to_thread(ziniao_host)
                )
                if not await self._cdp_port_reachable(new_host, int(new_port)):
                    return None
                await self._learn_window(int(new_port), result)
                logger.info(
                    'Ziniao upstream self-healed (per-store): fresh CDP %s:%s',
                    new_host,
                    new_port,
                )
                return int(new_port), new_host
            except Exception as e:
                logger.warning('Ziniao upstream self-heal failed: %s', e)
                return None

        self._proxy = CDPMuxProxy(
            listen_port=proxy_port,
            target_port=int(cdp_port),
            target_host=target_host,
            download_dir=str(dl_dir),
            keep_last_page=True,
            relaunch_upstream=_relaunch_upstream,
            instance_id=browser_config.get('vibe_instance_id'),
            listen_sock=browser_config.get('proxy_socket'),
        )
        await self._proxy.start()

        logger.info(
            'CDPMuxProxy ready: %s:%d -> %s:%s (instance %s)',
            LOCALHOST,
            proxy_port,
            target_host,
            cdp_port,
            self._proxy.instance_id or '<none>',
        )

        # Verify the proxy can connect to the browser via HTTP.
        test_timeout = 5
        test_url = f'http://{LOCALHOST}:{proxy_port}/json/version'
        logger.debug(
            'Testing CDP proxy connectivity (%s, timeout=%ds)...',
            test_url,
            test_timeout,
        )
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    test_url,
                    timeout=aiohttp.ClientTimeout(total=test_timeout),
                ) as resp:
                    data = await resp.json()
                    if data.get('webSocketDebuggerUrl'):
                        logger.debug('CDP proxy connectivity test passed')
                    else:
                        logger.warning(
                            'CDP proxy test: unexpected response: %s',
                            data,
                        )
        except TimeoutError:
            if is_wsl() and target_host != LOCALHOST:
                raise RuntimeError(
                    f'Cannot connect to Ziniao browser debugging port '
                    f'({target_host}:{cdp_port}). '
                    f'\n\nIf you are using WSL2 NAT mode, the browser is '
                    f'listening on Windows localhost, which is not '
                    f'accessible from WSL via the gateway IP. '
                    f'\n\nTo fix this, either:'
                    f'\n  Option 1: Switch WSL to mirrored networking mode:'
                    f'\n    1. Edit C:\\Users\\%USERNAME%\\.wslconfig'
                    f'\n    2. Change networkingMode=nat to '
                    f'networkingMode=mirrored'
                    f'\n    3. Run: wsl --shutdown'
                    f'\n    4. Restart WSL and the server'
                    f'\n  Option 2: Restart Ziniao to get a fresh debugging port'
                ) from None
            raise RuntimeError(
                f'CDP proxy connection test timed out after {test_timeout}s. '
                f'The browser may not be accepting connections.'
            ) from None
        except Exception as e:
            logger.warning('CDP proxy connectivity test failed: %s', e)

        # Ziniao may destroy externally-created targets while
        # still initialising.  Verify a test target survives
        # before declaring the session ready.
        await self._wait_for_target_stability(proxy_port)

        return BrowserSessionInfo(
            cdp_port=int(cdp_port),
        )

    async def _learn_window(self, cdp_port: int, result: dict) -> None:
        """Record which profile directory this store's window runs with."""
        found = await asyncio.to_thread(
            learn_user_data_dir, cdp_port, result.get('userData')
        )
        if not found or not self._store_key:
            return
        self._window_dir = found
        await asyncio.to_thread(remember_window, self._store_key, found)

    @staticmethod
    async def _cdp_port_reachable(
        host: str,
        port: int,
        *,
        attempts: int = 4,
        delay: float = 2.0,
    ) -> bool:
        """True if Chrome's CDP endpoint answers on host:port.

        Retries a few times over ~6s so a slow-but-healthy launch is not
        mistaken for the stale-launch state (which never binds the port
        at all). Probes the RAW Ziniao port directly, before the mux
        proxy is built against it.
        """
        url = f'http://{host}:{port}/json/version'
        for i in range(attempts):
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        url,
                        timeout=aiohttp.ClientTimeout(total=5),
                    ) as resp:
                        data = await resp.json()
                        if data.get('webSocketDebuggerUrl'):
                            return True
            except Exception:
                pass
            if i < attempts - 1:
                await asyncio.sleep(delay)
        return False

    @staticmethod
    async def _instrumentation_live(
        host: str,
        port: int,
        *,
        attempts: int = 3,
        delay: float = 1.5,
    ) -> bool:
        """True unless the env is PROVEN to be missing Ziniao's own layer.

        ``_cdp_port_reachable`` only proves *Chrome* is up. Ziniao
        additionally injects its SBP content scripts into every page —
        that layer is what masks ``navigator.webdriver``, auto-fills the
        store account, and renders the ``紫鸟验证码服务`` OTP and
        ``已托管账号Passkey`` overlays. An env can bind its debug port
        with SBP dead; agents handed such a browser see no auto-fill,
        leak ``webdriver=true`` to the platform, and get bounced to
        ``/ap/signin`` on a login they cannot win. Probing the raw port
        (before the mux exists) closes that gap.

        Deliberately asymmetric: return False only on a *positive*
        reading of ``navigator.webdriver === true`` on a real http(s)
        page. Anything inconclusive (no page target yet, still on
        about:blank, eval error) returns True so a probe failure can
        never become a store-wide outage.
        """
        list_url = f'http://{host}:{port}/json/list'
        expr = 'navigator.webdriver === true'
        for i in range(attempts):
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        list_url,
                        timeout=aiohttp.ClientTimeout(total=5),
                    ) as resp:
                        targets = await resp.json()
                    pages = [
                        t
                        for t in targets
                        if t.get('type') == 'page'
                        and str(t.get('url', '')).startswith('http')
                        and t.get('webSocketDebuggerUrl')
                    ]
                    if not pages:
                        # Launcher page hasn't navigated yet — no verdict.
                        if i < attempts - 1:
                            await asyncio.sleep(delay)
                        continue
                    ws_url = pages[0]['webSocketDebuggerUrl']
                    async with session.ws_connect(ws_url, timeout=10) as ws:
                        await ws.send_json({
                            'id': 1,
                            'method': 'Runtime.evaluate',
                            'params': {
                                'expression': expr,
                                'returnByValue': True,
                            },
                        })
                        deadline = asyncio.get_event_loop().time() + 8
                        while asyncio.get_event_loop().time() < deadline:
                            remaining = (
                                deadline - asyncio.get_event_loop().time()
                            )
                            msg = await asyncio.wait_for(
                                ws.receive_json(), timeout=remaining
                            )
                            if msg.get('id') != 1:
                                continue
                            leaked = (
                                msg.get('result', {})
                                .get('result', {})
                                .get('value')
                            )
                            # Only a positive leak is a verdict; False
                            # (masked) and None (eval error) both pass.
                            return leaked is not True
            except Exception as e:
                logger.debug('Instrumentation probe attempt %d: %s', i + 1, e)
            if i < attempts - 1:
                await asyncio.sleep(delay)
        # Never got a reading — do not block the launch on that.
        logger.debug(
            'Instrumentation probe inconclusive for %s:%s — proceeding',
            host,
            port,
        )
        return True

    @staticmethod
    async def _wait_for_target_stability(
        proxy_port: int,
        *,
        max_retries: int = 3,
        survival_secs: float = 5.0,
    ) -> None:
        """Create a test target and verify Ziniao doesn't kill it.

        Creates a target with a real HTTP URL (not about:blank)
        because Ziniao may only destroy targets that trigger
        navigation/redirects during its late-stage initialization.
        The blank page survives but navigated pages get killed.

        If the target is destroyed within ``survival_secs``,
        wait and retry.  This guards against the race where
        the CDP proxy responds to /json/version but Ziniao's
        browser hasn't finished initialising yet.
        """
        ws_url = (
            f'ws://{LOCALHOST}:{proxy_port}'
            f'/client-stability-{uuid.uuid4().hex[:8]}'
        )
        for attempt in range(1, max_retries + 1):
            destroyed = False
            target_id = None
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect(ws_url, timeout=10) as ws:
                        # Create test target with a real URL
                        # (about:blank doesn't trigger navigation
                        # so it gives false confidence)
                        await ws.send_json({
                            'id': 1,
                            'method': 'Target.createTarget',
                            'params': {
                                'url': 'https://example.com',
                            },
                        })
                        # Wait for createTarget response and
                        # watch for targetDestroyed events.
                        deadline = (
                            asyncio.get_event_loop().time() + survival_secs
                        )
                        while asyncio.get_event_loop().time() < deadline:
                            remaining = (
                                deadline - asyncio.get_event_loop().time()
                            )
                            if remaining <= 0:
                                break
                            try:
                                msg = await asyncio.wait_for(
                                    ws.receive_json(),
                                    timeout=remaining,
                                )
                            except TimeoutError:
                                break
                            # Capture target ID from response
                            if msg.get('id') == 1 and 'result' in msg:
                                target_id = msg['result'].get('targetId')
                            # Check for destruction
                            if msg.get('method') == 'Target.targetDestroyed':
                                tid = msg.get('params', {}).get('targetId', '')
                                if tid == target_id:
                                    destroyed = True
                                    break

                        # Clean up test target
                        if target_id and not destroyed:
                            await ws.send_json({
                                'id': 2,
                                'method': 'Target.closeTarget',
                                'params': {
                                    'targetId': target_id,
                                },
                            })
                            try:
                                await asyncio.wait_for(
                                    ws.receive_json(),
                                    timeout=2,
                                )
                            except TimeoutError:
                                pass

            except Exception as e:
                logger.warning(
                    'Target stability check attempt %d failed: %s',
                    attempt,
                    e,
                )
                destroyed = True

            if not destroyed:
                logger.info(
                    'Ziniao target stability confirmed (attempt %d, %.1fs)',
                    attempt,
                    survival_secs,
                )
                return

            logger.warning(
                'Ziniao target destroyed within %.1fs '
                '(attempt %d/%d), waiting for init...',
                survival_secs,
                attempt,
                max_retries,
            )
            if attempt < max_retries:
                await asyncio.sleep(2 * attempt)  # backoff

        logger.warning(
            'Ziniao target stability not confirmed after %d '
            'retries — proceeding anyway',
            max_retries,
        )

    async def stop(self, info: BrowserSessionInfo) -> None:
        try:
            if self._proxy:
                if self._proxy.has_active_clients():
                    logger.warning(
                        'CDPMuxProxy still has active clients — stopping anyway'
                    )
                await self._proxy.stop()
                self._proxy = None
        except Exception as e:
            logger.warning(f'Error stopping ziniao backend: {e}')
        # Terminate the Ziniao browser ENV itself (per-store stopBrowser
        # — never the shared client). Without this, stop() only tore
        # down the proxy and the Chromium env lived forever, piling up
        # tabs until store deletion or a machine reboot.
        if self._stop_data and self._socket_port:
            try:
                await self._close_own_window()
            except Exception as e:
                logger.warning('Ziniao stopBrowser failed: %s', e)
            finally:
                self._stop_data = None
                self._socket_port = None
