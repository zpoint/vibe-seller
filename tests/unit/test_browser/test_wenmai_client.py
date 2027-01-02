"""RealWenmaiClient against a fake 稳卖 API server (the live shapes).

The HTTP layer, pagination, the two logged-out shapes, typed error
mapping, the account check, the middle-page click (over a real fake
CDP WebSocket target) and the launch/readiness flow — all on the
shapes verified live 2026-11-27 (client v5.1.0715). Placeholder data
only.
"""

import asyncio
from unittest import mock

from aiohttp import web
import pytest

from app.browser.adapters import wenmai_cdp, wenmai_dom
import app.browser.adapters.wenmai_client as mod
from app.browser.adapters.wenmai_client import RealWenmaiClient
from app.browser.inject.client import OpenedStore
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
from tests import host_guard
from tests.host_guard import beside_port
from tests.unit.test_browser.fake_wenmai_api import (
    FakeMiddlePageCdp,
    FakeWenmaiApi,
    _env,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    # The documented 0.5 s gap is real life, not CI.
    monkeypatch.setattr(RealWenmaiClient, 'min_interval_s', 0.0)


@pytest.fixture
async def api():
    server = FakeWenmaiApi()
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


def _client(api: FakeWenmaiApi, cfg: dict | None = None) -> RealWenmaiClient:
    merged = {'api_port': api.port, **(cfg or {})}
    return RealWenmaiClient(merged)


class _FakeProc:
    def __init__(self):
        self.launched = False
        self.locate_error = None
        #: The recovery surface: the 3980 owner (pid, exe) or None,
        #: how many processes a kill would stop, and the located exe.
        self.port_owner_result: tuple[int, str | None] | None = None
        self.kill_count = 0
        self.killed = 0
        self.exe = r'C:\Program Files\WenMaiAIBrowser\WenMaiAIBrowser.exe'

    def launch(self):
        self.launched = True
        return True

    def main_pid(self):
        return 4242

    def exe_path(self):
        return self.exe

    def exe_path_script(self):
        return "$exe='C:\\demo\\app.exe';"

    def port_owner(self, api_port=3980):
        return self.port_owner_result

    def kill_main_client(self):
        self.killed += 1
        return self.kill_count


def _hermetic(client: RealWenmaiClient, monkeypatch) -> _FakeProc:
    """Pin the client to a FAKE process layer (Windows pick).

    Tests that reach the never-ready recovery round would otherwise
    drive the REAL Windows layer — and on a WSL host PowerShell
    interop makes that a live kill/launch against the host machine.
    The fake's defaults (no port owner, no stale processes, a no-op
    launch) make the recovery round a relaunch that changes nothing,
    which is exactly what these bounded-failure tests assert.
    """
    proc = _FakeProc()
    monkeypatch.setattr(mod, 'get_platform', lambda: 'windows')
    monkeypatch.setattr(mod, 'WenmaiProcessLayer', lambda _p=None: proc)
    client._proc = proc
    return proc


# ── is_logged_out: the ONE function, both shapes ─────────────────────


def test_is_logged_out_relayed_shape():
    c = RealWenmaiClient({})
    assert c.is_logged_out(
        200,
        {
            'method': 'queryEnvV2',
            'msg': '认证失败，无法访问系统资源',
            'status': 'error',
            'code': '400',
        },
    )


def test_is_logged_out_user_info_shape():
    # getUserInfo answers code 200 with token null when logged out —
    # code 200 still means logged out there.
    c = RealWenmaiClient({})
    assert c.is_logged_out(
        200, {'response': {'code': 200, 'msg': '认证失败…', 'token': None}}
    )


def test_is_logged_out_negative_controls():
    c = RealWenmaiClient({})
    assert not c.is_logged_out(
        200, {'response': {'code': 200, 'msg': 'success', 'token': 'tok'}}
    )
    assert not c.is_logged_out(
        200, {'response': {'code': 200, 'total': 0, 'envs': []}}
    )
    assert not c.is_logged_out(200, None)
    assert not c.is_logged_out(200, {})


# ── list_stores ──────────────────────────────────────────────────────


async def test_list_stores_pages_until_total(api):
    api.stores = [_env(100000000000 + i, f'demo-{i}') for i in range(150)]
    stores = await _client(api).list_stores()
    assert len(stores) == 150
    assert api.call_log.count('queryEnvV2') == 2  # 100 + 50
    assert stores[0].ref == '100000000000'
    assert stores[149].name == 'demo-149'


async def test_list_stores_carries_device_bound_state(api):
    api.stores = [
        _env(100000000001, 'bound-store', ip_id=100200300),
        _env(100000000002, 'unbound-store', ip_id=None),
    ]
    stores = await _client(api).list_stores()
    by_name = {s.name: s for s in stores}
    assert by_name['bound-store'].available is True
    assert by_name['bound-store'].unavailable_reason == ''
    assert by_name['unbound-store'].available is False
    # The reason is a stable TOKEN the frontend translates; the
    # vendor's own words ride in the detail.
    assert by_name['unbound-store'].unavailable_reason == 'no_device'
    # W4-3: no vendor field carries its own wording — the detail is
    # empty and the TOKEN is what the frontend translates.
    assert by_name['unbound-store'].unavailable_detail == ''


async def test_list_stores_logged_out_is_login_required(api):
    api.logged_out = True
    with pytest.raises(LoginRequired):
        await _client(api).list_stores()


async def test_list_stores_negative_control_success(api):
    # Twist: the same server, logged in → a real list, never an error.
    api.logged_out = False
    stores = await _client(api).list_stores()
    assert [s.name for s in stores] == ['demo-store']


# ── open_store ───────────────────────────────────────────────────────


async def test_open_store_parses_the_cdp_endpoint(api):
    cdp = FakeMiddlePageCdp()
    await cdp.start()
    try:
        api.cdp_port = cdp.port
        opened = await _client(api).open_store('100000000001')
        assert opened.cdp_host == '127.0.0.1'
        assert opened.cdp_port == cdp.port
    finally:
        await cdp.stop()


async def test_open_store_reopen_returns_the_same_port(api):
    # Opening an already-open store returns the SAME pid and port —
    # a store opened by hand attaches without reopening.
    cdp = FakeMiddlePageCdp()
    await cdp.start()
    try:
        api.cdp_port = cdp.port
        client = _client(api)
        first = await client.open_store('100000000001')
        second = await client.open_store('100000000001')
        assert second.cdp_port == first.cdp_port
    finally:
        await cdp.stop()


async def test_open_store_device_unbound_is_store_unavailable(api):
    api.open_results[100000000001] = 'unbound'
    with pytest.raises(StoreUnavailable) as ei:
        await _client(api).open_store('100000000001')
    # Carries the vendor's own message plus the product fix hint.
    assert '未绑定' in str(ei.value)
    assert '稳卖' in str(ei.value)


async def test_open_store_unknown_id_is_store_not_found(api):
    with pytest.raises(StoreNotFound):
        await _client(api).open_store('999999999999')


async def test_open_store_firefox_kernel_is_unsupported(api):
    # A Firefox env answers with webdriverPath null and no debug port —
    # covered by a fake because no Firefox store exists to verify live.
    api.open_results[100000000001] = 'firefox'
    api.stores = [_env(100000000001, 'demo-store')]
    # The fake answers the firefox refusal before webdriverPath is seen;
    # exercise parse_opened's guard directly for the null-webdriverPath
    # shape, plus the end-to-end mapping for the refusal.
    with pytest.raises((UnsupportedKernel, CdpUnreachable)):
        await _client(api).open_store('100000000001')
    client = RealWenmaiClient({})
    with pytest.raises(UnsupportedKernel):
        client.parse_opened({
            'code': 200,
            'msg': 'success',
            'pid': 1,
            'selenium': '',
            'webdriverPath': None,
        })


async def test_open_store_logged_out_is_login_required(api):
    api.logged_out = True
    with pytest.raises(LoginRequired):
        await _client(api).open_store('100000000001')


# ── map_error: the ONE mapping function ──────────────────────────────


def test_map_error_covers_the_vendor_shapes():
    """The ONE mapping function — for the shapes the shared response
    path does NOT already handle (logged-out is is_logged_out's job,
    checked before map_error in api_call)."""
    c = RealWenmaiClient({})
    err = c.map_error(
        200,
        {
            'status': 'error',
            'code': '400',
            'msg': '当前店铺未绑定可用设备，无法启动',
        },
    )
    assert isinstance(err, StoreUnavailable)
    assert '稳卖' in str(err)  # the product fix hint lives HERE
    assert isinstance(
        c.map_error(200, {'status': 'error', 'code': '400', 'msg': 'boom'}),
        CdpUnreachable,
    )
    assert c.map_error(200, {'response': {'code': 200}}) is None
    assert c.map_error(200, None) is None


# ── open_store: a dead endpoint is closed and re-opened ──────────────


async def test_recover_wedged_env_recovers_a_dead_endpoint(api, monkeypatch):
    """A kernel the client still lists as open whose endpoint never
    answers (seen live: openEnv kept returning a port nothing listened
    on) is closed through the client and re-opened fresh. The recovery
    lives on the client (the backend calls it when the engine's CDP
    verification fails) so open_store stays the pure contract shape."""
    cdp = FakeMiddlePageCdp()
    await cdp.start()
    try:
        api.cdp_port = beside_port(cdp.port)  # dead: nothing listens there
        client = _client(api)
        flips = {'n': 0}

        async def fake_sleep(_s):
            flips['n'] += 1
            if flips['n'] >= 1:  # the re-open lands on the live port
                api.cdp_port = cdp.port

        monkeypatch.setattr(mod.asyncio, 'sleep', fake_sleep)
        # (the real probe is used; a refused port fails fast)
        opened = await client.recover_wedged_env(
            '100000000001', OpenedStore('127.0.0.1', beside_port(cdp.port))
        )
        assert opened.cdp_port == cdp.port
        assert 'closeEnv' in api.call_log  # the dead env was closed
    finally:
        await cdp.stop()


async def test_recover_wedged_env_waits_for_the_reopened_kernel(
    api, monkeypatch
):
    """A kernel that was just re-opened refuses its port for a second or
    two before it listens. That is a start, not a wedge: it must not be
    killed (seen live: every recovery killed the healthy kernel)."""
    cdp = FakeMiddlePageCdp()
    await cdp.start()
    try:
        port = cdp.port
        await cdp.stop()
        api.cdp_port = port  # the re-open's port; nothing listens yet
        client = _client(api)
        monkeypatch.setattr(
            client._proc,
            'kill_kernel_by_debug_port',
            lambda *_a: pytest.fail('a starting kernel was killed'),
        )

        late = []

        async def listen_late():
            await asyncio.sleep(1.0)
            await cdp.start(port)

        open_env = client._open_env

        async def open_then_listen(ref):
            opened = await open_env(ref)
            late.append(asyncio.create_task(listen_late()))
            return opened

        monkeypatch.setattr(client, '_open_env', open_then_listen)
        opened = await client.recover_wedged_env(
            '100000000001', OpenedStore('127.0.0.1', port)
        )
        await asyncio.gather(*late)
        assert opened.cdp_port == port
        assert len(late) == 1  # opened once, not again and again
    finally:
        await cdp.stop()


async def test_recover_wedged_env_dead_twice_is_cdp_unreachable(
    api, monkeypatch
):
    """Negative control: the re-opened endpoint is STILL dead after a
    confirmed kernel kill → a clear CdpUnreachable naming the
    recovery, not a hang or a wrong error."""
    cdp = FakeMiddlePageCdp()
    await cdp.start()
    try:
        api.cdp_port = beside_port(cdp.port)  # dead now and after
        client = _client(api)
        monkeypatch.setattr(
            client, '_endpoint_answers', mock.AsyncMock(return_value=False)
        )
        kills = []

        def fake_kill(port, env_id):
            kills.append((port, env_id))
            return True  # the stuck kernel WAS identified and killed

        monkeypatch.setattr(
            client._proc, 'kill_kernel_by_debug_port', fake_kill
        )
        with pytest.raises(CdpUnreachable) as ei:
            await client.recover_wedged_env(
                '100000000001', OpenedStore('127.0.0.1', beside_port(cdp.port))
            )
        assert 'never answered' in str(ei.value)
        assert 'closeEnv' in api.call_log
        assert kills == [(beside_port(cdp.port), '100000000001')]
    finally:
        await cdp.stop()


async def test_recover_wedged_env_unidentified_kernel_is_a_safe_refusal(
    api, monkeypatch
):
    """W2: when the stuck kernel cannot be CONFIRMED as this store's
    (another app may hold the port), kill nothing and fail with the
    close-it-in-the-client hint — never guess at a kill."""
    cdp = FakeMiddlePageCdp()
    await cdp.start()
    try:
        api.cdp_port = beside_port(cdp.port)
        client = _client(api)
        monkeypatch.setattr(
            client, '_endpoint_answers', mock.AsyncMock(return_value=False)
        )
        kills = []

        def no_match_kill(port, env_id):
            kills.append((port, env_id))
            return False  # the three-check match found nothing

        monkeypatch.setattr(
            client._proc, 'kill_kernel_by_debug_port', no_match_kill
        )
        with pytest.raises(CdpUnreachable) as ei:
            await client.recover_wedged_env(
                '100000000001', OpenedStore('127.0.0.1', beside_port(cdp.port))
            )
        assert 'could not be identified for a safe kill' in str(ei.value)
        assert '稳卖 client' in str(ei.value)  # the operator hint
        assert len(kills) == 1  # the check ran once; nothing was killed
    finally:
        await cdp.stop()


# ── after_open: the middle page ──────────────────────────────────────


async def test_after_open_clicks_open_store_on_the_middle_page():
    cdp = FakeMiddlePageCdp()
    await cdp.start()
    try:
        client = RealWenmaiClient({})
        await client.after_open(OpenedStore('127.0.0.1', cdp.port))
        assert cdp.evals, 'the 打开店铺 button was never clicked'
        assert cdp.store_page_open is True
    finally:
        await cdp.stop()


async def test_after_open_waits_for_the_page_to_be_ready(monkeypatch):
    """The middle page renders async: openEnv answers when the KERNEL
    is up, but the button (and its handler) appears a moment later. A
    click fired before that is silently dropped — after_open must wait
    for readiness and click again, not lose the race (seen live)."""
    cdp = FakeMiddlePageCdp()
    await cdp.start()
    try:
        cdp.ready = False  # the page has not rendered its button yet
        client = RealWenmaiClient({})
        # Flip to ready after the first readiness probe.
        real_eval = wenmai_cdp.cdp_eval

        async def flipping_eval(target, js):
            if js == wenmai_dom.MIDDLE_READY_JS and not cdp.ready:
                cdp.ready = True
            return await real_eval(target, js)

        monkeypatch.setattr(wenmai_cdp, 'cdp_eval', flipping_eval)
        await client.after_open(OpenedStore('127.0.0.1', cdp.port))
        assert cdp.store_page_open is True
        # Every click on the fake is recorded; the lost-early-click
        # case would leave store_page_open False (the fake drops
        # clicks made before ready).
    finally:
        await cdp.stop()


async def test_after_open_skips_when_the_store_page_is_already_there():
    # 以后自动打开, or a person opened the store: the platform page
    # already exists → no click.
    cdp = FakeMiddlePageCdp()
    await cdp.start()
    try:
        cdp.store_page_open = True
        client = RealWenmaiClient({})
        await client.after_open(OpenedStore('127.0.0.1', cdp.port))
        assert cdp.evals == []
    finally:
        await cdp.stop()


async def test_after_open_negative_control_no_pages_never_raises(
    monkeypatch,
):
    # Twist: no middlePage target and no store page → warn + return
    # (the env IS open; the agent can navigate), never a raise.
    app = web.Application()

    async def empty(_r):
        return web.json_response([])

    app.router.add_get('/json/list', empty)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    empty_port = runner.addresses[0][1]
    try:
        # The 15 poll intervals are real 2 s waits in life; here the
        # loop's own bounded poll is what is under test, so let each
        # interval pass instantly instead of burning 30 s of CI.
        async def fake_sleep(_s):
            return None

        with monkeypatch.context() as patch:
            patch.setattr(mod.asyncio, 'sleep', fake_sleep)
            client = RealWenmaiClient({})
            await client.after_open(OpenedStore('127.0.0.1', empty_port))
    finally:
        await runner.cleanup()


# ── ensure_running: launch + relay readiness ─────────────────────────


async def test_ensure_running_launches_when_the_api_is_dead(monkeypatch):
    proc = _FakeProc()
    # The Windows pick: the fake proc below IS the Windows layer
    # (a mac host must not swap in the real Mac layer).
    monkeypatch.setattr(mod, 'get_platform', lambda: 'windows')
    monkeypatch.setattr(mod, 'WenmaiProcessLayer', lambda _p=None: proc)
    api = FakeWenmaiApi()
    await api.start()
    try:
        # The client's port points at a DEAD port first: only after
        # launch does the fake API answer (simulating the launch).
        # NB: launch runs via asyncio.to_thread, so it must be SYNC —
        # an async fake would return an un-awaited coroutine and the
        # readiness loop would spin on the dead port for its 120 s
        # budget (this exact hang was why the suite stalled).
        client = RealWenmaiClient({'api_port': beside_port(api.port)})

        def fake_launch():
            proc.launched = True
            client._port = api.port
            return True

        proc.launch = fake_launch
        await client.ensure_running()
        assert proc.launched
    finally:
        await api.stop()


async def test_ensure_running_raises_when_launch_fails(monkeypatch):
    proc = _FakeProc()
    proc.launch = lambda: False
    proc.locate_error = 'not found anywhere'
    # The Windows pick (see the launch test above): the refusal must
    # come from THIS fake proc's locate_error, not a real Mac locate.
    monkeypatch.setattr(mod, 'get_platform', lambda: 'windows')
    monkeypatch.setattr(mod, 'WenmaiProcessLayer', lambda _p=None: proc)
    # A port nothing listens on: the connect timeout bounds the hang
    # (an unbound loopback port on WSL hangs instead of refusing).
    monkeypatch.setattr(RealWenmaiClient, 'connect_timeout_s', 0.2)
    client = RealWenmaiClient({'api_port': 1})  # nothing listens
    with pytest.raises(ClientNotRunning):
        await client.ensure_running()


async def test_ensure_running_waits_for_a_slow_relay(api, monkeypatch):
    """The relay answers only after the main window loads — readiness
    is the RELAY answering, not the shell. First poll times out (the
    relay hangs past the call budget), the retry loop succeeds once
    the relay is up; ensure_running must ride through both."""
    api.slow_relay_s = 0.4  # longer than the client's call budget
    client = _client(api)
    monkeypatch.setattr(client, 'request_timeout_s', 0.05)
    polls = {'n': 0}

    async def fast_sleep(_s):
        polls['n'] += 1
        if polls['n'] >= 2:  # after the first timed-out poll: relay up
            api.slow_relay_s = 0.0

    with mock.patch.object(mod.asyncio, 'sleep', new=fast_sleep):
        await client.ensure_running()
    assert 'queryEnvV2' in api.call_log
    assert polls['n'] >= 1  # it polled, it did not assume ready


async def test_ensure_running_negative_control_dead_relay_raises(
    api, monkeypatch
):
    """Twist: the relay NEVER answers (window never loads) → a clear
    ClientNotRunning after the bounded budget, not an infinite wait.

    (The recovery round runs too — no stale client of the located
    install, a relaunch that changes nothing — and the SECOND budget
    is what finally raises, still bounded.)"""
    api.slow_relay_s = 5.0
    client = _client(api)
    _hermetic(client, monkeypatch)
    monkeypatch.setattr(client, 'request_timeout_s', 0.05)
    monkeypatch.setattr(client, 'relay_timeout_s', 0.3)
    with pytest.raises(ClientNotRunning):
        await client.ensure_running()


# ── the stale-client recovery (the user-reported 0.4.0 bug) ──────────
# Live evidence 2026-11-30, native Windows v0.4.0: something held the
# fixed API port 3980, the auto-launched client silently fell back to a
# random port, every refresh re-failed for the full 120 s budget, and
# only quitting the stale processes fixed it. The recovery mirrors the
# Ziniao startup rule: after the budget, a FOREIGN holder is named and
# never killed; OUR install's stale client is stopped and relaunched
# exactly once.


async def test_recovery_kills_our_stale_client_and_relaunches(api, monkeypatch):
    """A wedged client of OUR install holds the port and never becomes
    ready → it is stopped, the client is relaunched, readiness passes."""
    proc = _FakeProc()
    proc.port_owner_result = (111, proc.exe)  # ours, wedged
    proc.kill_count = 3
    monkeypatch.setattr(mod, 'get_platform', lambda: 'windows')
    monkeypatch.setattr(mod, 'WenmaiProcessLayer', lambda _p=None: proc)
    client = RealWenmaiClient({'api_port': beside_port(api.port)})
    monkeypatch.setattr(RealWenmaiClient, 'connect_timeout_s', 0.2)
    monkeypatch.setattr(client, 'relay_timeout_s', 0.6)
    monkeypatch.setattr(client, 'relay_poll_s', 0.05)

    def fake_launch():
        proc.launched = True
        # Electron single-instance: launching over the wedged client
        # is a no-op — the port stays dead (the reproduced bug).
        return True

    def fake_kill():
        proc.killed += 1
        # The stale holder dies: the port frees and the relaunched
        # client's API answers on it.
        client._port = api.port
        proc.port_owner_result = None
        return proc.kill_count

    proc.launch = fake_launch
    proc.kill_main_client = fake_kill
    await client.ensure_running()
    assert proc.killed == 1
    assert proc.launched


async def test_recovery_names_a_foreign_holder_and_never_kills(monkeypatch):
    """Another program holds the port → a precise port-conflict error,
    and the kill is never attempted."""
    proc = _FakeProc()
    proc.port_owner_result = (999, r'C:\Program Files\other\app.exe')
    monkeypatch.setattr(mod, 'get_platform', lambda: 'windows')
    monkeypatch.setattr(mod, 'WenmaiProcessLayer', lambda _p=None: proc)
    client = RealWenmaiClient({'api_port': 1})
    monkeypatch.setattr(RealWenmaiClient, 'connect_timeout_s', 0.2)
    monkeypatch.setattr(client, 'relay_timeout_s', 0.4)
    monkeypatch.setattr(client, 'relay_poll_s', 0.05)
    with pytest.raises(ClientNotRunning) as exc:
        await client.ensure_running()
    assert 'held by pid 999' in str(exc.value)
    assert proc.killed == 0


async def test_recovery_treats_an_unreadable_owner_as_foreign(monkeypatch):
    """A holder whose exe cannot be read is NOT provably ours → named,
    never killed (the same rule as the wedged-kernel refusal)."""
    proc = _FakeProc()
    proc.port_owner_result = (999, None)
    monkeypatch.setattr(mod, 'get_platform', lambda: 'windows')
    monkeypatch.setattr(mod, 'WenmaiProcessLayer', lambda _p=None: proc)
    client = RealWenmaiClient({'api_port': 1})
    monkeypatch.setattr(RealWenmaiClient, 'connect_timeout_s', 0.2)
    monkeypatch.setattr(client, 'relay_timeout_s', 0.4)
    monkeypatch.setattr(client, 'relay_poll_s', 0.05)
    with pytest.raises(ClientNotRunning) as exc:
        await client.ensure_running()
    assert 'unreadable executable' in str(exc.value)
    assert proc.killed == 0


async def test_recovery_names_a_foreign_snatch_after_the_kill(monkeypatch):
    """Live-found twist: after OUR stale client is stopped, the freed
    port can be snatched by a FOREIGN program — relaunching into that
    is futile, so the precise port-conflict error fires instead of a
    second doomed budget."""
    proc = _FakeProc()
    proc.port_owner_result = (111, proc.exe)  # ours, wedged
    proc.kill_count = 2
    monkeypatch.setattr(mod, 'get_platform', lambda: 'windows')
    monkeypatch.setattr(mod, 'WenmaiProcessLayer', lambda _p=None: proc)
    client = RealWenmaiClient({'api_port': 1})
    monkeypatch.setattr(RealWenmaiClient, 'connect_timeout_s', 0.2)
    monkeypatch.setattr(client, 'relay_timeout_s', 0.4)
    monkeypatch.setattr(client, 'relay_poll_s', 0.05)
    launches = {'n': 0}

    def fake_launch():
        launches['n'] += 1
        return True

    def fake_kill():
        proc.killed += 1
        # Our stale client dies — and a foreign program takes the port.
        proc.port_owner_result = (777, r'C:\Program Files\other\app.exe')
        return proc.kill_count

    proc.launch = fake_launch
    proc.kill_main_client = fake_kill
    with pytest.raises(ClientNotRunning) as exc:
        await client.ensure_running()
    assert 'held by pid 777' in str(exc.value)
    assert proc.killed == 1
    # The first-budget launch happened; the post-kill relaunch did NOT.
    assert launches['n'] == 1


async def test_recovery_is_bounded_to_one_round(api, monkeypatch):
    """The relaunch itself never becomes ready → a clear failure after
    the second budget, not an unbounded kill/relaunch loop."""
    proc = _FakeProc()
    proc.port_owner_result = (111, proc.exe)
    proc.kill_count = 2
    monkeypatch.setattr(mod, 'get_platform', lambda: 'windows')
    monkeypatch.setattr(mod, 'WenmaiProcessLayer', lambda _p=None: proc)
    client = RealWenmaiClient({'api_port': beside_port(api.port)})
    monkeypatch.setattr(RealWenmaiClient, 'connect_timeout_s', 0.2)
    monkeypatch.setattr(client, 'relay_timeout_s', 0.4)
    monkeypatch.setattr(client, 'relay_poll_s', 0.05)

    def fake_kill():
        proc.killed += 1
        proc.port_owner_result = None
        return proc.kill_count

    proc.kill_main_client = fake_kill
    with pytest.raises(ClientNotRunning) as exc:
        await client.ensure_running()
    assert 'relaunched' in str(exc.value)
    assert proc.killed == 1  # exactly one round


async def test_the_dead_port_beside_the_fake_is_never_a_guarded_one(
    api, monkeypatch
):
    """The fake API's port is whatever the system gave it; the dead
    port the client starts on used to be ``+ 1``. When the fake landed
    just below a port tests/host_guard.py reserves (50324 → 50325, the
    AdsPower default), the guard refused that connect."""
    proc = _FakeProc()
    monkeypatch.setattr(mod, 'get_platform', lambda: 'windows')
    monkeypatch.setattr(mod, 'WenmaiProcessLayer', lambda _p=None: proc)
    monkeypatch.setattr(
        host_guard,
        'REAL_CLIENT_PORTS',
        host_guard.REAL_CLIENT_PORTS | {api.port + 1},
    )
    client = RealWenmaiClient({'api_port': beside_port(api.port)})

    def fake_launch():
        proc.launched = True
        client._port = api.port
        return True

    proc.launch = fake_launch
    await client.ensure_running()
    assert proc.launched


async def test_ensure_running_waits_for_the_account_state(api, monkeypatch):
    """W5-4 cold-boot race (seen 2/2 in a native run after a client
    kill): the relay answers queryEnvV2 while getUserInfo is still
    loading. Readiness must include the account state — ensure_running
    WAITS past the load and returns only once getUserInfo has a
    definitive answer, so the login step right after cannot hit the
    loading window."""
    api.user_info_loading = True
    client = _client(api)
    monkeypatch.setattr(client, 'relay_poll_s', 0.02)

    async def finish_loading():
        await asyncio.sleep(0.15)  # the cold-boot account load
        api.user_info_loading = False

    task = asyncio.get_running_loop().create_task(finish_loading())
    try:
        await client.ensure_running()
    finally:
        await task
    # It polled getUserInfo through the loading window — the relay-only
    # shortcut is gone.
    assert api.call_log.count('getUserInfo') >= 2
    # And the account state is REALLY loaded at return: the login
    # step's own getUserInfo (the token read) answers cleanly.
    assert await client.is_logged_in() is True


async def test_ensure_running_times_out_when_user_info_never_loads(
    api, monkeypatch
):
    """Twist: the account state NEVER loads → a typed
    ClientNotRunning (naming the account state) after the bounded
    budget — never an infinite wait, never a green light into the
    login step."""
    api.user_info_loading = True
    client = _client(api)
    _hermetic(client, monkeypatch)
    monkeypatch.setattr(client, 'relay_poll_s', 0.02)
    monkeypatch.setattr(client, 'relay_timeout_s', 0.25)
    with pytest.raises(ClientNotRunning) as excinfo:
        await client.ensure_running()
    assert 'account state' in str(excinfo.value)


async def test_ensure_running_requires_stability_after_a_launch(monkeypatch):
    """The live W5-4 re-run found the deeper variant: a freshly
    LAUNCHED client answered getUserInfo definitively once (fast
    session restore), then briefly refused connections again while
    the rest of the boot completed (the rebind gap — the live shape
    was a refused connection; an error payload reads identically to
    the gate), then went stable. One answer races the gap, so a cold
    client is ready only after TWO consecutive definitive polls."""
    proc = _FakeProc()
    # The Windows pick (see the launch test above): the fake proc IS
    # the Windows layer — a mac host must not swap in the real Mac
    # layer and drive the live client.
    monkeypatch.setattr(mod, 'get_platform', lambda: 'windows')
    monkeypatch.setattr(mod, 'WenmaiProcessLayer', lambda _p=None: proc)
    api = FakeWenmaiApi()
    # getUserInfo per call: definitive (bind #1) → gap → stable.
    api.user_info_script = [False, True, False]
    await api.start()
    try:
        client = RealWenmaiClient({'api_port': beside_port(api.port)})

        def fake_launch():
            proc.launched = True
            client._port = api.port
            return True

        proc.launch = fake_launch
        monkeypatch.setattr(client, 'relay_poll_s', 0.02)
        await client.ensure_running()
        assert proc.launched
        # It rode through the gap: the first definitive answer started
        # the streak, the gap broke it, and it returned only after two
        # consecutive definitive polls (>= 4 getUserInfo calls: one
        # pre-gap, one in-gap, two consecutive post-gap).
        assert api.call_log.count('getUserInfo') >= 4
        # And the login step right after answers cleanly.
        assert await client.is_logged_in() is True
    finally:
        await api.stop()


# ── login state + account check ──────────────────────────────────────


async def test_is_logged_in_reads_the_token(api):
    assert await _client(api).is_logged_in() is True
    api.logged_out = True
    assert await _client(api).is_logged_in() is False


async def test_ensure_logged_in_noop_when_logged_in(api):
    client = _client(
        api,
        {
            'wenmai_company': 'acme',
            'wenmai_username': 'u',
            'wenmai_password': 'p',
        },
    )
    await client.ensure_logged_in()  # no inspector touched


async def test_ensure_logged_in_account_mismatch(api):
    # Logged in as a DIFFERENT company than the saved one → a clear
    # AccountMismatch; never an automatic logout.
    api.company = 'other-company'
    client = _client(
        api,
        {
            'wenmai_company': 'acme',
            'wenmai_username': 'u',
            'wenmai_password': 'p',
        },
    )
    with pytest.raises(AccountMismatch) as ei:
        await client.ensure_logged_in()
    assert 'other-company' in str(ei.value)


class _FakeInspector:
    """Renderer evals for the login flow: submitting the enterprise
    form flips the fake API's login state (the real client's token
    appears in getUserInfo once the login takes)."""

    def __init__(self, api, *, logs_in=True, form_result='OK'):
        self._api = api
        self._logs_in = logs_in
        self._form_result = form_result
        self.submitted = False
        self.opened = False

    async def open(self, pid):
        self.opened = True

    async def close(self):
        pass

    async def eval_in_renderer(self, js, **kw):
        if '企业名称' in js:  # the fill_enterprise_login_js payload
            # 'submitted' = the form's 登录 button was clicked, which
            # only happens when the fields were found and filled.
            if self._form_result == 'OK':
                self.submitted = True
                if self._logs_in:
                    self._api.logged_out = False
            return self._form_result
        return None


def _patch_login(monkeypatch, insp):
    # Pin the WINDOWS branch: these tests fake the Windows process
    # layer and inspector, so they must run on the Windows pick
    # whatever host executes the suite (on a mac host the Mac pick
    # would bypass both fakes — the #335 pattern).
    monkeypatch.setattr(mod, 'get_platform', lambda: 'windows')
    monkeypatch.setattr(mod, 'WenmaiProcessLayer', lambda _p=None: _FakeProc())
    monkeypatch.setattr(mod, 'InspectorSession', lambda _s: insp)


async def test_ensure_logged_in_auto_logs_in_via_the_inspector(
    api, monkeypatch
):
    api.logged_out = True
    insp = _FakeInspector(api)
    _patch_login(monkeypatch, insp)
    client = _client(
        api,
        {
            'wenmai_company': 'acme',
            'wenmai_username': 'u',
            'wenmai_password': 'p',
        },
    )
    await client.ensure_logged_in()
    assert insp.submitted and insp.opened
    # The poll confirmed the LOGIN (the API token), not a UI hash.
    assert await client.is_logged_in() is True


async def test_credentials_arrive_under_the_registry_key_names(
    api, monkeypatch
):
    """W1: the registry injects machine credentials as
    ``wenmai_<field>`` (vendor_creds.inject_vendor_config) — the client
    must read THOSE keys, or auto-login would find no credentials once
    the spec registers. The spec's own field keys stay
    company/username/password (declared in wenmai.py)."""
    api.logged_out = True
    insp = _FakeInspector(api)
    _patch_login(monkeypatch, insp)
    client = _client(
        api,
        {
            'wenmai_company': 'acme',
            'wenmai_username': 'u',
            'wenmai_password': 'p',
        },
    )
    await client.ensure_logged_in()
    assert insp.submitted  # the credentials were found and driven


async def test_neutral_credential_keys_are_not_read(api, monkeypatch):
    """Negative control: a config carrying ONLY the neutral field names
    (pre-registry shape) has no credentials as far as the client is
    concerned — LoginRequired, not a silent half-login."""
    api.logged_out = True
    insp = _FakeInspector(api)
    _patch_login(monkeypatch, insp)
    client = _client(api, {'company': 'acme', 'username': 'u', 'password': 'p'})
    with pytest.raises(LoginRequired):
        await client.ensure_logged_in()
    assert insp.submitted is False


async def test_ensure_logged_in_no_creds_raises(api):
    api.logged_out = True
    with pytest.raises(LoginRequired):
        await _client(api).ensure_logged_in()


async def test_ensure_logged_in_form_failure_names_what_was_missing(
    api, monkeypatch
):
    api.logged_out = True
    insp = _FakeInspector(api, form_result='NOFIELDS')
    _patch_login(monkeypatch, insp)
    client = _client(
        api,
        {
            'wenmai_company': 'acme',
            'wenmai_username': 'u',
            'wenmai_password': 'p',
        },
    )
    with pytest.raises(LoginRequired) as ei:
        await client.ensure_logged_in()
    assert 'NOFIELDS' in str(ei.value)  # pinpointed, not a generic raise
    assert insp.submitted is False  # never reached the submit


async def test_ensure_logged_in_submitted_but_stays_logged_out_raises(
    api, monkeypatch
):
    """A submitted form that never produces a token (wrong password)
    raises after the bounded poll — the poll watches the API, not the
    flaky window hash (a successful login reloads the window and tore
    the inspector's target down; seen live)."""
    api.logged_out = True
    insp = _FakeInspector(api, logs_in=False)
    _patch_login(monkeypatch, insp)
    client = _client(
        api,
        {
            'wenmai_company': 'acme',
            'wenmai_username': 'u',
            'wenmai_password': 'p',
        },
    )
    # The poll's 30 one-second intervals are real waits in life; what
    # this pins is the bounded poll giving up, so let the intervals
    # pass instantly instead of burning 30 s of CI.

    async def fake_sleep(_s):
        return None

    with monkeypatch.context() as patch:
        patch.setattr(mod.asyncio, 'sleep', fake_sleep)
        with pytest.raises(LoginRequired) as ei:
            await client.ensure_logged_in()
    assert 'stayed logged out' in str(ei.value)
    assert insp.submitted  # the form WAS driven; the login did not take


# ── serialization ────────────────────────────────────────────────────


async def test_calls_are_serialised_one_at_a_time(api):
    """Two concurrent calls never overlap: the per-loop gate holds one
    request at a time (the documented one-request-per-0.5s limit).
    Measured SERVER-side, inside the fake API's handlers — wrapping the
    client method would count queueing, not the gate."""
    client = _client(api)
    await asyncio.gather(client.is_logged_in(), client.list_stores())
    assert api.peak == 1
    assert len(api.call_log) >= 2  # both callers finished their calls


# ── env_was_open: the attach-ownership signal (W8, C4 #345) ──────────


async def test_env_was_open_true_for_a_running_env(api):
    """An env id in QueueRunningStoreList → True (the engine attached;
    never ours to close)."""
    api.running_stores = ['100000000001']
    assert await _client(api).env_was_open('100000000001') is True


async def test_env_was_open_false_when_not_running(api):
    """An id the running-store list does not carry → False (our open
    spawns it; it is ours)."""
    api.running_stores = []
    assert await _client(api).env_was_open('100000000001') is False
    api.running_stores = ['999999999999']  # another env runs
    assert await _client(api).env_was_open('100000000001') is False


async def test_env_was_open_raises_when_the_api_cannot_answer(api):
    """An error payload PROPAGATES (the engine bounds the call and
    treats a raise as NOT ours — losing a hand-opened window is worse
    than leaving an env open). Unlike _running_env_ids (the recovery
    loop's swallowing path), this hook must not mask the failure."""
    api.running_stores_error = True
    with pytest.raises(InjectError):
        await _client(api).env_was_open('100000000001')


async def test_env_was_open_raises_on_transport_failure(api, monkeypatch):
    """A dead client API → ClientNotRunning propagates (bounded by the
    engine, treated as NOT ours)."""
    client = _client(api)
    monkeypatch.setattr(client, 'connect_timeout_s', 0.2)
    client._port = 1  # nothing listens
    with pytest.raises(ClientNotRunning):
        await client.env_was_open('100000000001')
