"""Unit tests for ``app.ai.model_path`` — the model connection's path.

The decision ranks every candidate path (the proxy Claude Code would
use, the OS proxy, direct) by the CLASS of its answer to the key-check
request (``GET <base>/v1/models`` with the profile's own credential):
2xx > other HTTP except 403 > 403 > 5xx > no answer; the fastest
within the best class wins. One row of the design's coverage table =
one test here. Probes are stubbed with canned answers (the conftest
default is "no path answered"); the real-CLI chain is pinned in
``tests/integration/test_claude_cli_model_path.py``.
"""

import json
import socket
import time

import pytest

from app.ai import model_path
from app.ai.agent_proxy import apply_model_path, launch_settings
from app.ai.model_path import class_rank, decide_model_path

pytestmark = pytest.mark.unit

ENV_PROXY = 'http://env-proxy.example:1'
OS_PROXY = 'http://os-proxy.example:7890'


class ProbeStub:
    """Canned answers per proxy URL (None = direct), with per-path
    delays for speed tests."""

    def __init__(
        self,
        answers: dict[str | None, tuple[int | None, str]],
        delay: dict[str | None, float] | None = None,
    ):
        self.answers = answers
        self.delay = delay or {}
        self.calls: list[str | None] = []

    def __call__(self, base_url, headers, proxy):
        self.calls.append(proxy)
        time.sleep(self.delay.get(proxy, 0))
        return self.answers.get(proxy, (None, ''))


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """No proxy vars, no OS proxy, an isolated settings file."""
    for var in model_path.PROXY_KEYS + ('NO_PROXY', 'no_proxy'):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(model_path.system_proxy, 'os_proxy', lambda: None)
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.delenv('CLAUDE_CONFIG_DIR', raising=False)
    return monkeypatch


def _install(monkeypatch, stub: ProbeStub):
    monkeypatch.setattr(model_path, '_probe_one', stub)
    model_path._decision_cache.clear()


BASE = 'https://model.example'


def _env(token: str = 'token') -> dict[str, str]:
    return {
        'ANTHROPIC_BASE_URL': BASE,
        'ANTHROPIC_AUTH_TOKEN': token,
        'PATH': '/bin',
    }


def _os_proxy_on(monkeypatch, url: str = OS_PROXY):
    monkeypatch.setattr(model_path.system_proxy, 'os_proxy', lambda: url)


def _dead_url() -> str:
    """A loopback port that refuses: bound once, then closed."""
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    url = f'http://127.0.0.1:{s.getsockname()[1]}'
    s.close()
    return url


# ── the ranking rule ───────────────────────────────────


def test_class_rank_order():
    assert class_rank(200) < class_rank(401)
    assert class_rank(401) < class_rank(403)
    assert class_rank(403) < class_rank(502)
    assert class_rank(502) < class_rank(None)
    assert class_rank(204) == class_rank(200)
    assert class_rank(404) == class_rank(401)


def test_row1_region_block_direct_proxy_answers(clean_env, monkeypatch):
    # OS proxy 401 (reached, serving), direct 403 (refused this path):
    # the proxy is the better path — the 403 was the network.
    _os_proxy_on(monkeypatch)
    _install(monkeypatch, ProbeStub({OS_PROXY: (401, '{}'), None: (403, '{}')}))
    decision = decide_model_path(BASE, _env())
    assert decision.proxy == OS_PROXY
    assert decision.status == 401


def test_row2_same_class_fastest_wins(clean_env, monkeypatch):
    _os_proxy_on(monkeypatch)
    _install(
        monkeypatch,
        ProbeStub(
            {ENV_PROXY: (200, '{}'), OS_PROXY: (200, '{}'), None: (403, '{}')},
            delay={ENV_PROXY: 0.2},
        ),
    )
    decision = decide_model_path(BASE, {**_env(), 'HTTPS_PROXY': ENV_PROXY})
    assert decision.proxy == OS_PROXY


def test_row3_no_proxy_anywhere_probes_direct_only(clean_env, monkeypatch):
    stub = ProbeStub({None: (403, '{"error":{"message":"no"}}')})
    _install(monkeypatch, stub)
    decision = decide_model_path(BASE, _env())
    assert decision.proxy is None
    assert decision.status == 403
    assert stub.calls == [None]  # direct only — no proxy to probe


def test_row5_direct_fastest_wins(clean_env, monkeypatch):
    _os_proxy_on(monkeypatch)
    _install(
        monkeypatch,
        ProbeStub(
            {ENV_PROXY: (200, '{}'), OS_PROXY: (200, '{}'), None: (200, '{}')},
            delay={ENV_PROXY: 0.2, OS_PROXY: 0.2},
        ),
    )
    decision = decide_model_path(BASE, {**_env(), 'HTTPS_PROXY': ENV_PROXY})
    assert decision.proxy is None


def test_row6_proxy_reaches_direct_does_not(clean_env, monkeypatch):
    # No env proxy at all: the OS proxy is still a candidate — Claude
    # Code never reads it, but the decision can hand it over.
    _os_proxy_on(monkeypatch)
    _install(monkeypatch, ProbeStub({OS_PROXY: (200, '{}'), None: (None, '')}))
    decision = decide_model_path(BASE, _env())
    assert decision.proxy == OS_PROXY
    assert decision.status == 200


def test_row7_dead_exported_proxy_better_paths_win(clean_env, monkeypatch):
    dead = _dead_url()
    _os_proxy_on(monkeypatch)
    _install(
        monkeypatch,
        ProbeStub(
            {dead: (None, ''), OS_PROXY: (200, '{}'), None: (200, '{}')},
            delay={OS_PROXY: 0.2},
        ),
    )
    decision = decide_model_path(
        BASE, {**_env(), 'HTTPS_PROXY': dead, 'ALL_PROXY': dead}
    )
    assert decision.proxy is None  # direct answered faster


def test_row8_all_paths_same_class_is_about_the_key(clean_env, monkeypatch):
    _os_proxy_on(monkeypatch)
    _install(monkeypatch, ProbeStub({OS_PROXY: (401, '{}'), None: (401, '{}')}))
    decision = decide_model_path(BASE, _env())
    assert decision.usable
    assert decision.status == 401  # reported exactly as before


def test_row11_no_path_answered_is_not_usable(clean_env, monkeypatch):
    # Direct is deliberately SLOWER: the fastest no-answer path is the
    # proxy, so the pinned rule ("must NOT be landed") is exercised
    # deterministically, not by thread-timing luck (a CI run saw the
    # proxy's no-answer measured 6 µs faster and land as the decision).
    _install(
        monkeypatch,
        ProbeStub(
            {ENV_PROXY: (None, ''), None: (None, '')}, delay={None: 0.001}
        ),
    )
    decision = decide_model_path(BASE, {**_env(), 'HTTPS_PROXY': ENV_PROXY})
    assert not decision.usable
    # The fastest no-answer path must NOT be landed as a proxy.
    assert decision.proxy is None


def test_socks_proxy_is_trusted_unprobed(clean_env, monkeypatch):
    stub = ProbeStub({})
    _install(monkeypatch, stub)
    decision = decide_model_path(
        BASE, {**_env(), 'HTTPS_PROXY': 'socks5://127.0.0.1:1080'}
    )
    assert decision.proxy == 'socks5://127.0.0.1:1080'
    assert decision.forced
    assert stub.calls == []


def test_off_switch_forces_direct_without_probing(clean_env, monkeypatch):
    stub = ProbeStub({})
    _install(monkeypatch, stub)
    decision = decide_model_path(
        BASE,
        {
            **_env(),
            'HTTPS_PROXY': OS_PROXY,
            'VIBE_SELLER_PROXY': 'off',
        },
    )
    assert decision.proxy is None and decision.forced
    assert stub.calls == []


def test_decision_is_cached_per_endpoint_and_credential(clean_env, monkeypatch):
    _os_proxy_on(monkeypatch)
    stub = ProbeStub({OS_PROXY: (200, '{}'), None: (403, '{}')})
    _install(monkeypatch, stub)
    decide_model_path(BASE, _env())
    decide_model_path(BASE, _env())  # cached — no new probes
    assert len(stub.calls) == 2
    decide_model_path(BASE, _env(token='other'))  # new credential
    assert len(stub.calls) == 4


# ── the landing (app.ai.agent_proxy.apply_model_path) ────────────


async def test_landing_nothing_to_decide_is_a_no_op(clean_env):
    env = _env()
    payload = launch_settings()
    assert await apply_model_path(env, 't1', payload) is None
    assert env == _env()
    assert payload == launch_settings()


async def test_landing_direct_names_host_in_no_proxy(clean_env, monkeypatch):
    # Row 5/S3: proxies exist, direct wins — the model host is APPENDED
    # to NO_PROXY in both the env and the launch settings payload, and
    # the working proxy stays for the agent's other traffic.
    _install(
        monkeypatch,
        ProbeStub(
            {ENV_PROXY: (200, '{}'), None: (200, '{}')},
            delay={ENV_PROXY: 0.2},
        ),
    )
    env = {
        **_env(),
        'HTTPS_PROXY': ENV_PROXY,
        'all_proxy': ENV_PROXY,
    }
    payload = launch_settings()
    decision = await apply_model_path(env, 't1', payload)
    assert decision is not None and decision.proxy is None
    assert env['HTTPS_PROXY'] == ENV_PROXY
    assert env['all_proxy'] == ENV_PROXY
    assert 'model.example' in env['NO_PROXY']
    assert 'model.example' in payload['env']['NO_PROXY']
    # never an empty-string proxy value
    assert '' not in payload['env'].values()


async def test_landing_direct_outranks_a_user_settings_proxy(
    clean_env, monkeypatch, tmp_path
):
    # The default profile keeps the user settings file; a slower proxy
    # there is beaten by the launch file's per-host NO_PROXY.
    settings_dir = tmp_path / 'cfg'
    settings_dir.mkdir()
    settings_proxy = _dead_url()
    settings_file = settings_dir / 'settings.json'
    settings_file.write_text(
        json.dumps({'env': {'HTTPS_PROXY': settings_proxy}}),
        encoding='utf-8',
    )
    _install(
        monkeypatch,
        ProbeStub(
            {settings_proxy: (200, '{}'), None: (200, '{}')},
            delay={settings_proxy: 0.2},
        ),
    )
    env = {**_env(), 'CLAUDE_CONFIG_DIR': str(settings_dir)}
    payload = launch_settings()
    decision = await apply_model_path(env, 't1', payload)
    assert decision.proxy is None
    assert 'model.example' in payload['env']['NO_PROXY']
    # the user's own file is never edited
    assert 'NO_PROXY' not in settings_file.read_text(encoding='utf-8')


async def test_landing_proxy_writes_every_var(clean_env, monkeypatch):
    # Row 1/6: a proxy is chosen (here the OS proxy) — every proxy var
    # in env and launch settings names it, and NO_PROXY loses the
    # entries that would bypass it.
    _os_proxy_on(monkeypatch)
    _install(monkeypatch, ProbeStub({OS_PROXY: (401, '{}'), None: (403, '{}')}))
    env = {**_env(), 'NO_PROXY': '*,model.example'}
    payload = launch_settings()
    decision = await apply_model_path(env, 't1', payload)
    assert decision.proxy == OS_PROXY
    for key in model_path.PROXY_KEYS:
        assert env[key] == OS_PROXY
        assert payload['env'][key] == OS_PROXY
    assert '*' not in env['NO_PROXY']
    assert 'model.example' not in env['NO_PROXY']


async def test_landing_no_answer_keeps_today_strip_rule(clean_env, monkeypatch):
    # Row 11: nothing answered — a proxy whose port refuses is still
    # stripped (ALL_PROXY now too) and blanked in the launch settings.
    dead = _dead_url()
    _install(monkeypatch, ProbeStub({dead: (None, ''), None: (None, '')}))
    env = {**_env(), 'HTTPS_PROXY': dead, 'ALL_PROXY': dead}
    payload = launch_settings()
    decision = await apply_model_path(env, 't1', payload)
    assert decision is not None and not decision.usable
    for key in model_path.PROXY_KEYS:
        assert key not in env
        assert payload['env'][key] == ''


async def test_landing_notice_never_carries_credentials(clean_env, monkeypatch):
    # The dead-proxy notice is the only one a task gets.
    port = _dead_url().rsplit(':', 1)[1]
    secret = f'http://alice:s3cret@127.0.0.1:{port}/?token=abc'
    _install(monkeypatch, ProbeStub({secret: (None, ''), None: (None, '')}))
    calls: list[tuple[str, str]] = []

    async def notify(role: str, text: str) -> None:
        calls.append((role, text))

    await apply_model_path(
        {**_env(), 'HTTPS_PROXY': secret}, 't1', launch_settings(), notify
    )
    assert calls and calls[0][0] == 'system'
    text = calls[0][1]
    for leaked in ('alice', 's3cret', 'token', 'abc'):
        assert leaked not in text


@pytest.mark.parametrize(
    ('os_answer', 'direct_answer', 'chosen'),
    [
        # Live-verified: direct gets the region-block 403, the OS proxy
        # answers — the path changes, and it works.
        ((401, '{}'), (403, '{}'), OS_PROXY),
        # Same answer on both, direct faster.
        ((404, ''), (404, ''), None),
    ],
)
async def test_landing_a_working_path_is_silent(
    clean_env, monkeypatch, os_answer, direct_answer, chosen
):
    # A connection that works is nothing for the user to act on: the
    # path decision is logged, never posted into the conversation.
    _os_proxy_on(monkeypatch)
    _install(
        monkeypatch,
        ProbeStub(
            {OS_PROXY: os_answer, None: direct_answer},
            delay={OS_PROXY: 0.2} if chosen is None else {},
        ),
    )
    calls: list[tuple[str, str]] = []

    async def notify(role: str, text: str) -> None:
        calls.append((role, text))

    decision = await apply_model_path(_env(), 't1', launch_settings(), notify)
    assert decision.proxy == chosen
    assert calls == []


async def test_landing_direct_403_with_a_dead_proxy_tells(
    clean_env, monkeypatch
):
    # Direct is refused and the proxy that would carry it is off.
    dead = _dead_url()
    _install(monkeypatch, ProbeStub({dead: (None, ''), None: (403, '{}')}))
    calls: list[tuple[str, str]] = []

    async def notify(role: str, text: str) -> None:
        calls.append((role, text))

    env = {**_env(), 'HTTPS_PROXY': dead}
    await apply_model_path(env, 't1', launch_settings(), notify)
    assert 'HTTPS_PROXY' not in env
    assert calls and dead in calls[0][1]


async def test_landing_direct_keeps_a_running_proxy_that_did_not_answer(
    clean_env, monkeypatch
):
    # Nothing for the model host, but the proxy's port is open.
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        running = f'http://127.0.0.1:{listener.getsockname()[1]}'
        _install(
            monkeypatch,
            ProbeStub({running: (None, ''), None: (403, '{}')}),
        )
        calls: list[tuple[str, str]] = []

        async def notify(role: str, text: str) -> None:
            calls.append((role, text))

        env = {**_env(), 'HTTPS_PROXY': running}
        await apply_model_path(env, 't1', launch_settings(), notify)
    assert env['HTTPS_PROXY'] == running
    assert calls == []


def test_key_check_without_proxy_does_not_answer_for_a_launch(
    clean_env, monkeypatch
):
    # A Settings key check probes the form env (no proxy); the launch
    # that follows has one and must decide again.
    _install(
        monkeypatch,
        ProbeStub({ENV_PROXY: (200, '{}'), None: (403, '{}')}),
    )
    assert decide_model_path(BASE, _env(), direct_first=True).proxy is None
    launch = {**_env(), 'HTTPS_PROXY': ENV_PROXY}
    decision = decide_model_path(BASE, launch, direct_first=True)
    assert decision.proxy == ENV_PROXY


def test_proxy_keys_include_all_proxy():
    # The S3 bug: ALL_PROXY/all_proxy must be part of every strip and
    # every lookup.
    assert 'all_proxy' in model_path.PROXY_KEYS
    assert 'ALL_PROXY' in model_path.PROXY_KEYS


async def test_off_switch_validation_still_probes_direct(
    clean_env, monkeypatch
):
    # S4 of the A/B matrix: with the decision switched off (or a socks
    # proxy trusted unprobed) the key check still needs an answer — it
    # makes today's single request over the env as it stands, instead
    # of reporting "unreachable" for a key it never asked about.
    import http.server  # noqa: PLC0415 — local to this test
    import threading  # noqa: PLC0415

    import app.ai.profile_validation as pv  # noqa: PLC0415

    class KeyCheck(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = b'{"error":{"message":"invalid x-api-key"}}'
            self.send_response(401)
            self.send_header('content-type', 'application/json')
            self.send_header('content-length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), KeyCheck)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{srv.server_address[1]}'
    try:
        env = {**_env(), 'ANTHROPIC_BASE_URL': base, 'VIBE_SELLER_PROXY': 'off'}
        result = await pv.verify_key_via_models(base, env)
    finally:
        srv.shutdown()
    assert result.code == 'auth'  # today's verdict, not 'unreachable'
    assert 'invalid x-api-key' in result.error
