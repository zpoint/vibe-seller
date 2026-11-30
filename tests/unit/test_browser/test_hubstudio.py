"""HubStudio adapter tests — the recorded live shapes, placeholdered.

Every response family the probe captured (client 3.61.2, 2026-11-30)
is served by a fake local API (aiohttp) with PLACEHOLDERS ONLY
(``demo-store-*``, ``100000000001``, ``203.0.113.10``). The
log-based port discovery tests write fake ``httpServer-child-*.log``
files and stub ``_api_answers`` / ``_resolve_reports_dir`` — the real
client on this dev machine listens on 6873, so the discovery paths are
never allowed to touch the network in here.
"""

import asyncio
import os

from aiohttp import web
import psutil
import pytest

import app.browser.adapters.hubstudio as hs
from app.browser.adapters.hubstudio import (
    HUBSTUDIO_VENDOR,
    HubStudioBackend,
    HubStudioClient,
)
from app.browser.inject.errors import (
    CdpUnreachable,
    ClientNotRunning,
    LoginRequired,
    PlanRequired,
    StoreNotFound,
    StoreUnavailable,
)

pytestmark = pytest.mark.unit

_ROWS = [
    {
        'containerCode': 100000000001,
        'serialNumber': 1,
        'containerName': 'demo-store-one',
        'proxyTypeName': '不使用代理',
        'coreVersion': 154,
        'accounts': [
            {
                'platformName': 'Facebook',
                'name': 'demo-account',
                'accountName': 'demo-account',
            }
        ],
    },
    {
        'containerCode': 100000000002,
        'serialNumber': 2,
        'containerName': 'demo-store-two',
        'proxyTypeName': 'Socks5',
        'coreVersion': 154,
        'accounts': None,
    },
]


class FakeHubStudioAPI:
    """Serves HubStudio's recorded response shapes."""

    def __init__(self, routes: dict | None = None):
        self.routes = routes or {}
        self.runner = None
        self.port = 0
        self.requests: list[dict] = []

    async def start(self) -> int:
        routes = self.routes
        seen = self.requests

        async def serve(request):
            body = None
            if request.can_read_body:
                try:
                    body = await request.json()
                except ValueError:
                    body = await request.text()
            seen.append({
                'method': request.method,
                'path': request.path,
                'json': body,
            })
            hit = routes.get((request.method, request.path))
            if hit is None:
                return _json(
                    200, {'code': 'E010006', 'msg': '请检查请求路径是否正确'}
                )
            if callable(hit):
                status, payload = await hit(request)
            else:
                status, payload = hit
            return _json(status, payload)

        app = web.Application()
        app.router.add_route('*', '/{tail:.*}', serve)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, '127.0.0.1', 0)
        await site.start()
        self.port = self.runner.addresses[0][1]
        return self.port

    async def stop(self) -> None:
        if self.runner is not None:
            await self.runner.cleanup()


def _json(status: int, payload) -> object:
    if isinstance(payload, dict | list):
        return web.json_response(payload, status=status)
    return web.Response(status=status, text=str(payload))


_servers: list[FakeHubStudioAPI] = []
_clients: list[HubStudioClient] = []


async def _serve(routes: dict | None = None) -> FakeHubStudioAPI:
    server = FakeHubStudioAPI(routes)
    await server.start()
    _servers.append(server)
    return server


def _client(port: int | None = None, **cfg) -> HubStudioClient:
    if port is not None:
        cfg['api_port'] = port
    client = HubStudioClient(cfg)
    _clients.append(client)
    return client


@pytest.fixture(autouse=True)
async def _teardown():
    yield
    for client in _clients:
        await client.aclose()
    _clients.clear()
    for server in _servers:
        await server.stop()
    _servers.clear()


def _list_routes(rows=None, total=None):
    rows = _ROWS if rows is None else rows

    async def _list(request):
        body = await request.json()
        current = int(body['current'])
        size = int(body['size'])
        page = rows[(current - 1) * size : current * size]
        return 200, {
            'code': 0,
            'msg': 'Success',
            'data': {'list': page, 'total': total or len(rows)},
        }

    return {('POST', '/api/v1/env/list'): _list}


def _start_payload(port: str = '54399') -> dict:
    return {
        'code': 0,
        'msg': 'Success',
        'data': {
            'action': 'startBrowserByCode',
            'debuggingPort': port,
            'launcherPage': 'about:blank',
            'statusCode': '0',
            'err': '成功(Success)',
        },
    }


# ── list / pagination / request shapes ───────────────────────────────


async def test_list_parses_rows_into_bare_store_refs():
    server = await _serve(_list_routes())
    client = _client(server.port)
    refs = await client.list_stores()
    assert [r.ref for r in refs] == ['100000000001', '100000000002']
    assert [r.name for r in refs] == ['demo-store-one', 'demo-store-two']
    assert [r.remote_env for r in refs] == [
        '#1 demo-store-one',
        '#2 demo-store-two',
    ]
    assert [r.platform for r in refs] == ['Facebook', '']
    assert all(r.available for r in refs)


async def test_list_follows_the_documented_pagination():
    rows = [
        {
            'containerCode': 100000000000 + i,
            'serialNumber': i,
            'containerName': f'demo-store-{i:03d}',
            'accounts': None,
        }
        for i in range(1, 6)
    ]
    pages = []

    async def _list(request):
        body = await request.json()
        current = int(body['current'])
        pages.append(current)
        page = rows[(current - 1) * 2 : current * 2]
        return 200, {
            'code': 0,
            'msg': 'Success',
            'data': {'list': page, 'total': len(rows)},
        }

    server = await _serve({('POST', '/api/v1/env/list'): _list})
    client = _client(server.port)
    client.LIST_PAGE_SIZE = 2
    refs = await client.list_stores()
    assert len(refs) == 5
    assert pages == [1, 2, 3]


async def test_open_sends_the_string_container_code():
    async def _start(request):
        body = await request.json()
        assert body == {'containerCode': '100000000001'}
        return 200, _start_payload()

    server = await _serve({('POST', '/api/v1/browser/start'): _start})
    client = _client(server.port)
    opened = await client.open_store('100000000001')
    assert (opened.cdp_host, opened.cdp_port) == ('127.0.0.1', 54399)


async def test_open_without_a_debug_port_is_store_unavailable():
    server = await _serve({
        ('POST', '/api/v1/browser/start'): (
            200,
            {'code': 0, 'msg': 'Success', 'data': {'err': 'opened'}},
        )
    })
    client = _client(server.port)
    with pytest.raises(StoreUnavailable, match='调试端口'):
        await client.open_store('100000000001')


# ── error mapping (recorded shapes) ──────────────────────────────────


async def test_free_plan_maps_to_plan_required():
    server = await _serve({
        ('POST', '/api/v1/env/list'): (
            200,
            {
                'code': 26,
                'msg': '团队当前套餐为免费版，无法使用API，请前往客户端升级套餐',
            },
        )
    })
    client = _client(server.port)
    with pytest.raises(PlanRequired, match='付费套餐'):
        await client.list_stores()


async def test_unknown_env_maps_to_store_not_found():
    server = await _serve({
        ('POST', '/api/v1/browser/start'): (
            200,
            {'code': -1, 'msg': '未找到环境信息，请检查环境ID是否正确'},
        )
    })
    client = _client(server.port)
    with pytest.raises(StoreNotFound):
        await client.open_store('100000000001')


async def test_other_vendor_errors_carry_the_message():
    server = await _serve({
        ('POST', '/api/v1/browser/start'): (
            200,
            {'code': -2, 'msg': '环境正在打开中'},
        )
    })
    client = _client(server.port)
    with pytest.raises(StoreUnavailable, match='环境正在打开中'):
        await client.open_store('100000000001')


def test_map_error_ignores_success_and_non_dicts():
    client = _client()
    assert client.map_error(200, {'code': 0, 'msg': 'Success'}) is None
    assert client.map_error(200, 'not json') is None


# ── logged out → auto-login through the client's own API ────────────

_LOGGED_OUT = (200, {'code': 'E010009', 'msg': '登录已过期，请重新登录'})


def _creds(**over):
    cfg = {
        'hubstudio_app_key': '202611300000000000000000000',
        'hubstudio_app_secret': 'demo-secret',
        'hubstudio_group_code': '10000001',
    }
    cfg.update(over)
    return cfg


async def test_logged_out_without_credentials_is_actionable():
    server = await _serve({('POST', '/api/v1/env/list'): _LOGGED_OUT})
    client = _client(server.port)
    with pytest.raises(LoginRequired, match='开发者中心'):
        await client.ensure_logged_in()


async def test_logged_out_with_a_non_numeric_team_code_is_actionable():
    server = await _serve({('POST', '/api/v1/env/list'): _LOGGED_OUT})
    client = _client(server.port, **_creds(hubstudio_group_code='demo-team'))
    with pytest.raises(LoginRequired, match='团队ID'):
        await client.ensure_logged_in()


async def test_logged_out_auto_logins_then_recovers():
    calls = {'list': 0}

    async def _list(request):
        calls['list'] += 1
        if calls['list'] == 1:
            return _LOGGED_OUT
        return 200, {
            'code': 0,
            'msg': 'Success',
            'data': {'list': _ROWS, 'total': 2},
        }

    async def _login(request):
        body = await request.json()
        # The documented appKey triple, loginGroupCode an INT.
        assert body == {
            'appKey': '202611300000000000000000000',
            'appSecret': 'demo-secret',
            'loginGroupCode': 10000001,
        }
        return 200, {
            'code': 0,
            'msg': 'Success',
            'data': {'statusCode': '0', 'action': 'LoginAccount'},
        }

    server = await _serve({
        ('POST', '/api/v1/env/list'): _list,
        ('POST', '/api/v1/user/login'): _login,
    })
    client = _client(server.port, **_creds())
    await client.ensure_logged_in()
    assert calls['list'] == 2


async def test_a_failed_auto_login_names_the_vendor_message():
    server = await _serve({
        ('POST', '/api/v1/env/list'): _LOGGED_OUT,
        ('POST', '/api/v1/user/login'): (
            200,
            {'code': 'E110215', 'msg': '非法的APP ID'},
        ),
    })
    client = _client(server.port, **_creds())
    with pytest.raises(LoginRequired, match='非法的APP ID'):
        await client.ensure_logged_in()


# ── env_was_open (the C4 attach signal) ──────────────────────────────


def _status_routes(state: int, code: str = '100000000001', row=None):
    row_code = code if row is None else row

    async def _status(request):
        body = await request.json()
        assert body == {'containerCodes': [code]}
        return 200, {
            'code': 0,
            'msg': 'Success',
            'data': {
                'statusCode': '0',
                'containers': [
                    {'containerCode': row_code, 'status': state, 'pid': 4242}
                ],
                'action': 'GetAllBrowserStatus',
            },
        }

    return {('POST', '/api/v1/browser/all-browser-status'): _status}


async def test_env_was_open_states():
    for state, expected in ((0, True), (1, True), (2, False), (3, False)):
        server = await _serve(_status_routes(state))
        client = _client(server.port)
        assert await client.env_was_open('100000000001') is expected


async def test_env_was_open_raises_when_the_row_is_missing():
    server = await _serve(_status_routes(0, row='100000000009'))
    client = _client(server.port)
    with pytest.raises(CdpUnreachable):
        await client.env_was_open('100000000001')


async def test_env_was_open_raises_on_a_vendor_error():
    server = await _serve({
        ('POST', '/api/v1/browser/all-browser-status'): (
            200,
            {'code': -1, 'msg': '未找到环境信息，请检查环境ID是否正确'},
        )
    })
    client = _client(server.port)
    with pytest.raises(StoreNotFound):
        await client.env_was_open('100000000001')


# ── port discovery: 6873, else the client's own server logs ─────────


def _write_text_sync(path: str, text: str) -> None:
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(text)


def _write_child_log(dirpath: str, name: str, port: int) -> None:
    os.makedirs(dirpath, exist_ok=True)
    with open(os.path.join(dirpath, name), 'w', encoding='utf-8') as fh:
        fh.write('[INFO] starting\n')
        fh.write(
            f'[INFO] [API LOG] Server running at http://127.0.0.1:{port}/\n'
        )


async def test_discovery_follows_the_newest_child_log(monkeypatch, tmp_path):
    # Older launch wrote 6873-era port 58000; newest wrote 60930.
    _write_child_log(str(tmp_path), 'httpServer-child-111.log', 58000)
    _write_child_log(str(tmp_path), 'httpServer-child-222.log', 60930)
    answered = {60930}

    async def fake_answers(base, port):
        return port in answered

    monkeypatch.setattr(hs, '_api_answers', fake_answers)

    async def fake_dir():
        return str(tmp_path)

    client = _client()
    monkeypatch.setattr(client, '_resolve_reports_dir', fake_dir)
    assert await client.discover_port() == 60930


async def test_discovery_skips_ports_that_do_not_answer(monkeypatch, tmp_path):
    _write_child_log(str(tmp_path), 'httpServer-child-111.log', 58000)

    async def fake_answers(base, port):
        return False

    monkeypatch.setattr(hs, '_api_answers', fake_answers)

    async def fake_dir():
        return str(tmp_path)

    client = _client()
    monkeypatch.setattr(client, '_resolve_reports_dir', fake_dir)
    # A foreign holder of 6873 and a stale log port: nothing answers.
    assert await client.discover_port() is None


async def test_discovery_reads_each_logs_last_line(monkeypatch, tmp_path):
    # A relaunch inside one child writes the final port last.
    dirpath = str(tmp_path)
    log_path = os.path.join(dirpath, 'httpServer-child-333.log')
    await asyncio.to_thread(
        _write_text_sync,
        log_path,
        'Server running at http://127.0.0.1:58000/\n'
        'Server running at http://127.0.0.1:60931/\n',
    )
    answered = {60931}

    async def fake_answers(base, port):
        return port in answered

    monkeypatch.setattr(hs, '_api_answers', fake_answers)

    async def fake_dir():
        return dirpath

    client = _client()
    monkeypatch.setattr(client, '_resolve_reports_dir', fake_dir)
    assert await client.discover_port() == 60931


async def test_api_answers_requires_the_json_envelope():
    """``GET /`` must answer HubStudio's envelope — a foreign HTTP
    server on the port does not count (the live probe: a foreign
    holder of 6873 must be skipped, never dialed as the API)."""

    async def envelope(request):
        return web.json_response({'code': 'E010006', 'msg': 'wrong path'})

    async def plain(request):
        return web.Response(text='<html>not hubstudio</html>')

    for handler, expected in ((envelope, True), (plain, False)):
        app = web.Application()
        app.router.add_get('/', handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        port = runner.addresses[0][1]
        try:
            assert await hs._api_answers('http://127.0.0.1', port) is expected
        finally:
            await runner.cleanup()


# ── ensure_running: pinned ports never launch, else discover+launch ──


async def test_a_pinned_port_probes_and_never_launches():
    server = await _serve(_list_routes())
    client = _client(server.port)

    async def _no_launch():
        raise AssertionError('a pinned port must never launch the client')

    client.launch_client = _no_launch
    await client.ensure_running()
    assert client._port == server.port


async def test_a_dead_pinned_port_fails_without_launching(monkeypatch):
    client = _client(1)  # nothing listens on port 1

    async def fake_call(method, path, json_body=None):
        raise ClientNotRunning('dead port')

    monkeypatch.setattr(client, 'api_call', fake_call)

    async def _no_launch():
        raise AssertionError('a pinned port must never launch the client')

    client.launch_client = _no_launch
    with pytest.raises(ClientNotRunning, match='not answering'):
        await client.ensure_running()


async def test_ensure_running_launches_then_discovers(monkeypatch):
    launched = []

    async def fake_launch():
        launched.append(True)

    async def fake_dir():
        return None

    monkeypatch.setattr(hs, '_LAUNCH_POLL_DELAY_S', 0.01)
    ports = iter([None, None, 60930])
    answered = {60930}

    async def fake_answers(base, port):
        return port in answered

    monkeypatch.setattr(hs, '_api_answers', fake_answers)
    client = _client()
    monkeypatch.setattr(client, '_resolve_reports_dir', fake_dir)
    monkeypatch.setattr(client, 'launch_client', fake_launch)

    async def fake_discover():
        return next(ports)

    monkeypatch.setattr(client, 'discover_port', fake_discover)
    await client.ensure_running()
    assert launched == [True]
    assert client._port == 60930


async def fake_answers(base, port):
    return False


async def test_ensure_running_recovers_through_the_bounded_round(
    monkeypatch,
):
    """A half-dead client (main alive, API child gone — a plain
    relaunch is a single-instance no-op) is stopped and relaunched
    ONCE; the second poll finds the port."""
    launches = []

    async def fake_launch():
        launches.append(True)

    async def fake_dir():
        return None

    async def fake_stop():
        return True  # the recovery round stopped the install's procs

    monkeypatch.setattr(hs, '_LAUNCH_POLL_DELAY_S', 0.01)
    monkeypatch.setattr(hs, '_api_answers', fake_answers)
    client = _client()
    monkeypatch.setattr(client, '_resolve_reports_dir', fake_dir)
    monkeypatch.setattr(client, 'launch_client', fake_launch)
    monkeypatch.setattr(client, '_stop_client_processes', fake_stop)
    # initial discover + the whole first poll round say nothing; the
    # second round (after the recovery relaunch) finds the port.
    ports = iter([None] * 16 + [60930])

    async def fake_discover():
        return next(ports)

    monkeypatch.setattr(client, 'discover_port', fake_discover)
    await client.ensure_running()
    assert len(launches) == 2  # the launch + exactly one recovery round
    assert client._port == 60930


async def test_ensure_running_gives_up_after_one_recovery_round(
    monkeypatch,
):
    """A recovery round that stops nothing (no located install — the
    real method's False) means ONE launch round only, then
    CLIENT_NOT_RUNNING; the kill-identity rule itself is pinned by
    test_stop_client_processes_needs_a_located_install."""

    launches = []

    async def fake_launch():
        launches.append(True)

    async def fake_dir():
        return None

    async def fake_stop():
        return False

    monkeypatch.setattr(hs, '_LAUNCH_POLL_DELAY_S', 0.01)
    monkeypatch.setattr(hs, '_api_answers', fake_answers)
    client = _client()
    monkeypatch.setattr(client, '_resolve_reports_dir', fake_dir)
    monkeypatch.setattr(client, 'launch_client', fake_launch)
    monkeypatch.setattr(client, '_stop_client_processes', fake_stop)
    with pytest.raises(ClientNotRunning, match='did not come up'):
        await client.ensure_running()
    assert len(launches) == 1


async def test_stop_client_processes_needs_a_located_install():
    client = _client()
    assert client._located_install == ''
    assert await client._stop_client_processes() is False


# ── _stop_processes_mac: identity by executable, never by name ──────


class _FakeProc:
    """A psutil-shaped process for the stop-helper identity tests."""

    def __init__(self, pid: int, exe: str):
        self.info = {'pid': pid, 'exe': exe}
        self.terminated = False
        self.killed = False

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.killed = True


_BUNDLE = '/Applications/Hubstudio.app'


def _mac_layout() -> list[_FakeProc]:
    """The live macOS process layout (recorded on the mac pass).

    The bundle's own Electron tree (main, Frameworks helpers, the
    httpServer child that runs the main exe with arguments) sits under
    Contents/MacOS and Contents/Frameworks; the env-kit SERVICE lives
    inside the bundle under Contents/Resources/assets/sdk and parents
    every open store kernel; the kernels themselves run from
    ~/Library/Caches/env-kit, outside the install.
    """
    return [
        _FakeProc(1, f'{_BUNDLE}/Contents/MacOS/Hubstudio'),
        _FakeProc(
            2,
            f'{_BUNDLE}/Contents/Frameworks/Hubstudio Helper.app/'
            'Contents/MacOS/Hubstudio Helper',
        ),
        _FakeProc(
            3,
            f'{_BUNDLE}/Contents/Frameworks/Electron Framework.framework/'
            'Helpers/chrome_crashpad_handler',
        ),
        _FakeProc(4, f'{_BUNDLE}/Contents/Resources/assets/sdk/env-kit'),
        _FakeProc(
            5,
            '/Users/demo/Library/Caches/env-kit/Core/chrome_64_154/'
            'hubstudio.app/Contents/MacOS/hubstudio',
        ),
        _FakeProc(6, '/Applications/Other.app/Contents/MacOS/Other'),
    ]


def _patch_procs(monkeypatch, procs, wait_returns=([], [])):
    """Patch psutil; ``wait_returns`` is ``(gone, alive)`` — the order
    :func:`psutil.wait_procs` really returns (an (alive, gone) swap
    once made the SIGKILL fallback target dead processes and left a
    slow-quitting main alive through the recovery round)."""
    monkeypatch.setattr(psutil, 'process_iter', lambda attrs=None: list(procs))
    monkeypatch.setattr(psutil, 'wait_procs', lambda *a, **k: wait_returns)


def test_stop_processes_mac_spares_the_env_kit_tree(monkeypatch):
    """Only the bundle's own ELECTRON executables are signalled: the
    in-bundle env-kit service (the parent of every open store kernel)
    and the Caches/env-kit kernels are never matched — a command-line
    substring pkill would hit both (the mac layout, recorded live)."""
    procs = _mac_layout()
    _patch_procs(monkeypatch, procs)
    assert hs._stop_processes_mac(_BUNDLE) is True
    assert [p.terminated for p in procs] == [
        True,
        True,
        True,
        False,
        False,
        False,
    ]


def test_stop_processes_mac_nothing_ours_means_false(monkeypatch):
    procs = [_FakeProc(6, '/Applications/Other.app/Contents/MacOS/Other')]
    _patch_procs(monkeypatch, procs)
    assert hs._stop_processes_mac(_BUNDLE) is False
    assert procs[0].terminated is False


def test_stop_processes_mac_force_kills_sigterm_survivors(monkeypatch):
    """Whatever is still alive after the 5 s grace gets SIGKILL —
    wait_procs returns (gone, alive), and the survivor sits in the
    SECOND slot (a slow-quitting main; recorded live twice on the
    mac)."""
    procs = _mac_layout()[:1]
    _patch_procs(monkeypatch, procs, wait_returns=([], [procs[0]]))
    assert hs._stop_processes_mac(_BUNDLE) is True
    assert procs[0].terminated is True
    assert procs[0].killed is True


# ── the spec ─────────────────────────────────────────────────────────


def test_spec_declares_the_single_account_shape():
    assert HUBSTUDIO_VENDOR.key == 'hubstudio'
    assert HUBSTUDIO_VENDOR.account_cardinality == 'single'
    assert HUBSTUDIO_VENDOR.lists_profiles is True
    assert HUBSTUDIO_VENDOR.picker_kind == 'generic'
    assert [f.key for f in HUBSTUDIO_VENDOR.credential_fields] == [
        'app_key',
        'app_secret',
        'group_code',
    ]
    assert [f.secret for f in HUBSTUDIO_VENDOR.credential_fields] == [
        False,
        True,
        False,
    ]
    # The task-agent guard: the client's data dirs and its API port.
    assert HUBSTUDIO_VENDOR.private_paths == (
        'hubstudio-client',
        'hubstudio-client-updater',
        'env-kit',
    )
    assert HUBSTUDIO_VENDOR.local_ports == (6873,)


async def test_backend_refuses_unsupported_platforms(monkeypatch):
    backend = HubStudioBackend()
    monkeypatch.setattr(hs, 'get_platform', lambda: 'linux')
    with pytest.raises(Exception, match='supports'):
        await backend.start({'store_id': 'demo'})
