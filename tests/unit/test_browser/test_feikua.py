"""飞跨 adapter tests: recorded live shapes, placeholders only.

The shared contract (list / open / close / logged-out / unknown store)
runs from ``local_api_vendors/feikua.py``; here are the parts only
飞跨 has: the Mac's signed-out state, an open store that must be closed
first, the store-check page, and the Windows sign-in.
"""

import asyncio
import json
from types import SimpleNamespace

from aiohttp import web
import pytest

from app.browser.adapters import (
    feikua as fk,
    feikua_cdp as cdp,
    feikua_login as login,
    feikua_process as process,
)
from app.browser.inject.client import OpenedStore
from app.browser.inject.errors import (
    ClientNotRunning,
    LoginRequired,
    StoreNotFound,
    StoreUnavailable,
    is_terminal,
)

pytestmark = pytest.mark.unit

_REF = 'f0000000001'
_CREDS = login.Credentials('demo-team', 'demo-user', 'demo-pass')


class FakeApi:
    """A stateful 飞跨: one store, its status, and an account."""

    def __init__(self, *, mac=False, status='idle', signed_in=True):
        self.mac = mac
        self.status = status
        self.signed_in = signed_in
        self.stop_works = True
        self.signs_in_at = 0  # the /accounts call that first sees it
        self.calls: list[str] = []
        self.port = 0

    async def handle(self, request):
        path = request.path.removeprefix(process.API_PREFIX)
        self.calls.append(path)
        if path == '/stores':
            row = {'shop_id': _REF, 'shop_name': 's', 'status': self.status}
            return self._ok({'stores': [row] if self.signed_in else []})
        if path == '/accounts' and not self.mac:
            if self.calls.count(path) == self.signs_in_at:
                self.signed_in = True
            accounts = [{'account_id': 'a'}] if self.signed_in else []
            return self._ok({'accounts': accounts})
        if path == '/stores/start' and self.status == 'idle':
            self.status = 'running'
            return self._ok({'shop_id': _REF, 'debugger_port': 54400})
        if path == '/stores/start':
            return web.json_response(
                {'code': 1, 'msg': '店铺已启动'}, status=409
            )
        if path == '/stores/stop' and self.stop_works:
            self.status = 'idle'
            return self._ok({'shop_id': _REF})
        return web.json_response({'code': 1, 'msg': '接口不存在'}, status=404)

    @staticmethod
    def _ok(data):
        return web.json_response({'code': 0, 'data': data, 'msg': 'success'})


@pytest.fixture
async def serve():
    runners = []

    async def _serve(handler) -> int:
        app = web.Application()
        app.router.add_route('*', '/{tail:.*}', handler)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, '127.0.0.1', 0).start()
        runners.append(runner)
        return runner.addresses[0][1]

    yield _serve
    for runner in runners:
        await runner.cleanup()


@pytest.fixture(autouse=True)
def _fast(monkeypatch, tmp_path):
    for module, name in (
        (fk, '_SESSION_POLL_DELAY_S'),
        (fk, '_LAUNCH_POLL_DELAY_S'),
        (fk, '_STOP_POLL_DELAY_S'),
        (cdp, 'AUTO_OPEN_GRACE_S'),
        (login, '_RESTORE_GRACE_S'),
    ):
        monkeypatch.setattr(module, name, 0.0)
    for module in (cdp, login):
        monkeypatch.setattr(module, '_POLL_S', 0.01)
    monkeypatch.setattr(fk, 'VIBE_SELLER_DIR', tmp_path)


# ── opening a store ──────────────────────────────────────────────────


@pytest.mark.parametrize('mac', [False, True])
async def test_an_open_store_is_closed_then_started(serve, mac):
    api = FakeApi(mac=mac, status='running')
    client = fk.FeikuaClient({'api_port': await serve(api.handle)})
    opened = await client.open_store(_REF)
    assert opened.cdp_port == 54400
    assert api.calls.index('/stores/stop') < api.calls.index('/stores/start')


async def test_a_store_that_will_not_close_asks_the_user(serve):
    """A Mac refuses to close a store the user opened by hand."""
    api = FakeApi(mac=True, status='running')
    api.stop_works = False
    client = fk.FeikuaClient({'api_port': await serve(api.handle)})
    with pytest.raises(StoreUnavailable, match='关闭这个店铺的窗口'):
        await client.open_store(_REF)


@pytest.mark.parametrize('mac', [False, True])
async def test_an_unlisted_store_is_not_found_in_either_language(serve, mac):
    """Decided by the store list, never by the wording: the Windows
    client answers in English and the Mac one in Chinese."""
    api = FakeApi(mac=mac)
    client = fk.FeikuaClient({'api_port': await serve(api.handle)})
    with pytest.raises(StoreNotFound):
        await client.open_store('f0000000009')
    assert '/stores/start' not in api.calls


# ── running, and signed out on a Mac ─────────────────────────────────


@pytest.fixture
def mac(monkeypatch):
    """A Mac with 飞跨 installed; ``state.running`` is the main app."""
    state = SimpleNamespace(running=True, launched=0, port=None)

    async def find(base):
        return state.port

    def launch(located):
        state.launched += 1
        state.running = True

    monkeypatch.setattr(fk, 'get_platform', lambda: 'mac')
    monkeypatch.setattr(process, 'find_api_port', find)
    monkeypatch.setattr(
        fk._mac_locator,
        'locate',
        lambda spec, saved: SimpleNamespace(app_path='/Applications/x.app'),
    )
    monkeypatch.setattr(fk._mac_locator, 'launch', launch)
    monkeypatch.setattr(
        process, 'mac_client_running', lambda located: state.running
    )
    return state


async def test_mac_running_without_an_api_means_signed_out(mac):
    """飞跨 on a Mac serves its API only after the sign-in; "the client
    did not start" would send the user to a window already open."""
    with pytest.raises(LoginRequired, match='还没有登录') as e:
        await fk.FeikuaClient({}).ensure_running()
    # Nothing stored can sign a Mac in: the task ends and shows it.
    assert is_terminal(e.value)
    assert mac.launched == 0


async def test_mac_first_start_ends_at_the_sign_in_advice(mac):
    mac.running = False
    with pytest.raises(LoginRequired):
        await fk.FeikuaClient({}).ensure_running()
    assert mac.launched == 1


async def test_mac_client_that_never_comes_up_is_not_running(mac, monkeypatch):
    mac.running = False
    monkeypatch.setattr(fk._mac_locator, 'launch', lambda located: None)
    with pytest.raises(ClientNotRunning):
        await fk.FeikuaClient({}).ensure_running()


def test_mac_store_windows_are_not_the_client(monkeypatch):
    """Stores and helpers run the same program as the main app."""

    def proc(*args, exe='/A/FeikuaBrowser'):
        return process._mac_locator.MacAppProcess(1, exe, args)

    procs = [
        proc('--store-unique=1', '--remote-debugging-port=1'),
        proc('--type=renderer'),
        proc('--monitor-self', exe='/A/chrome_crashpad_handler'),
    ]
    monkeypatch.setattr(
        process._mac_locator, 'app_processes', lambda located: procs
    )
    assert process.mac_client_running(None) is False
    procs.append(proc())
    assert process.mac_client_running(None) is True


async def test_the_api_is_found_on_a_fallback_port_past_a_stranger(
    serve, monkeypatch
):
    async def stranger(request):
        return web.json_response({'hello': 1})

    taken, moved = await serve(stranger), await serve(FakeApi().handle)
    monkeypatch.setattr(process, 'DEFAULT_PORT', taken)
    monkeypatch.setattr(process, 'API_PORTS', (taken, moved))
    assert await process.find_api_port('http://127.0.0.1') == moved


def test_the_documented_port_range():
    assert process.API_PORTS[:3] == (10039, 10052, 10065)
    assert process.API_PORTS[-2:] == (10988, 11001)


# ── the store-check page ─────────────────────────────────────────────


class FakeKernel:
    """Just enough CDP: the check page, then the store page."""

    def __init__(self, *states):
        self.states = list(states)
        self.opened: list[str] = []
        self.activated: list[str] = []
        self.rechecks = 0
        self.has_recheck_button = True
        self.port = 0

    async def handle(self, request):
        ws_url = f'ws://127.0.0.1:{self.port}'
        if request.path == '/json/version':
            return web.json_response({'webSocketDebuggerUrl': f'{ws_url}/b'})
        if request.path == '/json/list':
            pages = [
                {
                    'id': 'check',
                    'type': 'page',
                    'url': 'chrome-extension://x/index.html',
                    'webSocketDebuggerUrl': f'{ws_url}/p',
                }
            ]
            pages += [
                {'id': 'store', 'type': 'page', 'url': u} for u in self.opened
            ]
            return web.json_response(pages)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            body = json.loads(msg.data)
            params = body['params']
            result = {}
            if '.click()' in params.get('expression', ''):
                clicked = 'clicked' if self.has_recheck_button else ''
                self.rechecks += bool(clicked)
                result = {'result': {'value': clicked}}
            elif body['method'] == 'Runtime.evaluate':
                state = (
                    self.states.pop(0)
                    if len(self.states) > 1
                    else self.states[0]
                )
                result = {'result': {'value': json.dumps(state)}}
            elif body['method'] == 'Target.createTarget':
                self.opened.append(params['url'])
            elif body['method'] == 'Target.activateTarget':
                self.activated.append(params['targetId'])
            await ws.send_json({'id': body['id'], 'result': result})
        return ws


def _state(level, *, disabled=True, href='JavaScript:;', text=''):
    return {'level': level, 'text': text, 'disabled': disabled, 'href': href}


_URL = 'https://seller.example.com/'
_WAIT = _state('loading', text='环境检测中...请耐心等待')
_FAIL = _state('fail', text='当前环境检测失败')
_PASS = _state('success', disabled=False, href=_URL)


async def _enter(serve, kernel):
    kernel.port = await serve(kernel.handle)
    await cdp.enter_store(OpenedStore('127.0.0.1', kernel.port))


async def test_the_store_opens_once_after_the_check_passed(serve):
    # A first failure can be a slow line: checked again, once.
    kernel = FakeKernel(_WAIT, _FAIL, _WAIT, _PASS)
    await _enter(serve, kernel)
    assert kernel.opened == ['https://seller.example.com/']
    assert kernel.activated == ['store']
    assert kernel.rechecks == 1


@pytest.mark.parametrize(
    'state,reason',
    [
        (_FAIL, '当前环境检测失败'),
        (_WAIT, cdp.CHECK_TIMEOUT_REASON),
        # Each sign alone is not a pass.
        (
            _state('loading', disabled=False, href=_URL),
            cdp.CHECK_TIMEOUT_REASON,
        ),
        (_state('success', href=_URL), cdp.CHECK_TIMEOUT_REASON),
        (_state('success', disabled=False), cdp.CHECK_TIMEOUT_REASON),
    ],
)
async def test_a_failed_check_never_opens_the_store(
    serve, monkeypatch, state, reason
):
    monkeypatch.setattr(cdp, 'CHECK_DEADLINE_S', 0.3)
    monkeypatch.setattr(cdp, 'RECHECK_DEADLINE_S', 0.3)
    kernel = FakeKernel(state)
    with pytest.raises(StoreUnavailable, match=reason):
        await _enter(serve, kernel)
    assert kernel.opened == []
    assert kernel.rechecks == (1 if state is _FAIL else 0)


async def test_a_page_without_the_check_again_button_still_ends(
    serve, monkeypatch
):
    monkeypatch.setattr(cdp, 'CHECK_DEADLINE_S', 0.3)
    monkeypatch.setattr(cdp, 'RECHECK_DEADLINE_S', 0.6)
    kernel = FakeKernel(_FAIL)
    kernel.has_recheck_button = False
    with pytest.raises(StoreUnavailable):
        async with asyncio.timeout(5):
            await _enter(serve, kernel)


# ── the Windows sign-in ──────────────────────────────────────────────


@pytest.fixture
def window(monkeypatch):
    """The sign-in window: what it shows and what was done to it."""
    w = SimpleNamespace(alert='', signed_in=False, submits=0, reloads=0)
    w.ended, w.on_submit, w.on_reload = 0, None, None

    class Page:
        def __init__(self, ws):
            pass

        async def call(self, method, **params):
            assert method == 'Page.reload'
            w.reloads += 1
            if w.on_reload:
                w.on_reload()

    class Ws:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    async def pages(session, host, port):
        return [{'url': cdp.SIGN_IN_URL, 'webSocketDebuggerUrl': 'ws://x'}]

    async def ready(page):
        return True

    async def submit(page, team, user, password):
        assert (team, user, password) == ('demo-team', 'demo-user', 'demo-pass')
        w.submits += 1
        if w.on_submit:
            w.on_submit()
        return True

    async def alert(page):
        return w.alert

    async def browser_call(*args, **kwargs):
        return {}

    def end(profile):
        w.ended += 1

    monkeypatch.setattr(cdp, 'CdpSession', Page)
    monkeypatch.setattr(cdp, 'pages', pages)
    monkeypatch.setattr(cdp, 'member_form_ready', ready)
    monkeypatch.setattr(cdp, 'submit_member_form', submit)
    monkeypatch.setattr(cdp, 'sign_in_alert', alert)
    monkeypatch.setattr(cdp, 'browser_call', browser_call)
    monkeypatch.setattr(login.aiohttp.ClientSession, 'ws_connect', _ws(Ws))
    monkeypatch.setattr(process, 'open_sign_in_window', lambda p, u: '/x')
    monkeypatch.setattr(process, 'debugging_port', lambda folder: 1)
    monkeypatch.setattr(process, 'end_sign_in_window', end)
    return w


def _ws(cls):
    return lambda self, url: cls()


def _run(w, tmp_path, creds=_CREDS):
    async def signed_in():
        return w.signed_in

    return login.auto_login(
        creds, login.load_login_state(tmp_path), 'profile', signed_in
    )


async def test_sign_in_submits_once_and_closes_its_window(window, tmp_path):
    window.on_submit = lambda: setattr(window, 'signed_in', True)
    await _run(window, tmp_path)
    assert (window.submits, window.ended) == (1, 1)


async def test_a_kept_session_types_no_password(window, tmp_path):
    window.signed_in = True
    await _run(window, tmp_path)
    assert (window.submits, window.ended) == (0, 1)


async def test_signed_in_page_that_did_not_tell_the_client_is_reloaded(
    window, tmp_path, monkeypatch
):
    monkeypatch.setattr(login, '_RELOAD_AFTER_S', 0.05)
    window.on_reload = lambda: setattr(window, 'signed_in', True)
    await _run(window, tmp_path)
    assert (window.submits, window.reloads) == (1, 1)


async def test_a_refused_account_is_not_tried_again_until_resaved(
    window, tmp_path
):
    window.alert = '密码错误'
    for _ in range(2):
        with pytest.raises(LoginRequired, match='密码错误') as e:
            await _run(window, tmp_path)
        # The task ends with the card and its docs link.
        assert is_terminal(e.value)
    assert window.submits == 1
    saved = (tmp_path / login._STATE_FILE).read_text(encoding='utf-8')
    assert 'demo-pass' not in saved and 'demo-user' not in saved

    state = login.load_login_state(tmp_path)
    resaved = login.Credentials('demo-team', 'demo-user', 'fixed')
    assert state.refusal(resaved) is None
    state.record_signed_in_by_user()
    assert login.load_login_state(tmp_path).refusal(_CREDS) is None


async def test_an_unexplained_failure_pauses_instead_of_looping(
    window, tmp_path, monkeypatch
):
    monkeypatch.setattr(login, '_SUBMIT_DEADLINE_S', 0.05)
    with pytest.raises(LoginRequired, match='手动登录'):
        await _run(window, tmp_path)
    with pytest.raises(LoginRequired, match='已暂停'):
        await _run(window, tmp_path)
    assert (window.submits, window.ended) == (1, 2)


async def test_no_saved_account_opens_no_window(window, tmp_path):
    with pytest.raises(LoginRequired) as e:
        await _run(window, tmp_path, login.Credentials())
    assert is_terminal(e.value)
    assert window.ended == 0


async def test_a_session_still_restoring_is_waited_for(serve, monkeypatch):
    """Right after a start the client looks signed out for seconds."""
    api = FakeApi(signed_in=False)
    api.signs_in_at = 3
    client = fk.FeikuaClient({'api_port': await serve(api.handle)})

    async def never(*args):
        raise AssertionError('auto-login ran on a restoring session')

    monkeypatch.setattr(login, 'auto_login', never)
    await client.ensure_logged_in()
    assert api.calls.count('/accounts') == 3


def test_each_saved_account_has_its_own_profile(tmp_path):
    other = login.Credentials('demo-team', 'other-user', 'demo-pass')
    a = login.sign_in_profile(tmp_path, _CREDS, wsl=False)
    assert a.startswith(str(tmp_path))
    assert a != login.sign_in_profile(tmp_path, other, wsl=False)
    # WSL drives a Windows program: a Windows-side relative folder.
    assert login.sign_in_profile(tmp_path, _CREDS, wsl=True).startswith(
        'VibeSeller\\feikua\\'
    )


def test_the_port_is_the_one_the_window_chose(tmp_path):
    assert process.debugging_port(str(tmp_path)) is None
    (tmp_path / 'DevToolsActivePort').write_text(
        '54321\n/devtools/x', encoding='utf-8'
    )
    assert process.debugging_port(str(tmp_path)) == 54321


def test_only_our_own_sign_in_window_is_ever_ended(monkeypatch):
    seen = []
    monkeypatch.setattr(
        process, 'run_powershell', lambda s: seen.append(s) or 'dir=C:\\p'
    )
    process.open_sign_in_window("C:\\it's\\p", cdp.SIGN_IN_URL)
    process.end_sign_in_window("C:\\it's\\p")
    for script in seen:
        assert "$d = 'C:\\it''s\\p';" in script
        assert '--user-data-dir=' in script
        assert 'taskkill' not in script
        # Every stop goes through the finder keyed on that folder.
        assert script.count('Stop-Process') == script.count('& $ours | For')
