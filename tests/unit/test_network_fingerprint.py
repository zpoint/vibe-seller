"""A proxy switched off (or on) while the server runs is re-decided on
the next use — no waiting out any cache window.

Both caches key on ``system_proxy.network_fingerprint()`` (the
effective proxy setting AND whether it answers, liveness cached ~10 s).
This is the CI story with local fakes only: a KILLABLE forward proxy,
a gated model endpoint (200 through the proxy, 500 direct — a
deterministic ranking) and two gated PyPI indexes (each fast on one
path and slow on the other). Kill the proxy ⇒ the very next
model-path decision and package-source ranking go direct; restart it ⇒
both switch back. No real network, no real keys, no real CLI.
"""

import http.server
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest

from app import download_sources as ds, system_proxy
from app.ai import model_path
from app.ai.model_path import decide_model_path
from tests.fake_pypi_index import build_wheel

pytestmark = pytest.mark.unit

# The conftest stubs the model-path probe and getproxies for every
# test; this file runs the real ones against its own local servers
# (captured before any stub applies).
REAL_PROBE = model_path._probe_one
REAL_GETPROXIES = urllib.request.getproxies

_WHEEL_NAME, _WHEEL_BYTES = build_wheel('pip', '99.0', pad=128 * 1024)
_PIP_PAGE = (
    '<html><body>'
    f'<a href="/files/{_WHEEL_NAME}">{_WHEEL_NAME}</a>'
    '</body></html>'
).encode()


def _serve(handler, port: int = 0):
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', port), handler)
    srv.requests = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _url(srv) -> str:
    return f'http://127.0.0.1:{srv.server_address[1]}'


class _Via:
    def _via_proxy(self) -> bool:
        return self.headers.get('X-Via-Proxy') == '1'

    def _send(self, body: bytes, status: int = 200):
        self.send_response(status)
        self.send_header('content-type', 'application/octet-stream')
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ModelEndpoint(_Via, http.server.BaseHTTPRequestHandler):
    """200 through the proxy (class 0), 500 direct (class 3, still
    usable) — the ranking flips with the proxy, no timing involved."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.server.requests.append(self.path)
        if self._via_proxy():
            self._send(b'{"data":[]}')
        else:
            self._send(b'{"error":"direct is rate limited"}', 500)


class GatedIndex(_Via, http.server.BaseHTTPRequestHandler):
    """A PyPI index that is fast on one path and slow on the other:
    ``slow_direct`` sleeps when the request did not come through the
    proxy, else it sleeps when it did."""

    slow_direct = True

    def log_message(self, *a):
        pass

    def do_GET(self):
        via = self._via_proxy()
        if via != self.slow_direct:
            time.sleep(1.2)
        self.server.requests.append(self.path)
        if self.path.rstrip('/').endswith('/pip'):
            self._send(_PIP_PAGE)
        else:
            self._send(_WHEEL_BYTES)


class SlowViaProxyIndex(GatedIndex):
    slow_direct = False


# The proxy runs IN this process, where the test's env proxy vars
# point at it: its own outbound requests must go direct or they loop.
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ForwardProxy(http.server.BaseHTTPRequestHandler):
    """A minimal http forward proxy that marks what it carries."""

    def log_message(self, *a):
        pass

    def _forward(self, method: str):
        length = int(self.headers.get('content-length') or 0)
        data = self.rfile.read(length) if length else None
        request = urllib.request.Request(self.path, data=data, method=method)
        for key in (
            'content-type',
            'anthropic-version',
            'authorization',
            'x-api-key',
            'accept',
            'range',
            'user-agent',
        ):
            if self.headers.get(key):
                request.add_header(key, self.headers[key])
        request.add_header('X-Via-Proxy', '1')
        try:
            with _DIRECT_OPENER.open(request, timeout=10) as resp:
                body = resp.read()
                status, headers = resp.status, resp.getheaders()
        except urllib.error.HTTPError as e:
            body, status, headers = e.read(), e.code, e.headers.items()
        self.send_response(status)
        for key, value in headers:
            if key.lower() != 'transfer-encoding':
                self.send_header(key, value)
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._forward('GET')


class KillableProxy:
    """A forward proxy that stops and restarts ON THE SAME PORT, the
    way a user's proxy process dies and comes back."""

    def __init__(self):
        s = socket.socket()
        s.bind(('127.0.0.1', 0))
        self.port = s.getsockname()[1]
        s.close()
        self._server: http.server.ThreadingHTTPServer | None = None
        self.start()

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.port}'

    def start(self):
        self._server = _serve(ForwardProxy, port=self.port)

    def stop(self):
        self._server.shutdown()
        self._server.server_close()
        self._server = None


def _expire_liveness():
    """The fingerprint's ~10 s liveness window has passed."""
    system_proxy._alive_cache.clear()


def _env(base_url: str, proxy_url: str) -> dict[str, str]:
    return {
        'ANTHROPIC_BASE_URL': base_url,
        'ANTHROPIC_AUTH_TOKEN': 'token',
        'PATH': '/bin',
        'https_proxy': proxy_url,
        'HTTPS_PROXY': proxy_url,
    }


@pytest.fixture
def clean_net(monkeypatch, tmp_path):
    monkeypatch.delenv('VIBE_SELLER_MIRROR', raising=False)
    monkeypatch.delenv('VIBE_SELLER_PROXY', raising=False)
    monkeypatch.setattr(system_proxy, 'os_proxy', lambda: None)
    for var in system_proxy.PROXY_VARS + ('NO_PROXY', 'no_proxy'):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.delenv('CLAUDE_CONFIG_DIR', raising=False)
    ds._ranked.clear()
    system_proxy._reach_cache.clear()
    system_proxy._alive_cache.clear()
    model_path._decision_cache.clear()
    monkeypatch.setattr(model_path, '_probe_one', REAL_PROBE)
    monkeypatch.setattr(
        system_proxy.urllib.request, 'getproxies', REAL_GETPROXIES
    )
    return monkeypatch


def test_killing_the_exported_proxy_re_decides_the_next_use(clean_net):
    endpoint = _serve(ModelEndpoint)
    proxy_index = _serve(GatedIndex)  # fast via the proxy, slow direct
    direct_index = _serve(SlowViaProxyIndex)  # the other way round
    proxy = KillableProxy()
    clean_net.setenv(
        'VIBE_PYPI_INDEXES',
        f'{_url(proxy_index)}/simple/,{_url(direct_index)}/simple/',
    )
    env = _env(_url(endpoint), proxy.url)
    # The package-source layer reads the exported proxy from the
    # process env (the model-path decision from the launch env dict);
    # the fakes are http, so both schemes must name it.
    for var in ('http_proxy', 'HTTP_PROXY', 'https_proxy', 'HTTPS_PROXY'):
        clean_net.setenv(var, proxy.url)

    # Proxy alive: the model path and the package source both go
    # through it.
    alive = decide_model_path(_url(endpoint), env)
    assert alive.proxy == proxy.url
    assert alive.status == 200
    assert ds.pypi_indexes()[0] == f'{_url(proxy_index)}/simple/'

    # The proxy dies. The very next decision re-ranks — no cache window
    # is waited out (the decision cache alone would hold for minutes).
    proxy.stop()
    _expire_liveness()
    dead = decide_model_path(_url(endpoint), env)
    assert dead.proxy is None  # direct: the dead proxy is passed over
    assert dead.usable
    assert ds.pypi_indexes()[0] == f'{_url(direct_index)}/simple/'

    # It comes back: both switch to it again.
    proxy.start()
    _expire_liveness()
    back = decide_model_path(_url(endpoint), env)
    assert back.proxy == proxy.url
    assert ds.pypi_indexes()[0] == f'{_url(proxy_index)}/simple/'


def test_the_fingerprint_itself(clean_net):
    clean_net.setattr(system_proxy, '_env_proxy', lambda: 'http://p:7890')
    clean_net.setattr(system_proxy, '_system_proxy', lambda: None)
    clean_net.setattr(system_proxy, '_answers_tcp', lambda url: True)
    assert system_proxy.network_fingerprint() == 'http://p:7890:up'
    clean_net.setattr(system_proxy, '_answers_tcp', lambda url: False)
    _expire_liveness()
    assert system_proxy.network_fingerprint() == 'http://p:7890:down'
    clean_net.setattr(system_proxy, '_env_proxy', lambda: None)
    assert system_proxy.network_fingerprint() == 'direct'


def test_the_liveness_answer_is_cached_about_ten_seconds(clean_net):
    calls = []
    clean_net.setattr(
        system_proxy,
        '_answers_tcp',
        lambda url: calls.append(url) or True,
    )
    clean_net.setenv('HTTPS_PROXY', 'http://127.0.0.1:7890')
    system_proxy.network_fingerprint()
    system_proxy.network_fingerprint()
    assert len(calls) == 1  # the second ask hit the cache
