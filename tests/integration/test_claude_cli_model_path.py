"""The REAL Claude Code CLI over the model-path landing, as the app
composes it.

A fake Anthropic endpoint (stdlib HTTP server) records every request;
a tiny local forward proxy marks the requests it carries. No model
credits are spent. The two pins:

- the S3 bug: a launch with a dead exported proxy (``ALL_PROXY``
  included) still reaches the endpoint once the landing has run —
  on main, ``drop_dead_proxy`` stripped only the four classic keys and
  a dead ``ALL_PROXY`` killed every model call (evidence:
  repro-cause.txt, V2/V3);
- a proxy that answers better than direct is LANDED: the CLI's model
  call arrives through it.
"""

import http.server
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import urllib.request

import pytest

from app.ai import model_path
from app.ai.agent_proxy import apply_model_path, launch_settings
from app.ai.claude_backend_utils import resolve_claude_binary
from app.ai.claude_isolation import isolation_settings

# The conftest stubs the probe for every test; this file runs the real
# one against its own local servers (captured before any stub applies).
REAL_PROBE = model_path._probe_one

pytestmark = [
    pytest.mark.skipif(
        resolve_claude_binary() in ('claude',) and not shutil.which('claude'),
        reason='Claude Code CLI not installed',
    ),
    pytest.mark.skipif(sys.platform == 'win32', reason='POSIX HOME layout'),
]


class Endpoint(http.server.BaseHTTPRequestHandler):
    """Answers 403 unless the request came through the forward proxy
    (which adds ``X-Via-Proxy``) — a region block, generically. Only
    when the server's ``gate_via_proxy`` is set (the proxy-choice
    test); otherwise every request is served."""

    def log_message(self, *a):
        pass

    def _send(self, body: bytes, ctype: str, status: int = 200):
        self.send_response(status)
        self.send_header('content-type', ctype)
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _via_proxy(self) -> bool:
        return self.headers.get('X-Via-Proxy') == '1'

    def _gated(self) -> bool:
        return bool(getattr(self.server, 'gate_via_proxy', False)) and (
            not self._via_proxy()
        )

    def do_GET(self):
        self.server.requests.append({
            'path': self.path,
            'via': self._via_proxy(),
        })
        if self._gated():
            self._send(
                b'{"type":"error","error":{"type":"forbidden",'
                b'"message":"Request not allowed"}}',
                'application/json',
                403,
            )
            return
        self._send(b'{"data":[]}', 'application/json')

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('content-length') or 0))
        try:
            body = json.loads(raw)
        except ValueError:
            body = {}
        self.server.requests.append({
            'path': self.path,
            'via': self._via_proxy(),
            'body': body,
        })
        if self._gated():
            self._send(
                b'{"error":{"message":"Request not allowed"}}',
                'application/json',
                403,
            )
            return
        msg = {
            'id': 'msg_fake',
            'type': 'message',
            'role': 'assistant',
            'model': body.get('model', 'fake'),
            'content': [],
            'stop_reason': None,
            'stop_sequence': None,
            'usage': {'input_tokens': 1, 'output_tokens': 1},
        }
        if not body.get('stream'):
            msg['content'] = [{'type': 'text', 'text': 'OK'}]
            msg['stop_reason'] = 'end_turn'
            self._send(json.dumps(msg).encode(), 'application/json')
            return
        events = [
            {'type': 'message_start', 'message': msg},
            {
                'type': 'content_block_start',
                'index': 0,
                'content_block': {'type': 'text', 'text': ''},
            },
            {
                'type': 'content_block_delta',
                'index': 0,
                'delta': {'type': 'text_delta', 'text': 'OK'},
            },
            {'type': 'content_block_stop', 'index': 0},
            {
                'type': 'message_delta',
                'delta': {'stop_reason': 'end_turn', 'stop_sequence': None},
                'usage': {'output_tokens': 1},
            },
            {'type': 'message_stop'},
        ]
        sse = ''.join(
            f'event: {e["type"]}\ndata: {json.dumps(e)}\n\n' for e in events
        )
        self._send(sse.encode(), 'text/event-stream')


class ForwardProxy(http.server.BaseHTTPRequestHandler):
    """A minimal http forward proxy: absolute-URI GET/POST, marked."""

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
        ):
            if self.headers.get(key):
                request.add_header(key, self.headers[key])
        request.add_header('X-Via-Proxy', '1')
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                body = resp.read()
                self.send_response(resp.status)
                for key, value in resp.getheaders():
                    if key.lower() not in ('transfer-encoding',):
                        self.send_header(key, value)
                self.send_header('content-length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        except urllib.error.HTTPError as e:
            body = e.read()
            self.send_response(e.code)
            self.send_header(
                'content-type', e.headers.get('content-type', 'text/plain')
            )
            self.send_header('content-length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def do_GET(self):
        self._forward('GET')

    def do_POST(self):
        self._forward('POST')


def _serve(handler, **attrs):
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    for key, value in attrs.items():
        setattr(srv, key, value)
    srv.requests = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def endpoint():
    srv = _serve(Endpoint)
    yield srv
    srv.shutdown()


@pytest.fixture
def proxy():
    srv = _serve(ForwardProxy)
    yield srv
    srv.shutdown()


def _url(srv) -> str:
    return f'http://127.0.0.1:{srv.server_address[1]}'


def _dead_url() -> str:
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    url = f'http://127.0.0.1:{s.getsockname()[1]}'
    s.close()
    return url


def _base_env(home: Path, base_url: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(('ANTHROPIC_', 'CLAUDE'))
        and k.lower() not in ('http_proxy', 'https_proxy', 'all_proxy')
    }
    env.update({
        'HOME': str(home),
        'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1',
        'DISABLE_AUTOUPDATER': '1',
        'CLAUDE_CODE_DISABLE_AUTO_MEMORY': '1',
        'CLAUDE_CODE_TASK_LIST_ID': 'modelpath',
        'ANTHROPIC_BASE_URL': base_url,
        'ANTHROPIC_AUTH_TOKEN': 'test-token',
        'ANTHROPIC_MODEL': 'test-model',
    })
    return env


def _workspace(root: Path) -> Path:
    home = root / 'home'
    task = home / '.vibe-seller' / 'tasks' / 'task-1'
    task.mkdir(parents=True)
    subprocess.run(['git', 'init', '-q', str(task)], check=True)
    return task


def _run_cli(task: Path, env: dict, settings: dict) -> None:
    settings_file = task / '.model-path-settings.json'
    settings_file.write_text(json.dumps(settings), encoding='utf-8')
    cmd = [
        resolve_claude_binary(),
        '-p',
        'Reply OK',
        '--settings',
        str(settings_file),
        '--setting-sources',
        'project,local',
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(task),
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
        encoding='utf-8',
    )
    assert proc.returncode == 0, proc.stderr[-2000:]


def _messages(srv) -> list[dict]:
    return [r for r in srv.requests if r['path'].startswith('/v1/messages')]


async def test_dead_exported_proxy_with_all_proxy_still_reaches(
    endpoint, tmp_path, monkeypatch
):
    # S3: dead exported proxy INCLUDING ALL_PROXY. The decision probes
    # (dead proxy: no answer; direct: the local endpoint answers) and
    # lands direct — every proxy var stripped, the model host in
    # NO_PROXY. The real CLI must reach the endpoint.
    monkeypatch.setattr(model_path, '_probe_one', REAL_PROBE)
    monkeypatch.setattr(model_path.system_proxy, 'os_proxy', lambda: None)
    model_path._decision_cache.clear()
    dead = _dead_url()
    task = _workspace(tmp_path)
    env = {
        **_base_env(tmp_path / 'home', _url(endpoint)),
        'HTTPS_PROXY': dead,
        'https_proxy': dead,
        'ALL_PROXY': dead,
        'all_proxy': dead,
    }
    settings = {
        **launch_settings(),
        **isolation_settings(task.parent, env),
    }
    decision = await apply_model_path(env, 't1', settings)
    assert decision is not None and decision.proxy is None
    assert 'ALL_PROXY' not in env and 'all_proxy' not in env
    _run_cli(task, env, settings)
    assert _messages(endpoint), 'the model call must arrive'


async def test_better_proxy_is_landed_and_used(
    endpoint, proxy, tmp_path, monkeypatch
):
    # The endpoint answers 403 direct and 200 through the forward
    # proxy: the decision lands the proxy, and the real CLI's model
    # call arrives THROUGH it.
    monkeypatch.setattr(model_path, '_probe_one', REAL_PROBE)
    monkeypatch.setattr(model_path.system_proxy, 'os_proxy', lambda: None)
    model_path._decision_cache.clear()
    endpoint.gate_via_proxy = True
    task = _workspace(tmp_path)
    proxy_url = _url(proxy)
    env = {
        **_base_env(tmp_path / 'home', _url(endpoint)),
        'HTTPS_PROXY': proxy_url,
    }
    settings = {
        **launch_settings(),
        **isolation_settings(task.parent, env),
    }
    decision = await apply_model_path(env, 't1', settings)
    assert decision.proxy == proxy_url
    _run_cli(task, env, settings)
    sent = _messages(endpoint)
    assert sent and all(r['via'] for r in sent), (
        'the model call must go through the chosen proxy'
    )
