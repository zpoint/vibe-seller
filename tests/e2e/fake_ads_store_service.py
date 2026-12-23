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
from datetime import UTC, datetime, timedelta
import hashlib
import http.server
import json
import os
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlparse
import uuid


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
    #: local_id -> the grant's life as the service reports it
    #: (``authorized_at``, ``expires_at``, ``lapsed``) — set by a consent
    #: finished on the pages below, or steered with :meth:`set_life`.
    life: dict[str, dict] = field(default_factory=dict)
    #: local_id -> ``{result, at}``, how its latest consent ended.
    consents: dict[str, dict] = field(default_factory=dict)
    #: How the next consent finished on the pages ends: ``bound``, or
    #: ``no_profiles`` (an Amazon login with no Ads access).
    consent_result: str = 'bound'
    #: Whether the consent pages first ask the person to sign in.
    require_login: bool = False
    #: state -> local_id, for links minted and not yet used.
    links: dict[str, str] = field(default_factory=dict)
    delay: float = 0.0
    #: Set by :meth:`FakeAdsStores.hold`: every request waits on it until
    #: :meth:`FakeAdsStores.release`, so a test decides when a check ends.
    gate: threading.Event | None = None
    calls: list[tuple[str, str]] = field(default_factory=list)
    #: Campaigns created through the ads API — the store the create
    #: route answers from, so a client that reads the ads back sees
    #: what the task reported creating.
    campaigns: list[dict] = field(default_factory=list)
    #: Stores whose advertiser revoked the app on Amazon's side, which
    #: the service has not noticed yet: its next token refresh (a live
    #: call, or :meth:`FakeAdsStores.check_grants`) finds it.
    revoked_on_amazon: set[str] = field(default_factory=set)
    #: Every store-data call (``/live/…``, ``/facts/…``) that reached the
    #: service: (method, path, local_id, status).
    api_calls: list[tuple[str, str, str, int]] = field(default_factory=list)
    #: Which service this stands in for: ``fix`` answers with the store
    #: state header and the typed dead-grant code, a lapsed store's reads
    #: answered marked; ``main`` as the service did before them (every
    #: read of a lapsed store refused 502, untyped).
    server: str = field(
        default_factory=lambda: os.environ.get('FAKE_ADS_SERVER', 'fix')
    )
    lock: threading.Lock = field(default_factory=threading.Lock)


class FakeAdsStores:
    def __init__(
        self, port: int, marketplace: str = 'SA', host: str = '127.0.0.1'
    ):
        self.port = port
        #: Where it listens. A local review server's steering can be
        #: reached from another device by listening wider.
        self.host = host
        # The marketplace a bound store's row reports. A case whose
        # user asks for a specific marketplace registers the store on
        # that marketplace; the service's answer has to agree with it
        # or the agent spends its turn on a mismatch it did not make
        # (observed: a store registered AE, the service answered SA,
        # and the agent reported "AE 站不在这家店的授权范围里").
        self.marketplace = marketplace
        self.state = State()
        self._server: http.server.ThreadingHTTPServer | None = None

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.port}'

    # ── control ───────────────────────────────────────────────────

    def start(self) -> None:
        state = self.state
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                # Silent in tests; a local review server sets FAKE_ADS_LOG
                # to see every request (which link a click used up).
                if os.environ.get('FAKE_ADS_LOG'):
                    print(fmt % args, flush=True)

            def _send(
                self,
                status: int,
                body: dict,
                headers: dict[str, str] | None = None,
            ) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                key = self._key()
                if key is not None and state.server == 'fix':
                    self.send_header('X-Stores-State', fake.stamp(key))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(raw)

            def _store_data(self, method: str, path: str, key: str) -> None:
                """A live or synced read of one store, as the service
                answers it in each grant state."""
                q = parse_qs(urlparse(self.path).query)
                sent = q.get('store_key', [''])[0]
                local_id = next(
                    (
                        lid
                        for lid in state.stores.get(key, {})
                        if sent == f'sk_e2e_{lid[:8]}'
                    ),
                    None,
                )
                if local_id is None:
                    return self._send(404, {'detail': 'Unknown store_key.'})
                live = path.startswith('/live/')
                if live and local_id in state.revoked_on_amazon:
                    # This call's token refresh is what finds it.
                    fake.lapse(local_id)
                lapsed = bool(state.life.get(local_id, {}).get('lapsed'))
                name = state.stores[key][local_id]
                status, body, headers = 200, {}, {}
                if lapsed and (live or state.server == 'main'):
                    status = 502
                    body = {
                        'detail': (
                            f'The authorization for store {name!r} '
                            + (
                                'no longer refreshes: LwA token call failed '
                                '(400): invalid_grant.'
                                if live
                                else 'is no longer valid.'
                            )
                            + ' A person must re-authorize the store in '
                            'Settings; nothing the caller sends can fix it.'
                        )
                    }
                    if state.server == 'fix':
                        headers['X-Error-Code'] = 'authorization_lapsed'
                elif live:
                    body = {
                        'campaigns': [
                            {
                                'campaignId': 'A1234567',
                                'name': 'widget-006 manual',
                                'state': 'enabled',
                                'budget': 20.0,
                            }
                        ]
                    }
                else:
                    body = {'rows': [{'campaign': 'widget-006', 'cost': 12.5}]}
                    if lapsed:
                        headers['X-Store-Lapsed'] = 'revoked'
                with state.lock:
                    state.api_calls.append((method, path, local_id, status))
                return self._send(status, body, headers)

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
                    life = state.life.get(local_id, {})
                    lapsed = life.get('lapsed')
                    ok = (key, local_id) in state.authorized and not lapsed
                    bound = ok or bool(lapsed)
                    rows.append({
                        'local_id': local_id,
                        'name': name,
                        'marketplace': fake.marketplace if bound else '',
                        'store_key': f'sk_e2e_{local_id[:8]}'
                        if bound
                        else None,
                        'authorized': ok,
                        'last_consent': state.consents.get(local_id),
                        'authorized_at': life.get('authorized_at'),
                        'expires_at': life.get('expires_at'),
                        'lapsed': lapsed,
                    })
                return rows

            def _html(self, status: int, title: str, body: str) -> None:
                raw = (
                    '<!doctype html><html lang="zh-CN"><head>'
                    f'<meta charset="utf-8"><title>{title}</title></head>'
                    f'<body style="font-family:sans-serif;padding:32px">'
                    f'<h1>{title}</h1>{body}</body></html>'
                ).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _consent_pages(self, method: str, path: str) -> bool:
                """Amazon's sign-in and consent screens, and the result.

                Same paths as the real ones (``/ap/signin``, ``/ap/oa``,
                ``/ads-binding/callback``), so whatever reads a tab's
                address reads these the same way. Invented text only.
                """
                q = {
                    k: v[0]
                    for k, v in parse_qs(urlparse(self.path).query).items()
                }
                signed_in = 'fake_amazon=1' in (
                    self.headers.get('Cookie') or ''
                )
                if path == '/ap/signin':
                    # The address to return to, encoded whole so the
                    # link's own query (its state) survives the trip.
                    back = unquote(self.path.split('return=', 1)[-1])
                    if method == 'POST':
                        self.send_response(303)
                        self.send_header('Set-Cookie', 'fake_amazon=1; Path=/')
                        self.send_header('Location', back or '/')
                        self.end_headers()
                        return True
                    self._html(
                        200,
                        'Sign in (stand-in)',
                        f'<form method="post" action="/ap/signin?return={quote(back, safe="")}">'
                        '<p>Email <input name="email" value="seller@example.com"></p>'
                        '<p>Password <input type="password" name="password" value="x"></p>'
                        '<button id="signin">Sign in</button></form>',
                    )
                    return True
                if path == '/ap/oa':
                    if state.require_login and not signed_in:
                        self.send_response(302)
                        self.send_header(
                            'Location',
                            '/ap/signin?return=' + quote(self.path, safe=''),
                        )
                        self.end_headers()
                        return True
                    st = q.get('state', '')
                    self._html(
                        200,
                        'Allow Vibe Seller Ads (stand-in)',
                        '<p>Allow it to view and manage advertising?</p>'
                        # Allow stands out; Cancel is small and set apart,
                        # as on the real screen — side by side they were
                        # easy to mix up, and Cancel uses the link up.
                        f'<p><a id="allow" href="/ads-binding/callback?code=c&state={st}" '
                        'style="display:inline-block;padding:10px 32px;background:#1a73e8;'
                        'color:#fff;border-radius:6px;text-decoration:none;font-size:18px">'
                        'Allow</a></p>'
                        f'<p style="margin-top:56px"><a id="cancel" '
                        f'href="/ads-binding/callback?error=access_denied&state={st}" '
                        'style="color:#888;font-size:13px">Cancel</a></p>',
                    )
                    return True
                if path == '/ads-binding/callback':
                    local_id = state.links.pop(q.get('state', ''), None)
                    if local_id is None:
                        self._html(400, '授权失败', '<p>链接已失效</p>')
                        return True
                    if q.get('error'):
                        self._html(400, '授权未完成', '<p>未完成授权</p>')
                        return True
                    self._finish(local_id, state.consent_result)
                    if state.consent_result == 'bound':
                        self._html(
                            200,
                            '授权成功',
                            '<p>可以关闭此页，回到 vibe-seller 点「授权完成」。</p>',
                        )
                    else:
                        self._html(
                            200,
                            '授权失败',
                            '<p>当前亚马逊账号无广告页面权限</p>',
                        )
                    return True
                return False

            def _finish(self, local_id: str, result: str) -> None:
                now = datetime.now(UTC)
                with state.lock:
                    state.consents[local_id] = {
                        'result': result,
                        'at': now.isoformat(),
                    }
                    if result != 'bound':
                        return
                    state.life[local_id] = {
                        'authorized_at': now.isoformat(),
                        'expires_at': (now + timedelta(days=365)).isoformat(),
                        'lapsed': None,
                    }
                    for key in state.minted:
                        if key not in state.revoked:
                            state.authorized.add((key, local_id))

            def _handle(self, method: str) -> None:
                path = urlparse(self.path).path
                with state.lock:
                    state.calls.append((method, path))
                    gate = state.gate
                if gate is not None:
                    gate.wait(timeout=120)
                if state.delay:
                    time.sleep(state.delay)
                if self._consent_pages(method, path):
                    return
                if path == '/__control' and method == 'POST':
                    # Steering for a person reviewing a local server by
                    # hand (the tests call the methods directly).
                    fake.control(self._body())
                    return self._send(200, {'ok': True})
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
                if path.startswith(('/live/', '/facts/')):
                    return self._store_data(method, path, key)
                if path.startswith('/me/stores/') and path.endswith('/unbind'):
                    fake.unbind(path.split('/')[3])
                    return self._send(
                        200, {'stores': self._rows(key), 'kept_shared': []}
                    )
                if path == '/campaigns':
                    if method == 'POST':
                        body = self._body()
                        with state.lock:
                            campaign = {
                                'id': f'A{1000000 + len(state.campaigns)}',
                                **body,
                            }
                            state.campaigns.append(campaign)
                        return self._send(201, {'campaign': campaign})
                    if method == 'GET':
                        with state.lock:
                            rows = list(state.campaigns)
                        return self._send(200, {'campaigns': rows})
                if path == '/auth-url':
                    q = parse_qs(urlparse(self.path).query)
                    local_id = q.get('local_id', [''])[0]
                    st = f'e2e-{uuid.uuid4().hex[:8]}-{local_id[:8]}'
                    with state.lock:
                        state.links[st] = local_id
                    return self._send(
                        200,
                        {
                            'url': (
                                f'http://127.0.0.1:{self.server.server_address[1]}'
                                f'/ap/oa?client_id=e2e&state={st}'
                            ),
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
            (self.host, self.port), Handler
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

    def hold(self) -> None:
        """Hold every answer until :meth:`release`."""
        with self.state.lock:
            self.state.gate = threading.Event()

    def release(self) -> None:
        with self.state.lock:
            gate, self.state.gate = self.state.gate, None
        if gate is not None:
            gate.set()

    def wait_for_store_calls(self, count: int, timeout: float = 30) -> None:
        """Until *count* store-list requests have arrived."""
        deadline = time.monotonic() + timeout
        while len(self.store_calls()) < count:
            if time.monotonic() > deadline:
                raise AssertionError(
                    f'{len(self.store_calls())} store-list requests '
                    f'arrived, waited for {count}'
                )
            time.sleep(0.05)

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

    def set_life(
        self,
        local_id: str,
        *,
        days_left: float | None = None,
        lapsed: str | None = None,
    ) -> None:
        """Make the store's grant end in *days_left* days, or have lapsed.

        ``lapsed`` is the service's reason: ``expired`` or ``revoked``.
        """
        now = datetime.now(UTC)
        consented = now - timedelta(days=365 - (days_left or 0))
        with self.state.lock:
            self.state.life[local_id] = {
                'authorized_at': consented.isoformat(),
                'expires_at': (consented + timedelta(days=365)).isoformat(),
                'lapsed': (
                    {'reason': lapsed, 'at': now.isoformat()}
                    if lapsed
                    else None
                ),
            }
            for key in self.state.minted:
                if key not in self.state.revoked:
                    self.state.authorized.add((key, local_id))

    def control(self, command: dict) -> None:
        """One steering command, as ``POST /__control`` takes it."""
        action = command.get('action')
        if action == 'life':
            self.set_life(
                command['local_id'],
                days_left=command.get('days_left'),
                lapsed=command.get('lapsed'),
            )
        elif action == 'consent_result':
            self.state.consent_result = command['result']
        elif action == 'require_login':
            self.state.require_login = bool(command['on'])
        elif action == 'authorize':
            self.authorize(command['local_id'])
        elif action == 'revoke_on_amazon':
            self.revoke_on_amazon(command['local_id'])
        elif action == 'check_grants':
            self.check_grants()
        elif action == 'unbind':
            self.unbind(command['local_id'])
        elif action == 'reauthorize':
            self.reauthorize(command['local_id'])

    def stamp(self, key: str) -> str:
        """The digest of *key*'s stores, as ``X-Stores-State`` carries it."""
        with self.state.lock:
            parts = sorted(
                f'{lid}|{(key, lid) in self.state.authorized}|'
                f'{bool(self.state.life.get(lid, {}).get("lapsed"))}'
                for lid in self.state.stores.get(key, {})
            )
        return hashlib.sha256('\n'.join(parts).encode()).hexdigest()[:16]

    def lapse(self, local_id: str) -> None:
        """The service records that Amazon refused the store's grant."""
        with self.state.lock:
            self.state.revoked_on_amazon.discard(local_id)
            life = self.state.life.setdefault(local_id, {})
            life['lapsed'] = {
                'reason': 'revoked',
                'at': datetime.now(UTC).isoformat(),
            }

    def revoke_on_amazon(self, local_id: str) -> None:
        """The advertiser removed the app on Amazon; nobody noticed yet."""
        with self.state.lock:
            self.state.revoked_on_amazon.add(local_id)

    def check_grants(self) -> None:
        """The service's periodic check: every revoked grant is found."""
        for local_id in list(self.state.revoked_on_amazon):
            self.lapse(local_id)

    def unbind(self, local_id: str) -> None:
        """A person revoked the store's authorization in Settings."""
        with self.state.lock:
            self.state.authorized = {
                pair for pair in self.state.authorized if pair[1] != local_id
            }
            self.state.life.pop(local_id, None)
            self.state.revoked_on_amazon.discard(local_id)

    def reauthorize(self, local_id: str) -> None:
        """The store's owner consented again: a fresh grant."""
        with self.state.lock:
            self.state.revoked_on_amazon.discard(local_id)
        self.set_life(local_id, days_left=365)

    def api_calls_for(self, local_id: str) -> list[tuple[str, str, int]]:
        with self.state.lock:
            return [
                (m, p, status)
                for m, p, lid, status in self.state.api_calls
                if lid == local_id
            ]

    def revoke_keys(self) -> None:
        """The service forgets every key it issued."""
        with self.state.lock:
            self.state.revoked.update(self.state.minted)


if __name__ == '__main__':  # standalone, for a local review server
    fake = FakeAdsStores(
        int(os.environ.get('FAKE_ADS_PORT', '7792')),
        host=os.environ.get('FAKE_ADS_HOST', '127.0.0.1'),
    )
    fake.start()
    print(f'fake ads service on {fake.url}', flush=True)
    while True:
        time.sleep(60)
