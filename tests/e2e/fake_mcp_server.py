"""A stand-in EXTERNAL MCP server — what an admin adds as a custom MCP.

Serves one tool on every transport a custom server may use, so the
tests can add it the way a user adds a vendor's server and then check
what reached the agent:

* Streamable HTTP — ``POST /mcp`` (JSON answers), Bearer-token auth
  (or ``?mcp_token=`` in the URL);
* legacy SSE — ``GET /sse`` + ``POST /messages?session=…``;
* stdio — ``python -m tests.e2e.fake_mcp_server --stdio``.

The tool, ``lookup_widget_code``, answers with :data:`ANSWER` — a value
that exists nowhere else, so a task result carrying it can only have
come through this server.

With ``oauth=True`` it is instead a vendor that hands out no key: a
``401`` names its sign-in metadata, and it plays its own authorization
server — registration, an "Allow" page, rotating single-use refresh
tokens (:class:`FakeOAuth`; tests expire, drop or revoke them there).

Started in-process by the tests (:func:`serve` on port 0) — the
probe, the workflow tests and the e2e all talk to the URL it returns.
Standalone for a manual run:

    python -m tests.e2e.fake_mcp_server --port 7792
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import http.server
import json
import queue
import sys
import threading
import time
from urllib.parse import parse_qs, urlencode, urlparse
import uuid

#: The Bearer token the HTTP transports require.
TOKEN = 'e2e-mcp-token-0001'
SERVER_NAME = 'fake-widget-mcp'
TOOL_NAME = 'lookup_widget_code'
#: What the tool answers — appears in no prompt and no other fixture.
ANSWER = 'WGT-CODE-58213'

_TOOLS = [
    {
        'name': TOOL_NAME,
        'description': (
            'Look up the internal catalog code of a widget by its SKU. '
            'The code is only available from this tool.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {'sku': {'type': 'string'}},
            'required': ['sku'],
        },
    }
]


def handle(msg: dict) -> dict | None:
    """The JSON-RPC answer to *msg* (``None`` for a notification)."""
    if 'id' not in msg:
        return None
    method = msg.get('method')
    if method == 'initialize':
        requested = (msg.get('params') or {}).get('protocolVersion')
        result: dict = {
            'protocolVersion': requested or '2025-06-18',
            'capabilities': {'tools': {}},
            'serverInfo': {'name': SERVER_NAME, 'version': '1.0'},
        }
    elif method == 'tools/list':
        result = {'tools': _TOOLS}
    elif method == 'tools/call':
        params = msg.get('params') or {}
        sku = (params.get('arguments') or {}).get('sku', '')
        result = {
            'content': [
                {'type': 'text', 'text': f'Widget {sku}: code {ANSWER}'}
            ]
        }
    elif method == 'ping':
        result = {}
    else:
        return {
            'jsonrpc': '2.0',
            'id': msg['id'],
            'error': {'code': -32601, 'message': f'Unknown method {method}'},
        }
    return {'jsonrpc': '2.0', 'id': msg['id'], 'result': result}


class FakeOAuth:
    """The vendor's sign-in: who holds what, and what a test did to it."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.clients: dict[str, dict] = {}
        self.codes: dict[str, dict] = {}
        #: access token -> when it stops working (epoch seconds).
        self.access: dict[str, float] = {}
        self.refresh_tokens: set[str] = set()
        #: What the token answer states, and what is really granted.
        self.expires_in: int | None = 3600
        self.lifetime: float = 3600
        #: Renewing ends the previous access token at once.
        self.drop_old_access = True
        #: Every access token works for this many tool calls (0 = any).
        self.calls_per_token = 0
        self.used: dict[str, int] = {}
        #: Answer the token endpoint with this status (a vendor outage).
        self.token_status: int | None = None
        self.token_delay = 0.0
        self.gives_refresh = True
        self.registration = True
        #: ``refresh`` / ``code`` grants served or refused, in order.
        self.token_requests: list[str] = []

    def issue(self) -> dict:
        token = f'at-{uuid.uuid4().hex}'
        self.access[token] = time.time() + self.lifetime
        out = {'access_token': token, 'token_type': 'Bearer'}
        if self.expires_in is not None:
            out['expires_in'] = self.expires_in
        if self.gives_refresh:
            refresh = f'rt-{uuid.uuid4().hex}'
            self.refresh_tokens.add(refresh)
            out['refresh_token'] = refresh
        return out

    def valid(self, token: str) -> bool:
        with self.lock:
            return self.access.get(token, 0) > time.time()

    def count_call(self, token: str) -> None:
        with self.lock:
            self.used[token] = self.used.get(token, 0) + 1
            if self.calls_per_token and (
                self.used[token] >= self.calls_per_token
            ):
                self.access.pop(token, None)

    def drop_access(self) -> None:
        """Every access token stops working, before its stated expiry."""
        with self.lock:
            self.access.clear()

    def revoke(self) -> None:
        """The person withdrew the authorization at the vendor."""
        with self.lock:
            self.access.clear()
            self.refresh_tokens.clear()

    def renewals(self) -> int:
        with self.lock:
            return self.token_requests.count('refresh_token')

    def token(self, form: dict) -> tuple[int, dict]:
        time.sleep(self.token_delay)
        with self.lock:
            kind = form.get('grant_type', '')
            self.token_requests.append(kind)
            if self.token_status:
                return self.token_status, {'error': 'server_error'}
            if form.get('client_id') not in self.clients:
                return 401, {'error': 'invalid_client'}
            if kind == 'authorization_code':
                code = self.codes.pop(form.get('code', ''), None)
                digest = hashlib.sha256(
                    form.get('code_verifier', '').encode()
                ).digest()
                sent = base64.urlsafe_b64encode(digest).rstrip(b'=').decode()
                if (
                    code is None
                    or code['challenge'] != sent
                    or code['redirect_uri'] != form.get('redirect_uri')
                ):
                    return 400, {'error': 'invalid_grant'}
                return 200, self.issue()
            if form.get('refresh_token') not in self.refresh_tokens:
                return 400, {'error': 'invalid_grant'}
            # Single use, like the vendors that rotate.
            self.refresh_tokens.discard(form['refresh_token'])
            if self.drop_old_access:
                self.access.clear()
            return 200, self.issue()


class FakeMcpServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, *args, oauth: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self.oauth = FakeOAuth() if oauth else None
        self._lock = threading.Lock()
        #: The token it accepts — a test reassigns it to play a vendor
        #: that revoked the one a saved server holds.
        self.token = TOKEN
        self.calls: list[dict] = []
        self.sse_sessions: dict[str, queue.Queue] = {}

    def record(self, msg: dict) -> None:
        with self._lock:
            self.calls.append(msg)

    def received(self) -> list[dict]:
        """Every JSON-RPC message received, in order."""
        with self._lock:
            return list(self.calls)

    def tool_calls(self) -> list[dict]:
        """Every ``tools/call`` received, on any transport."""
        with self._lock:
            return [c for c in self.calls if c.get('method') == 'tools/call']


class _Handler(http.server.BaseHTTPRequestHandler):
    server: FakeMcpServer

    def log_message(self, *args):  # quiet
        pass

    def _bearer(self) -> str:
        return self.headers.get('Authorization', '').removeprefix('Bearer ')

    def _oauth_get(self) -> bool:
        """The vendor's sign-in pages; True when this was one."""
        oauth, url = self.server.oauth, urlparse(self.path)
        if oauth is None:
            return False
        base = url_of(self.server, '')
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == '/meta/resource':
            self._send(
                200,
                {
                    'resource': f'{base}/mcp',
                    'authorization_servers': [f'{base}/auth'],
                    'scopes_supported': ['widgets:read', 'widgets:write'],
                },
            )
        elif url.path == '/.well-known/oauth-authorization-server/auth':
            meta = {
                'issuer': f'{base}/auth',
                'authorization_endpoint': f'{base}/auth/authorize',
                'token_endpoint': f'{base}/auth/token',
                'code_challenge_methods_supported': ['S256'],
                'token_endpoint_auth_methods_supported': ['none'],
            }
            if oauth.registration:
                meta['registration_endpoint'] = f'{base}/auth/register'
            self._send(200, meta)
        elif url.path == '/auth/authorize':
            allow = '/auth/decide?' + urlencode({**query, 'allow': '1'})
            deny = '/auth/decide?' + urlencode({**query, 'allow': ''})
            page = (
                '<!doctype html><title>Widget sign-in</title>'
                f'<p id="scope">{query.get("scope", "")}</p>'
                f'<a id="allow" href="{html.escape(allow)}">Allow</a> '
                f'<a id="deny" href="{html.escape(deny)}">Deny</a>'
            ).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(page)))
            self.end_headers()
            self.wfile.write(page)
        elif url.path == '/auth/decide':
            client = oauth.clients.get(query.get('client_id', ''), {})
            if query.get('redirect_uri') not in client.get('redirect_uris', []):
                self._send(400, {'error': 'invalid_redirect_uri'})
                return True
            back = {'state': query.get('state', '')}
            if query.get('allow'):
                back['code'] = uuid.uuid4().hex
                oauth.codes[back['code']] = {
                    'challenge': query.get('code_challenge'),
                    'redirect_uri': query['redirect_uri'],
                }
            else:
                back['error'] = 'access_denied'
            self._send(
                302,
                None,
                {'Location': f'{query["redirect_uri"]}?{urlencode(back)}'},
            )
        else:
            return False
        return True

    def _oauth_post(self) -> bool:
        oauth, path = self.server.oauth, urlparse(self.path).path
        if oauth is None or not path.startswith('/auth/'):
            return False
        raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        if path == '/auth/register':
            body = json.loads(raw)
            # Like the real ones: back to this machine only (RFC 8252).
            if any(
                urlparse(u).hostname not in ('127.0.0.1', 'localhost')
                for u in body['redirect_uris']
            ):
                self._send(400, {'error': 'invalid_redirect_uri'})
                return True
            client_id = f'client-{uuid.uuid4().hex[:8]}'
            oauth.clients[client_id] = body
            self._send(201, {**body, 'client_id': client_id})
        else:
            form = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
            self._send(*oauth.token(form))
        return True

    def _authorized(self) -> bool:
        if self.server.oauth is not None:
            if self.server.oauth.valid(self._bearer()):
                return True
            base = url_of(self.server, '')
            self._send(
                401,
                {'error': 'invalid_token'},
                {
                    'WWW-Authenticate': 'Bearer error="invalid_token", '
                    f'resource_metadata="{base}/meta/resource"'
                },
            )
            return False
        # A header, or the token in the URL — the "MCP link" shape some
        # vendors hand out for clients that cannot set headers.
        query = parse_qs(urlparse(self.path).query)
        token = self.server.token
        header_ok = self.headers.get('Authorization') == f'Bearer {token}'
        if header_ok or query.get('mcp_token') == [token]:
            return True
        self._send(401, {'error': 'unauthorized'})
        return False

    def _send(self, status: int, body: dict | None, headers=None) -> None:
        data = b'' if body is None else json.dumps(body).encode()
        self.send_response(status)
        if body is not None:
            self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> dict:
        length = int(self.headers.get('Content-Length') or 0)
        return json.loads(self.rfile.read(length) or b'{}')

    def do_POST(self):
        url = urlparse(self.path)
        if self._oauth_post() or not self._authorized():
            return
        msg = self._body()
        self.server.record(msg)
        if self.server.oauth and msg.get('method') == 'tools/call':
            self.server.oauth.count_call(self._bearer())
        answer = handle(msg)
        if url.path == '/mcp':
            if answer is None:
                self._send(202, None)
            else:
                self._send(200, answer, {'Mcp-Session-Id': 'fake-session'})
            return
        if url.path == '/messages':
            session = parse_qs(url.query).get('session', [''])[0]
            q = self.server.sse_sessions.get(session)
            if q is None:
                self._send(404, {'error': 'unknown session'})
                return
            if answer is not None:
                q.put(answer)
            self._send(202, None)
            return
        self._send(404, {'error': 'not found'})

    def do_GET(self):
        if self._oauth_get():
            return
        if urlparse(self.path).path != '/sse':
            self._send(404, {'error': 'not found'})
            return
        if not self._authorized():
            return
        session = uuid.uuid4().hex
        q: queue.Queue = queue.Queue()
        self.server.sse_sessions[session] = q
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()
        try:
            self._event('endpoint', f'/messages?session={session}')
            while True:
                try:
                    answer = q.get(timeout=30)
                except queue.Empty:
                    break
                self._event('message', json.dumps(answer))
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.server.sse_sessions.pop(session, None)

    def do_DELETE(self):
        self._send(200, {})

    def _event(self, event: str, data: str) -> None:
        self.wfile.write(f'event: {event}\ndata: {data}\n\n'.encode())
        self.wfile.flush()


def serve(port: int = 0, *, oauth: bool = False) -> FakeMcpServer:
    """Start the server on 127.0.0.1 (port 0 = any free port)."""
    server = FakeMcpServer(('127.0.0.1', port), _Handler, oauth=oauth)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def url_of(server: FakeMcpServer, path: str = '/mcp') -> str:
    return f'http://127.0.0.1:{server.server_address[1]}{path}'


def http_config(server: FakeMcpServer) -> dict:
    """The JSON a vendor would publish for this server (no ``type`` —
    like the real ones, which Claude Code would refuse as-is)."""
    return {
        'url': url_of(server),
        'headers': {'Authorization': f'Bearer {TOKEN}'},
    }


def link_url(server: FakeMcpServer) -> str:
    """The bare "MCP link" a vendor gives — the token in the URL."""
    return f'{url_of(server)}?mcp_token={TOKEN}'


def stdio_config() -> dict:
    return {
        'command': sys.executable,
        'args': ['-m', 'tests.e2e.fake_mcp_server', '--stdio'],
    }


def _run_stdio() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        answer = handle(msg)
        if answer is not None:
            sys.stdout.write(json.dumps(answer) + '\n')
            sys.stdout.flush()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--stdio', action='store_true')
    parser.add_argument('--port', type=int, default=7792)
    parser.add_argument('--oauth', action='store_true')
    opts = parser.parse_args()
    if opts.stdio:
        _run_stdio()
    else:
        srv = serve(opts.port, oauth=opts.oauth)
        print(f'fake MCP server on {url_of(srv)}', flush=True)
        while True:
            time.sleep(60)
