"""A stand-in ads service whose store routes can be made to misbehave.

For the Amazon Ads settings panel's own e2e test: it answers only what
the panel touches — registration, the store list (POST uploads, GET
reads), the consent link and the skill version — and records every
call, so a test can assert both what the page shows and what reached
the service. ``mode`` makes it fail the ways a real one can: an
internal error, a release from before the GET read (405), or slowness;
:meth:`FakeAdsStores.stop` / :meth:`start` take it off the network.

Every value is invented.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import http.server
import json
import threading
import time
from urllib.parse import parse_qs, urlparse


@dataclass
class State:
    minted: list[str] = field(default_factory=list)
    revoked: set[str] = field(default_factory=set)
    #: key -> local_id -> name, as last uploaded under that key.
    stores: dict[str, dict[str, str]] = field(default_factory=dict)
    #: (key, local_id) pairs whose consent finished.
    authorized: set[tuple[str, str]] = field(default_factory=set)
    #: 'ok', 'error' (500 on the store routes), 'no_get' (405 for GET).
    mode: str = 'ok'
    delay: float = 0.0
    calls: list[tuple[str, str]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)


class FakeAdsStores:
    def __init__(self, port: int):
        self.port = port
        self.state = State()
        self._server: http.server.ThreadingHTTPServer | None = None

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.port}'

    # ── control ───────────────────────────────────────────────────

    def start(self) -> None:
        state = self.state

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status: int, body: dict) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _body(self) -> dict:
                size = int(self.headers.get('Content-Length') or 0)
                return json.loads(self.rfile.read(size) or b'{}')

            def _key(self) -> str | None:
                key = self.headers.get('X-Api-Key')
                if key in state.minted and key not in state.revoked:
                    return key
                return None

            def _rows(self, key: str) -> list[dict]:
                rows = []
                for local_id, name in state.stores.get(key, {}).items():
                    ok = (key, local_id) in state.authorized
                    rows.append({
                        'local_id': local_id,
                        'name': name,
                        'marketplace': 'SA' if ok else '',
                        'store_key': f'sk_e2e_{local_id[:8]}' if ok else None,
                        'authorized': ok,
                    })
                return rows

            def _handle(self, method: str) -> None:
                path = urlparse(self.path).path
                with state.lock:
                    state.calls.append((method, path))
                if state.delay:
                    time.sleep(state.delay)
                if path == '/installations' and method == 'POST':
                    self._body()
                    with state.lock:
                        state.minted.append(f'vas_e2e_{len(state.minted) + 1}')
                        key = state.minted[-1]
                    return self._send(201, {'api_key': key})
                key = self._key()
                if key is None:
                    detail = (
                        'Missing X-Api-Key.'
                        if not self.headers.get('X-Api-Key')
                        else 'Unknown or revoked API key.'
                    )
                    return self._send(401, {'detail': detail})
                if path == '/me/stores':
                    if state.mode == 'error':
                        return self._send(500, {'detail': 'boom'})
                    if method == 'GET' and state.mode == 'no_get':
                        return self._send(405, {'detail': 'Method Not Allowed'})
                    if method == 'POST':
                        with state.lock:
                            state.stores[key] = {
                                s['local_id']: s['name']
                                for s in self._body().get('stores', [])
                            }
                    return self._send(200, {'stores': self._rows(key)})
                if path == '/auth-url':
                    q = parse_qs(urlparse(self.path).query)
                    return self._send(
                        200,
                        {
                            'url': 'https://example.com/consent?state=e2e-'
                            + q.get('local_id', [''])[0][:8],
                            'expires_in': 900,
                            'attempt_id': '00000000-0000-4000-8000-000000000001',
                        },
                    )
                if path == '/skill/version':
                    return self._send(200, {'version': 'e2e-panel-1'})
                return self._send(404, {'detail': 'Not Found'})

            def do_GET(self):
                self._handle('GET')

            def do_POST(self):
                self._handle('POST')

        server = http.server.ThreadingHTTPServer(
            ('127.0.0.1', self.port), Handler
        )
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self._server = server

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    # ── reading and steering ─────────────────────────────────────

    def store_calls(self) -> list[str]:
        with self.state.lock:
            return [m for m, p in self.state.calls if p == '/me/stores']

    def clear_calls(self) -> None:
        with self.state.lock:
            self.state.calls.clear()

    def authorize(self, local_id: str) -> None:
        """The store's owner finished the consent on Amazon's side."""
        with self.state.lock:
            for key in self.state.minted:
                if key not in self.state.revoked:
                    self.state.authorized.add((key, local_id))

    def revoke_keys(self) -> None:
        """The service forgets every key it issued."""
        with self.state.lock:
            self.state.revoked.update(self.state.minted)
