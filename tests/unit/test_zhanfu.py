"""站斧 adapter tests — the recorded live shapes, placeholdered.

Every response family the probe captured (client 5.3.19, 2026-12-10)
is served by a fake local API (aiohttp) with PLACEHOLDERS ONLY
(``demo-store-*``, ``p0000001``, ``203.0.113.10``). The Http.ini
discovery tests write a fake ini and point ``resolve_http_ini`` at
it; the launch / kernel-process paths are stubbed — the real client
on this dev machine answers on its Http.ini port, so nothing in here
may touch the network beyond the fake server.
"""

import asyncio
import json
import time

from aiohttp import web
import psutil
import pytest

from app.browser.adapters import zhanfu_process as zfp
import app.browser.adapters.zhanfu as zf
from app.browser.adapters.zhanfu import (
    STORE_NOT_FOUND_TEXT,
    ZHANFU_VENDOR,
    ZhanfuBackend,
    ZhanfuClient,
)
import app.browser.adapters.zhanfu_login as login
from app.browser.inject.errors import (
    ClientNotRunning,
    LoginRequired,
    StoreNotFound,
    StoreUnavailable,
)

pytestmark = pytest.mark.unit

_ROWS = [
    {
        'mall_id': 1000001,
        'mall_name': 'demo-store-one',
        'platform_name': '自定义平台',
        'ip_address': '203.0.113.10',
    },
    {
        'mall_id': 1000002,
        'mall_name': 'demo-store-two',
        'platform_name': '亚马逊后台-美国',
        'ip_address': '203.0.113.11',
    },
]


def _envelope(action, args=None, browser_id=''):
    body = {
        'action': action,
        'module': 'WebDriverModule',
        'args': json.dumps(args or {}),
    }
    if browser_id:
        body['browserId'] = str(browser_id)
    return body


def _answer(action, return_obj, ret=200):
    return {
        'action': action,
        'ret': ret,
        'returnObj': return_obj,
        'module': 'WebDriverModule',
    }


class FakeZhanfuAPI:
    """Serves 站斧's recorded response shapes (one route, dispatched on
    the action envelope's ``action`` — every call POSTs to ``/``)."""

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
                return _json(200, _answer('Unknown', None))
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


_servers: list[FakeZhanfuAPI] = []
_clients: list[ZhanfuClient] = []


async def _serve(routes: dict | None = None) -> FakeZhanfuAPI:
    server = FakeZhanfuAPI(routes)
    await server.start()
    _servers.append(server)
    return server


def _client(port: int | None = None, **cfg) -> ZhanfuClient:
    if port is not None:
        cfg['api_port'] = port
    client = ZhanfuClient(cfg)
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


@pytest.fixture(autouse=True)
def _fast_polls(monkeypatch):
    monkeypatch.setattr(zf, '_WEBDRIVER_RETRY_DELAY_S', 0.0)
    monkeypatch.setattr(zf.zhanfu_cdp, 'DELAY_S', 0.0)
    monkeypatch.setattr(zf, '_CLOSE_SETTLE_S', 0.0)


def _list_routes(rows=None, total=None):
    rows = _ROWS if rows is None else rows

    async def _root(request):
        body = await request.json()
        if body['action'] == 'GetBrowserList':
            args = json.loads(body['args'])
            page, limit = int(args['page']), int(args['limit'])
            page_rows = rows[(page - 1) * limit : page * limit]
            return 200, _answer(
                'GetBrowserList',
                {
                    'success': True,
                    'data': {
                        'total': total or len(rows),
                        'page_count': -(-len(rows) // limit),
                        'mall_list': page_rows,
                    },
                    'msg': '',
                },
            )
        return 200, _answer(body['action'], True)

    return {('POST', '/'): _root}


# ── list / pagination / request shapes ───────────────────────────────


async def test_list_parses_rows_into_bare_store_refs():
    server = await _serve(_list_routes())
    client = _client(server.port)
    refs = await client.list_stores()
    assert [r.ref for r in refs] == ['1000001', '1000002']
    assert [r.name for r in refs] == ['demo-store-one', 'demo-store-two']
    assert [r.remote_env for r in refs] == [
        '#1000001 demo-store-one',
        '#1000002 demo-store-two',
    ]
    assert [r.platform for r in refs] == ['自定义平台', '亚马逊后台-美国']
    assert all(r.available for r in refs)


async def test_list_sends_the_documented_envelope():
    server = await _serve(_list_routes())
    client = _client(server.port)
    await client.list_stores()
    body = server.requests[0]['json']
    # args is a JSON STRING with 1-based numbers; no browserId on list.
    assert body['module'] == 'WebDriverModule'
    assert json.loads(body['args']) == {'page': 1, 'limit': 100}
    assert 'browserId' not in body


async def test_list_follows_the_documented_pagination():
    rows = [
        {
            'mall_id': 1000000 + i,
            'mall_name': f'demo-store-{i:03d}',
            'platform_name': '',
        }
        for i in range(1, 6)
    ]
    pages = []

    async def _root(request):
        body = await request.json()
        args = json.loads(body['args'])
        pages.append(int(args['page']))
        page, limit = int(args['page']), int(args['limit'])
        page_rows = rows[(page - 1) * limit : page * limit]
        return 200, _answer(
            'GetBrowserList',
            {
                'success': True,
                'data': {
                    'total': len(rows),
                    'page_count': -(-len(rows) // limit),
                    'mall_list': page_rows,
                },
                'msg': '',
            },
        )

    server = await _serve({('POST', '/'): _root})
    client = _client(server.port)
    client.LIST_PAGE_SIZE = 2
    refs = await client.list_stores()
    assert len(refs) == 5
    assert pages == [1, 2, 3]


async def test_logged_in_zero_stores_is_an_empty_list_not_logged_out():
    """The member-account shape (recorded live): total 0 with a data
    OBJECT — an empty list, never a logged-out verdict."""
    server = await _serve(_list_routes(rows=[]))
    client = _client(server.port)
    assert await client.list_stores() == []


# ── open: OpenBrowser then the GetBrowserWebDriver poll ──────────────


def _open_routes(ports=('54301',)):
    """OpenBrowser answers a bare true (even bogus); the webdriver poll
    walks ``ports`` (each poll consumes one answer)."""
    polls = iter(ports)

    async def _root(request):
        body = await request.json()
        if body['action'] == 'OpenBrowser':
            # Recorded live: browserId is a top-level STRING, args the
            # documented triple with strict types.
            assert body['browserId'] == 'p0000001'
            assert json.loads(body['args']) == {
                'isDownLoadConfirm': False,
                'isOpenMallIndex': True,
                'isSwitchDynamicNetwork': False,
            }
            return 200, _answer('OpenBrowser', True)
        if body['action'] == 'GetBrowserWebDriver':
            try:
                port = next(polls)
            except StopIteration:
                port = '54301'
            if port:
                return 200, _answer(
                    'GetBrowserWebDriver',
                    {
                        'success': True,
                        'msg': '',
                        'WebDriverPort': int(port),
                        'MainHandle': '4393688',
                        'KernalNumber': 137,
                    },
                )
            # The right-after-close shape: success WITHOUT a port.
            return 200, _answer(
                'GetBrowserWebDriver',
                {
                    'success': True,
                    'msg': '',
                    'KernalNumber': 137,
                },
            )
        return 200, _answer(body['action'], True)

    return {('POST', '/'): _root}


async def test_open_polls_until_the_webdriver_port_answers():
    server = await _serve(_open_routes(ports=('', '54301')))
    client = _client(server.port)
    opened = await client.open_store('p0000001')
    assert (opened.cdp_host, opened.cdp_port) == ('127.0.0.1', 54301)
    assert client._opened_ref == 'p0000001'


async def test_open_that_never_comes_up_is_store_not_found(monkeypatch):
    """A bogus id (recorded live): OpenBrowser answers true, every
    webdriver poll answers 超时未获取到 — STORE_NOT_FOUND, the
    adapter's documented message."""

    async def _root(request):
        body = await request.json()
        if body['action'] == 'GetBrowserWebDriver':
            return 200, _answer(
                'GetBrowserWebDriver',
                {
                    'success': False,
                    'msg': '超时未获取到',
                },
            )
        return 200, _answer(body['action'], True)

    server = await _serve({('POST', '/'): _root})
    client = _client(server.port)

    def fake_check(ref):
        return False  # no kernel: a plain not-found, no self-heal

    monkeypatch.setattr(zf, 'kernel_browser_id_running', fake_check)
    with pytest.raises(StoreNotFound, match='站斧里找不到这个店铺'):
        await client.open_store('p0000001')


def test_store_not_found_text_is_the_docs_constant():
    assert STORE_NOT_FOUND_TEXT.startswith('站斧里找不到这个店铺')


async def test_a_mapped_open_error_still_raises():
    async def _root(request):
        body = await request.json()
        if body['action'] == 'OpenBrowser':
            return 200, _answer(
                'OpenBrowser',
                {
                    'success': False,
                    'msg': '设备已过期',
                },
            )
        return 200, _answer(body['action'], True)

    server = await _serve({('POST', '/'): _root})
    client = _client(server.port)
    with pytest.raises(StoreUnavailable, match='设备已过期'):
        await client.open_store('p0000001')


def test_webdriver_port_parses_only_real_ports():
    assert (
        ZhanfuClient._webdriver_port(
            _answer('GetBrowserWebDriver', {'WebDriverPort': 54301})
        )
        == 54301
    )
    assert (
        ZhanfuClient._webdriver_port(
            _answer('GetBrowserWebDriver', {'success': True})
        )
        == 0
    )
    assert ZhanfuClient._webdriver_port(None) == 0
    assert (
        ZhanfuClient._webdriver_port(
            _answer('GetBrowserWebDriver', {'WebDriverPort': 'not-a-port'})
        )
        == 0
    )


# ── logged out: the data-null shape ──────────────────────────────────


_LOGGED_OUT = {
    ('POST', '/'): (
        200,
        _answer('GetBrowserList', {'success': True, 'data': None, 'msg': ''}),
    )
}


async def test_logged_out_list_raises_login_required():
    server = await _serve(_LOGGED_OUT)
    client = _client(server.port)
    with pytest.raises(LoginRequired):
        await client.list_stores()


def test_is_logged_out_only_matches_the_list_shape():
    client = _client()
    # The list's data-null shape (recorded live).
    assert client.is_logged_out(200, _LOGGED_OUT[('POST', '/')][1]) is True
    # Zero stores with a data object (member account) is NOT logged out.
    assert (
        client.is_logged_out(
            200,
            _answer(
                'GetBrowserList',
                {
                    'success': True,
                    'data': {'total': 0, 'page_count': 0, 'mall_list': []},
                    'msg': '',
                },
            ),
        )
        is False
    )
    # OpenBrowser's deceptive bare true is NOT a logged-out verdict.
    assert client.is_logged_out(200, _answer('OpenBrowser', True)) is False
    assert client.is_logged_out(200, 'not json') is False


# ── auto-login: the official Login action, one attempt per flow ──────


def _creds():
    return {'zhanfu_username': 'demo-member', 'zhanfu_password': 'demo-pass'}


def _login_routes(
    calls, *, first_logged_out=True, login_ok=True, login_msgs=None
):
    """A list that is logged out (optionally only the first time), a
    Login action recording every attempt, and 站斧's recorded response
    shapes."""
    state = {'list': 0, 'login': 0}

    async def _root(request):
        body = await request.json()
        action = body['action']
        if action == 'GetBrowserList':
            state['list'] += 1
            if first_logged_out and state['list'] == 1:
                return 200, _answer(
                    'GetBrowserList',
                    {
                        'success': True,
                        'data': None,
                        'msg': '',
                    },
                )
            return 200, _answer(
                'GetBrowserList',
                {
                    'success': True,
                    'data': {'total': 0, 'page_count': 0, 'mall_list': []},
                    'msg': '',
                },
            )
        if action == 'Login':
            state['login'] += 1
            calls.append({
                'args': json.loads(body['args']),
                'attempt': state['login'],
            })
            if login_ok:
                return 200, _answer(
                    'Login',
                    {
                        'success': True,
                        'msg': 'Login success',
                    },
                )
            msg = (
                login_msgs[state['login'] - 1]
                if login_msgs
                else 'Login failed用户名或密码错误'
            )
            return 200, _answer('Login', {'success': False, 'msg': msg})
        return 200, _answer(action, True)

    return {('POST', '/'): _root}


async def test_logged_out_without_credentials_is_actionable():
    server = await _serve(_LOGGED_OUT)
    client = _client(server.port)
    with pytest.raises(LoginRequired, match='没有保存的账号密码'):
        await client.ensure_logged_in()


async def test_logged_out_auto_logins_through_the_login_action(tmp_path):
    calls: list = []
    server = await _serve(_login_routes(calls))
    client = _client(server.port, **_creds())
    client._login_state = login.LoginState(tmp_path / 'login-state.json')
    await client.ensure_logged_in()
    # ONE Login with the persisted 员工 flag (False by default).
    assert len(calls) == 1
    assert calls[0]['args'] == {
        'username': 'demo-member',
        'password': 'demo-pass',
        'isboss': False,
    }


async def test_a_no_counter_failure_flips_the_flag_once_and_persists_it(
    monkeypatch, tmp_path
):
    """A wrong-flag failure is the no-counter 用户名或密码错误 shape
    (recorded live): exactly ONE flip to the other flag, persisted and
    reused by the next flow."""
    calls: list = []
    # Member needs isboss=true here: the first attempt (stored False)
    # fails without the counter, the flip succeeds.
    server = await _serve(_flip_routes(calls))
    state_path = tmp_path / 'login-state.json'
    client = _client(server.port, **_creds())
    client._login_state = login.LoginState(state_path)
    await client.ensure_logged_in()
    assert [c['args']['isboss'] for c in calls] == [False, True]
    # The second flow reuses the persisted flag: one attempt only.
    # (The ping-pong guard would refuse a re-login within 15 min of
    # our own — rewind the clock first, which is what any later flow
    # sees.)
    calls.clear()
    state = json.loads(state_path.read_text(encoding='utf-8'))
    state['last_auto_login'] = time.time() - 16 * 60
    state_path.write_text(json.dumps(state), encoding='utf-8')
    client2 = _client(server.port, **_creds())
    client2._login_state = login.LoginState(state_path)
    await client2.ensure_logged_in()
    assert [c['args']['isboss'] for c in calls] == [True]


def _flip_routes(calls):
    """Always logged out, except the first list right after each
    successful Login (the verification call) — so every new client
    flow has to log in again."""
    state = {'grace': 0}

    async def _root(request):
        body = await request.json()
        action = body['action']
        if action == 'GetBrowserList':
            if state['grace'] > 0:
                state['grace'] -= 1
                return 200, _answer(
                    'GetBrowserList',
                    {
                        'success': True,
                        'data': {'total': 0, 'page_count': 0, 'mall_list': []},
                        'msg': '',
                    },
                )
            return 200, _answer(
                'GetBrowserList',
                {
                    'success': True,
                    'data': None,
                    'msg': '',
                },
            )
        if action == 'Login':
            calls.append({'args': json.loads(body['args'])})
            if body_isboss(body):
                state['grace'] = 1  # the verification list passes
                return 200, _answer(
                    'Login',
                    {
                        'success': True,
                        'msg': 'Login success',
                    },
                )
            return 200, _answer(
                'Login',
                {
                    'success': False,
                    'msg': 'Login failed用户名或密码错误',
                },
            )
        return 200, _answer(action, True)

    return {('POST', '/'): _root}


def body_isboss(body):
    return json.loads(body['args'])['isboss'] is True


async def test_a_counter_failure_never_retries_whatever_flag(tmp_path):
    """The lockout-counter shape (「还有N次将锁定」) is a REAL wrong
    password: no flag flip, no second attempt."""
    calls: list = []

    async def _root(request):
        body = await request.json()
        action = body['action']
        if action == 'GetBrowserList':
            return 200, _answer(
                'GetBrowserList',
                {
                    'success': True,
                    'data': None,
                    'msg': '',
                },
            )
        if action == 'Login':
            calls.append(json.loads(body['args']))
            return 200, _answer(
                'Login',
                {
                    'success': False,
                    'msg': 'Login failed您已输入密码错误1次，还有4次将锁定',
                },
            )
        return 200, _answer(action, True)

    server = await _serve({('POST', '/'): _root})
    client = _client(server.port, **_creds())
    client._login_state = login.LoginState(tmp_path / 'login-state.json')
    with pytest.raises(LoginRequired, match='站斧自动登录失败'):
        await client.ensure_logged_in()
    assert len(calls) == 1


async def test_a_wrong_password_burns_exactly_one_attempt_total(
    tmp_path,
):
    """The persisted wrong-credentials refusal: N consecutive flows
    with the same wrong password make exactly ONE Login call in
    total; re-saving the password re-enables exactly one attempt."""
    calls: list = []

    async def _root(request):
        body = await request.json()
        action = body['action']
        if action == 'GetBrowserList':
            return 200, _answer(
                'GetBrowserList',
                {
                    'success': True,
                    'data': None,
                    'msg': '',
                },
            )
        if action == 'Login':
            calls.append(json.loads(body['args']))
            return 200, _answer(
                'Login',
                {
                    'success': False,
                    'msg': 'Login failed用户名或密码错误',
                },
            )
        return 200, _answer(action, True)

    server = await _serve({('POST', '/'): _root})
    state_path = tmp_path / 'login-state.json'
    for _ in range(5):  # five task starts, one wrong password
        client = _client(server.port, **_creds())
        client._login_state = login.LoginState(state_path)
        with pytest.raises(LoginRequired, match='站斧账号或密码不对'):
            await client.ensure_logged_in()
    # One attempt (the no-counter flip counts as the same flow's
    # single pair — the flip also failed, both are wrong-creds).
    assert len(calls) == 2  # False, then the one flip True
    # Re-saving the password re-enables exactly one attempt pair.
    calls.clear()
    client = _client(
        server.port,
        zhanfu_username='demo-member',
        zhanfu_password='demo-pass-2',
    )
    client._login_state = login.LoginState(state_path)
    with pytest.raises(LoginRequired):
        await client.ensure_logged_in()
    assert len(calls) == 2


async def test_an_unknown_refusal_shape_persists_too(tmp_path):
    """Any well-formed Login refusal — not only the wrong-credentials
    marks — persists against the saved pair: an unknown shape (an
    account lock) must not be retried on every task start."""
    calls: list = []

    async def _root(request):
        body = await request.json()
        action = body['action']
        if action == 'GetBrowserList':
            return 200, _answer(
                'GetBrowserList',
                {
                    'success': True,
                    'data': None,
                    'msg': '',
                },
            )
        if action == 'Login':
            calls.append(json.loads(body['args']))
            return 200, _answer(
                'Login',
                {
                    'success': False,
                    'msg': '账号已锁定，请30分钟后再试',
                },
            )
        return 200, _answer(action, True)

    server = await _serve({('POST', '/'): _root})
    state_path = tmp_path / 'login-state.json'
    for _ in range(4):  # four task starts
        client = _client(server.port, **_creds())
        client._login_state = login.LoginState(state_path)
        with pytest.raises(LoginRequired, match='账号已锁定'):
            await client.ensure_logged_in()
    # One attempt only — an unknown shape never flips the flag and is
    # never retried on a later flow.
    assert len(calls) == 1


async def test_a_transport_failure_is_not_persisted(tmp_path):
    """No JSON answer (transport): nothing was refused, so the next
    flow may try again."""
    calls: list = []

    async def _root(request):
        body = await request.json()
        action = body['action']
        if action == 'GetBrowserList':
            return 200, _answer(
                'GetBrowserList',
                {
                    'success': True,
                    'data': None,
                    'msg': '',
                },
            )
        if action == 'Login':
            calls.append(json.loads(body['args']))
            return 500, 'server error'
        return 200, _answer(action, True)

    server = await _serve({('POST', '/'): _root})
    state_path = tmp_path / 'login-state.json'
    for _ in range(2):
        client = _client(server.port, **_creds())
        client._login_state = login.LoginState(state_path)
        with pytest.raises(LoginRequired):
            await client.ensure_logged_in()
    assert len(calls) == 2  # retried: nothing was refused


def test_login_state_keys_are_salted_per_file(tmp_path):
    """The credentials/username keys are HMACs under a per-file random
    salt: two state files key the SAME credentials differently, and
    nothing at rest is a bare hash of the password."""
    a = login.LoginState(tmp_path / 'a.json')
    b = login.LoginState(tmp_path / 'b.json')
    key_a = a.creds_key('demo-member', 'demo-pass')
    key_b = b.creds_key('demo-member', 'demo-pass')
    assert key_a != key_b  # different salts
    assert a.creds_key('demo-member', 'demo-pass') == key_a  # stable
    assert a.user_key('demo-member') != b.user_key('demo-member')
    # The isboss flag resets when the account changes, survives a
    # password change.
    a.record_isboss(True, a.user_key('demo-member'))
    assert a.isboss(a.user_key('demo-member')) is True
    assert a.isboss(a.user_key('someone-else')) is False


async def test_a_rate_limit_refusal_gets_the_neutral_hint(tmp_path):
    """A non-wrong-credentials refusal (the live-recorded rate limit
    「操作频繁」) must NOT claim the account or password is wrong — it
    gets the neutral auto-login-paused advice."""
    calls: list = []

    async def _root(request):
        body = await request.json()
        action = body['action']
        if action == 'GetBrowserList':
            return 200, _answer(
                'GetBrowserList',
                {
                    'success': True,
                    'data': None,
                    'msg': '',
                },
            )
        if action == 'Login':
            calls.append(json.loads(body['args']))
            return 200, _answer(
                'Login',
                {
                    'success': False,
                    'msg': 'Login failed操作频繁，请稍后再试。',
                },
            )
        return 200, _answer(action, True)

    server = await _serve({('POST', '/'): _root})
    client = _client(server.port, **_creds())
    client._login_state = login.LoginState(tmp_path / 'login-state.json')
    with pytest.raises(LoginRequired) as exc:
        await client.ensure_logged_in()
    text = str(exc.value)
    assert '站斧拒绝了自动登录：Login failed操作频繁，请稍后再试' in text
    assert '自动登录已暂停' in text
    assert '账号或密码不对' not in text  # the account may be fine
    assert '。。' not in text  # the trailing 。 was stripped
    assert len(calls) == 1  # no flag flip on a non-credentials shape


async def test_the_persisted_refusal_reuses_the_shape_correct_hint(
    tmp_path,
):
    """A later flow on the SAME saved pair shows the recorded msg with
    the hint its SHAPE dictates (wrong-creds vs neutral)."""
    state = login.LoginState(tmp_path / 'login-state.json')
    # A recorded wrong-credentials refusal → the re-enter advice.
    state.record_wrong_credentials(
        state.creds_key('demo-member', 'demo-pass'),
        'Login failed您已输入密码错误1次，还有4次将锁定。',
    )
    client = _client(zhanfu_username='demo-member', zhanfu_password='demo-pass')
    _clients.remove(client)  # not backed by a server

    async def _logged_out():
        return False

    client.is_logged_in = _logged_out
    client._login_state = state
    with pytest.raises(LoginRequired) as exc:
        await client.ensure_logged_in()
    text = str(exc.value)
    assert '站斧自动登录失败' in text
    assert '站斧账号或密码不对' in text
    # A recorded rate-limit refusal on the same pair → the neutral
    # advice (the pair was NOT proven wrong).
    state.record_wrong_credentials(
        state.creds_key('demo-member', 'demo-pass'),
        'Login failed操作频繁，请稍后再试。',
    )
    client2 = _client(
        zhanfu_username='demo-member', zhanfu_password='demo-pass'
    )
    _clients.remove(client2)
    client2.is_logged_in = _logged_out
    client2._login_state = state
    with pytest.raises(LoginRequired) as exc2:
        await client2.ensure_logged_in()
    text2 = str(exc2.value)
    assert '站斧拒绝了自动登录' in text2
    assert '账号或密码不对' not in text2
    # No recorded msg → the plain sign-in-by-hand prefix.
    state.record_wrong_credentials(
        state.creds_key('demo-member', 'demo-pass'), ''
    )
    client3 = _client(
        zhanfu_username='demo-member', zhanfu_password='demo-pass'
    )
    _clients.remove(client3)
    client3.is_logged_in = _logged_out
    client3._login_state = state
    with pytest.raises(LoginRequired, match='站斧自动登录没有成功'):
        await client3.ensure_logged_in()


def test_compose_login_failure_strips_trailing_punctuation():
    out = login.compose_login_failure('Login failed操作频繁，请稍后再试。')
    assert '请稍后再试。自动登录已暂停' in out
    assert '。。' not in out
    out2 = login.compose_login_failure('Login failed密码错误!')
    assert '密码错误!。' not in out2
    assert '密码错误。站斧账号或密码不对' in out2


async def test_a_kick_ping_pong_refuses_with_the_hint(tmp_path):
    """Our own auto-login < 15 min ago + logged out again = a device
    conflict — refuse, never loop."""
    state = login.LoginState(tmp_path / 'login-state.json')
    state.record_auto_login()  # our login was just now
    calls: list = []
    server = await _serve(_login_routes(calls))
    client = _client(server.port, **_creds())
    client._login_state = state
    with pytest.raises(LoginRequired, match='另一台电脑'):
        await client.ensure_logged_in()
    assert calls == []


async def test_a_sign_in_we_did_not_do_lifts_the_refusal(tmp_path):
    state = login.LoginState(tmp_path / 'login-state.json')
    state.record_kick()
    state.record_wrong_credentials('abc', 'Login failed用户名或密码错误')
    state.record_signed_in()  # the user signed in by hand
    assert state.refuse_auto_login('abc') is None


# ── error mapping (recorded shapes) ──────────────────────────────────


def test_map_error_ignores_success_and_non_dicts():
    client = _client()
    assert client.map_error(200, _answer('OpenBrowser', True)) is None
    assert client.map_error(200, 'not json') is None


def test_ret_400_maps_to_store_unavailable():
    client = _client()
    err = client.map_error(400, {'action': 'X', 'ret': 400})
    assert isinstance(err, StoreUnavailable)


# ── port discovery: the client's own Http.ini ────────────────────────


async def test_discovery_reads_the_http_ini_and_probes_it(
    monkeypatch, tmp_path
):
    server = await _serve(_list_routes())
    ini = tmp_path / 'Http.ini'
    ini.write_text(f'[Common]\nhttpport={server.port}\n', encoding='utf-8')

    async def fake_ini():
        return str(ini)

    monkeypatch.setattr(zf, 'resolve_http_ini', fake_ini)

    client = _client()

    async def fake_answers(base, port):
        return port == server.port

    monkeypatch.setattr(zf, 'api_answers', fake_answers)
    assert await client.discover_port() == server.port


def test_read_httpport_parses_the_ini_shape(tmp_path):
    ini = tmp_path / 'Http.ini'
    ini.write_text('[Common]\nhttpport=12622\n', encoding='utf-8')
    assert zf.read_httpport(str(ini)) == 12622
    ini.write_text('[Common]\nhttpport=not-a-port\n', encoding='utf-8')
    assert zf.read_httpport(str(ini)) is None
    assert zf.read_httpport(str(tmp_path / 'missing.ini')) is None


async def test_api_answers_requires_the_action_echo():
    """A foreign HTTP server on the recorded port does not count (a
    stale Http.ini must never dial a foreign holder as the API)."""

    async def plain(request):
        return web.Response(text='<html>not zhanfu</html>')

    for handler, expected in ((plain, False),):
        app = web.Application()
        app.router.add_post('/', handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        port = runner.addresses[0][1]
        try:
            assert await zf.api_answers('http://127.0.0.1', port) is expected
        finally:
            await runner.cleanup()


async def test_discovery_branch_2_the_running_clients_argv_port(
    monkeypatch, tmp_path
):
    """No Http.ini (mac-style builds write none): the RUNNING
    client's --httpport argv is the source — it survives our server
    restarts, needs no state of ours."""
    monkeypatch.setattr(zf, 'resolve_http_ini', _no_ini(tmp_path))
    monkeypatch.setattr(zf, 'client_httpport_from_argv', lambda: 17801)
    monkeypatch.setattr(
        zf, 'client_main_pid', lambda: None
    )  # argv found: no listener scan needed
    answered = {17801}

    async def fake_answers(base, port):
        return port in answered

    monkeypatch.setattr(zf, 'api_answers', fake_answers)
    client = _client()
    assert await client.discover_port() == 17801


async def test_discovery_branch_3_the_running_clients_own_listener(
    monkeypatch, tmp_path
):
    """The client silently moved off its asked-for port (recorded
    live on Windows): the argv port does not answer, but the running
    MAIN's own listener does."""
    monkeypatch.setattr(zf, 'resolve_http_ini', _no_ini(tmp_path))
    monkeypatch.setattr(
        zf, 'client_httpport_from_argv', lambda: 17801
    )  # asked for 17801...
    monkeypatch.setattr(zf, 'client_main_pid', lambda: 4242)
    monkeypatch.setattr(
        zf, 'client_listener_ports', lambda pid: [12621, 12627]
    )  # ...but listens on 12621 (WSS) and 12627 (the API)
    answering = {12627}

    async def fake_answers(base, port):
        return port in answering

    monkeypatch.setattr(zf, 'api_answers', fake_answers)
    client = _client()
    assert await client.discover_port() == 12627


def _no_ini(tmp_path):
    async def fake_ini():
        return str(tmp_path / 'absent.ini')  # no file: branch 1 skips

    return fake_ini


async def test_discovery_skips_a_port_that_does_not_answer(
    monkeypatch, tmp_path
):
    client = _client()

    async def fake_answers(base, port):
        return False

    monkeypatch.setattr(zf, 'resolve_http_ini', _no_ini(tmp_path))
    monkeypatch.setattr(zf, 'client_httpport_from_argv', lambda: 17801)
    monkeypatch.setattr(zf, 'client_main_pid', lambda: 4242)
    monkeypatch.setattr(zf, 'client_listener_ports', lambda pid: [12621])
    monkeypatch.setattr(zf, 'api_answers', fake_answers)
    assert await client.discover_port() is None


async def test_a_running_client_without_an_api_is_quit_first(
    monkeypatch,
):
    """The 紫鸟-style relaunch (user decision): a client that runs
    WITHOUT serving the API (the current mac build) is quit first —
    only the located install's own processes — and relaunched with
    the official flags on a port we pick; a launch beside a running
    instance would be a single-instance no-op."""
    stopped: list = []
    launches: list = []
    ports = iter([None, 17801])  # discovery before / after the launch

    async def fake_discover():
        return next(ports)

    monkeypatch.setattr(zf, '_LAUNCH_POLL_DELAY_S', 0.01)
    monkeypatch.setattr(
        zf, 'client_main_pid', lambda: 4242
    )  # the client IS running
    client = _client()
    monkeypatch.setattr(client, 'discover_port', fake_discover)

    async def fake_stop():
        stopped.append(True)
        return True

    monkeypatch.setattr(client, '_stop_client_processes', fake_stop)

    async def fake_launch():
        launches.append(True)

    monkeypatch.setattr(client, 'launch_client', fake_launch)
    await client.ensure_running()
    assert stopped == [True]  # quit before the flagged relaunch
    assert launches == [True]
    assert client._port == 17801


async def test_a_dead_client_is_launched_without_quitting(monkeypatch):
    """No client running: nothing to quit — straight to the flagged
    launch."""
    stopped: list = []
    launches: list = []
    ports = iter([None, 17801])

    async def fake_discover():
        return next(ports)

    monkeypatch.setattr(zf, '_LAUNCH_POLL_DELAY_S', 0.01)
    monkeypatch.setattr(zf, 'client_main_pid', lambda: None)
    client = _client()
    monkeypatch.setattr(client, 'discover_port', fake_discover)

    async def fake_stop():
        stopped.append(True)
        return True

    monkeypatch.setattr(client, '_stop_client_processes', fake_stop)

    async def fake_launch():
        launches.append(True)

    monkeypatch.setattr(client, 'launch_client', fake_launch)
    await client.ensure_running()
    assert stopped == []  # nothing was running: nothing quit
    assert launches == [True]


def test_parse_httpport_from_a_command_line():
    assert (
        zfp._parse_httpport(
            '/Applications/站斧.app/Contents/MacOS/站斧 '
            '--run_type=web_driver --ipc_type=http --httpport=17801'
        )
        == 17801
    )
    assert zfp._parse_httpport('--httpport=0') is None
    assert zfp._parse_httpport('--httpport=99999') is None
    assert zfp._parse_httpport('no flags here') is None
    assert zfp._parse_httpport('') is None


def test_launch_args_never_run_a_second_instance():
    """ONE client, shared with the user (user decision): the official
    automation flags carry no --multip, and the launch always passes
    a chosen port."""
    assert '--multip' not in zfp.LAUNCH_ARGS
    assert '--run_type=web_driver' in zfp.LAUNCH_ARGS
    assert '--ipc_type=http' in zfp.LAUNCH_ARGS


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

    monkeypatch.setattr(zf, '_LAUNCH_POLL_DELAY_S', 0.01)
    ports = iter([None, None, 54301])

    async def fake_discover():
        return next(ports)

    client = _client()
    monkeypatch.setattr(client, 'discover_port', fake_discover)
    monkeypatch.setattr(client, 'launch_client', fake_launch)
    await client.ensure_running()
    assert launched == [True]
    assert client._port == 54301


async def test_ensure_running_recovers_through_the_bounded_round(
    monkeypatch,
):
    """A half-dead client (main alive, HTTP child gone — a plain
    relaunch is a single-instance no-op) is stopped and relaunched
    ONCE; the second poll finds the port."""
    launches = []

    async def fake_launch():
        launches.append(True)

    async def fake_stop():
        return True  # the recovery round stopped the install's procs

    monkeypatch.setattr(zf, '_LAUNCH_POLL_DELAY_S', 0.01)
    ports = iter([None] * 16 + [54301])

    async def fake_discover():
        return next(ports)

    client = _client()
    monkeypatch.setattr(client, 'launch_client', fake_launch)
    monkeypatch.setattr(client, '_stop_client_processes', fake_stop)
    monkeypatch.setattr(client, 'discover_port', fake_discover)
    await client.ensure_running()
    assert len(launches) == 2  # the launch + exactly one recovery round
    assert client._port == 54301


async def test_ensure_running_gives_up_after_one_recovery_round(
    monkeypatch,
):
    launches = []

    async def fake_launch():
        launches.append(True)

    async def fake_stop():
        return False

    monkeypatch.setattr(zf, '_LAUNCH_POLL_DELAY_S', 0.01)

    async def fake_discover():
        return None

    client = _client()
    monkeypatch.setattr(client, 'launch_client', fake_launch)
    monkeypatch.setattr(client, '_stop_client_processes', fake_stop)
    monkeypatch.setattr(client, 'discover_port', fake_discover)
    with pytest.raises(ClientNotRunning, match='did not come up'):
        await client.ensure_running()
    assert len(launches) == 1


def test_stop_client_processes_needs_a_located_install():
    client = _client()
    assert client._located_install == ''
    assert asyncio.run(client._stop_client_processes()) is False


# ── env_was_open: the process truth ──────────────────────────────────


async def test_env_was_open_states(monkeypatch):
    client = _client()

    def fake_check(ref):
        return {'open': True, 'closed': False}[ref]

    monkeypatch.setattr(zf, 'kernel_browser_id_running', fake_check)
    assert await client.env_was_open('open') is True
    assert await client.env_was_open('closed') is False


async def test_env_was_open_raises_when_the_check_cannot_answer(
    monkeypatch,
):
    client = _client()

    def fake_check(ref):
        return None

    monkeypatch.setattr(zf, 'kernel_browser_id_running', fake_check)
    with pytest.raises(StoreUnavailable, match='process query'):
        await client.env_was_open('p0000001')


async def test_open_self_heals_an_orphaned_kernel(monkeypatch):
    """The wedge (recorded live): the client serves no port forever
    while an orphaned kernel lives — kill the orphan, retry the open
    once, and the second poll succeeds."""
    polls = {'n': 0}
    opens = {'n': 0}

    async def _root(request):
        body = await request.json()
        action = body['action']
        if action == 'OpenBrowser':
            opens['n'] += 1
        if action == 'GetBrowserWebDriver':
            polls['n'] += 1
            if polls['n'] > 3:
                return 200, _answer(
                    'GetBrowserWebDriver',
                    {
                        'success': True,
                        'msg': '',
                        'WebDriverPort': 54301,
                        'MainHandle': '4393688',
                        'KernalNumber': 137,
                    },
                )
            # The fast no-port shape while the orphan lives.
            return 200, _answer(
                'GetBrowserWebDriver',
                {
                    'success': True,
                    'msg': '',
                    'KernalNumber': 137,
                },
            )
        return 200, _answer(action, True)

    server = await _serve({('POST', '/'): _root})
    client = _client(server.port)
    # Enough polls for TWO open attempts (the heal retries the open).
    monkeypatch.setattr(zf, '_WEBDRIVER_ATTEMPTS', 3)

    def fake_alive(ref):
        return polls['n'] <= 3  # the orphan lives until the kill

    killed: list = []

    def fake_kill(ref):
        killed.append(ref)
        polls['n'] += 100  # the kill un-wedges: the next poll answers

    monkeypatch.setattr(zf, 'kernel_browser_id_running', fake_alive)
    monkeypatch.setattr(zf, 'kill_kernel_tree', fake_kill)
    opened = await client.open_store('p0000001')
    assert opened.cdp_port == 54301
    assert killed == ['p0000001']
    assert opens['n'] == 2  # the open + exactly one heal retry


# ── the mac process identity: flag AND Zhanfu path ──────────────────


class _FakeMacProc:
    def __init__(self, exe, cmdline):
        self.info = {'pid': 1, 'exe': exe, 'cmdline': cmdline}


def _patch_mac_procs(monkeypatch, procs):
    monkeypatch.setattr(psutil, 'process_iter', lambda attrs=None: list(procs))


def test_mac_kernel_check_requires_a_zhanfu_path(monkeypatch):
    """Ziniao (the same company's SuperBrowser) also passes numeric
    browser ids to its kernels — a flag-only match would signal a
    Ziniao store's kernel. Identity is the flag AND a Zhanfu path."""
    zhanfu_kernel = _FakeMacProc(
        '/Users/demo/Library/zhanfubrowser/kernalv5/Core/137/zhanfu',
        ['zhanfubrowser', '--browser_id=p0000001'],
    )
    ziniao_kernel = _FakeMacProc(
        '/Applications/superbrowser.app/Contents/MacOS/ziniaobrowser',
        ['ziniaobrowser', '--browser_id=p0000001'],
    )
    _patch_mac_procs(monkeypatch, [zhanfu_kernel, ziniao_kernel])
    assert zfp._kernel_running_mac('p0000001') is True
    # Without the Zhanfu kernel only the Ziniao one matches the flag:
    # NOT ours, never signalled.
    _patch_mac_procs(monkeypatch, [ziniao_kernel])
    assert zfp._kernel_running_mac('p0000001') is False
    # A prefix id never matches (p0000001 vs p00000012).
    other = _FakeMacProc(
        '/Users/demo/Library/zhanfubrowser/kernalv5/Core/137/zhanfu',
        ['zhanfubrowser', '--browser_id=p00000012'],
    )
    _patch_mac_procs(monkeypatch, [other])
    assert zfp._kernel_running_mac('p0000001') is False


def test_mac_kernel_kill_only_signals_zhanfu_paths(monkeypatch):
    killed: list = []

    class _Killable(_FakeMacProc):
        def kill(self):
            killed.append(self.info['cmdline'][0])

    zhanfu_kernel = _Killable(
        '/Users/demo/Library/zhanfubrowser/kernalv5/Core/137/zhanfu',
        ['zhanfubrowser', '--browser_id=p0000001'],
    )
    ziniao_kernel = _Killable(
        '/Applications/superbrowser.app/Contents/MacOS/ziniaobrowser',
        ['ziniaobrowser', '--browser_id=p0000001'],
    )
    _patch_mac_procs(monkeypatch, [zhanfu_kernel, ziniao_kernel])
    assert zfp._kill_kernel_mac('p0000001') is True
    assert killed == ['zhanfubrowser']


# ── close: verified for our own opens, bounded ───────────────────────


async def test_close_verifies_and_retries_while_the_kernel_lives(
    monkeypatch,
):
    """A close during the check page can leave the kernel alive
    (recorded live) — the close is retried while the process check
    says the kernel lives, then given up with a warning."""
    closes = {'n': 0}

    async def _root(request):
        body = await request.json()
        if body['action'] == 'CloseBrowser':
            assert body['args'] == ''
            assert body['browserId'] == 'p0000001'
            closes['n'] += 1
        return 200, _answer(body['action'], True)

    server = await _serve({('POST', '/'): _root})
    client = _client(server.port)
    client._opened_ref = 'p0000001'  # OUR open

    alive = {'first': True}

    def fake_check(ref):
        was = alive['first']
        alive['first'] = False
        return was  # alive after round 1, gone after round 2

    monkeypatch.setattr(zf, 'kernel_browser_id_running', fake_check)
    await client.close_store('p0000001')
    assert closes['n'] == 2


async def test_close_kills_the_orphan_the_client_cannot_clear(
    monkeypatch,
):
    """CloseBrowser cannot clear an orphaned kernel (recorded live) —
    after the bounded rounds the orphan is killed by its exact
    browser_id."""
    closes = {'n': 0}

    async def _root(request):
        body = await request.json()
        if body['action'] == 'CloseBrowser':
            closes['n'] += 1
        return 200, _answer(body['action'], True)

    server = await _serve({('POST', '/'): _root})
    client = _client(server.port)
    client._opened_ref = 'p0000001'  # OUR open

    def fake_alive(ref):
        return True  # the kernel survives every close round

    killed: list = []

    def fake_kill(ref):
        killed.append(ref)

    monkeypatch.setattr(zf, 'kernel_browser_id_running', fake_alive)
    monkeypatch.setattr(zf, 'kill_kernel_tree', fake_kill)
    await client.close_store('p0000001')
    assert closes['n'] == zf._CLOSE_ROUNDS
    assert killed == ['p0000001']


async def test_close_of_a_foreign_ref_is_a_single_best_effort_call(
    monkeypatch,
):
    closes = {'n': 0}

    async def _root(request):
        body = await request.json()
        closes['n'] += 1
        return 200, _answer(body['action'], True)

    server = await _serve({('POST', '/'): _root})
    client = _client(server.port)  # _opened_ref is None: not our open

    def _no_check(ref):
        raise AssertionError('a foreign ref is never process-checked')

    monkeypatch.setattr(zf, 'kernel_browser_id_running', _no_check)
    await client.close_store('p0000001')
    assert closes['n'] == 1


async def test_close_never_raises_even_when_the_api_is_down():
    client = _client(1)  # nothing listens
    await client.close_store('p0000001')


# ── after_open: the check tab resolves into the store page ───────────


async def test_after_open_waits_for_and_focuses_the_store_page():
    async def _list(request):
        return web.json_response([
            {'type': 'page', 'url': u, 'id': f't{i}'}
            for i, u in enumerate([
                'chrome-extension://ddkdfkgahdpgifkilngdlficgkioeiig'
                '/contentPage/check.html?mallId=p0000001',
            ])
        ])

    async def _list2(request):
        return web.json_response([
            {'type': 'page', 'url': u, 'id': f't{i}'}
            for i, u in enumerate([
                'https://sellercentral.example.com/ap/signin',
                'chrome-extension://ddkdfkgahdpgifkilngdlficgkioeiig'
                '/contentPage/check.html?mallId=p0000001',
            ])
        ])

    state = {'phase': 0}
    activated_ws: list = []

    async def _version(request):
        return web.json_response({
            'Browser': 'Chrome/137.0.7151.86',
            'webSocketDebuggerUrl': f'ws://127.0.0.1:{SERVER_PORT[0]}'
            '/devtools/browser/x',
        })

    async def _ws(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            body = json.loads(msg.data)
            activated_ws.append(body)
            await ws.send_json({'id': body['id'], 'result': {}})
        return ws

    app = web.Application()

    async def _list_dispatch(request):
        if state['phase'] == 0:
            state['phase'] = 1
            return await _list(request)
        return await _list2(request)

    app.router.add_get('/json/list', _list_dispatch)
    app.router.add_get('/json/version', _version)
    app.router.add_get('/devtools/browser/x', _ws)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = runner.addresses[0][1]
    SERVER_PORT[0] = port
    try:
        client = _client()
        await client.after_open(zf.OpenedStore('127.0.0.1', port))
        # The store page (the first http target) was focused, not the
        # extension check tab.
        assert activated_ws[0]['method'] == 'Target.activateTarget'
        assert activated_ws[0]['params']['targetId'] == 't0'
    finally:
        await runner.cleanup()


SERVER_PORT = [0]


async def test_after_open_gives_up_bounded_when_no_store_page():
    """Only the check tab ever appears — a warning, never an error."""

    async def _list(request):
        return web.json_response([
            {
                'type': 'page',
                'url': 'chrome-extension://x/check.html',
                'id': 't0',
            },
        ])

    app = web.Application()
    app.router.add_get('/json/list', _list)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = runner.addresses[0][1]
    try:
        client = _client()
        # Bounded: the patched delay is 0 and attempts are few.
        monkey = pytest.MonkeyPatch()
        monkey.setattr(zf.zhanfu_cdp, 'ATTEMPTS', 2)
        try:
            await client.after_open(zf.OpenedStore('127.0.0.1', port))
        finally:
            monkey.undo()
    finally:
        await runner.cleanup()


# ── the spec ─────────────────────────────────────────────────────────


def test_spec_declares_the_bitbrowser_shaped_single_login():
    assert ZHANFU_VENDOR.key == 'zhanfu'
    assert ZHANFU_VENDOR.account_cardinality == 'single'
    assert [f.key for f in ZHANFU_VENDOR.credential_fields] == [
        'username',
        'password',
    ]
    assert [f.secret for f in ZHANFU_VENDOR.credential_fields] == [
        False,
        True,
    ]
    assert ZHANFU_VENDOR.lists_profiles is True
    assert ZHANFU_VENDOR.picker_kind == 'generic'
    assert ZHANFU_VENDOR.display_name_zh == '站斧'
    assert ZHANFU_VENDOR.display_name_en == 'Zhanfu'
    # The task-agent guard: the userData dir and the kernel store.
    assert ZHANFU_VENDOR.private_paths == (
        'ZhanFu',
        'zhanfubrowser',
        'kernalv5',
    )
    # All ports are dynamic (Http.ini); nothing fixed to declare.
    assert ZHANFU_VENDOR.local_ports == ()
    assert ZHANFU_VENDOR.win_app.exe_names == ('站斧.exe',)
    assert ZHANFU_VENDOR.i18n_prefix == 'vendors.zhanfu'


async def test_backend_refuses_unsupported_platforms(monkeypatch):
    backend = ZhanfuBackend()
    monkeypatch.setattr(zf, 'get_platform', lambda: 'linux')
    with pytest.raises(Exception, match='supports'):
        await backend.start({'store_id': 'demo'})
