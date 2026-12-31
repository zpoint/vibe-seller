"""The OAuth client side of the MCP authorization spec — protocol only.

Some remote MCP servers hand out no key: they answer ``401`` and expect
the client to sign a person in with their browser. The spec makes that
one procedure for every vendor, so nothing here knows a vendor's name:

1. the ``401``'s ``WWW-Authenticate`` (or a well-known path) names the
   server's *protected resource metadata* (RFC 9728), which names its
   authorization server;
2. that server's metadata (RFC 8414 / OpenID discovery) names the
   endpoints;
3. we register ourselves (RFC 7591), send the person to the
   authorization page with PKCE, and trade the code for tokens;
4. a refresh token gets the next access token, with nobody present.

Who stores the tokens and decides when to renew is
:mod:`app.custom_mcp_signin`.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator
import hashlib
import re
import secrets
import time
from urllib.parse import urlencode, urlsplit

import httpx

from app.update_check import release_client

TIMEOUT_S = 20.0
CLIENT_NAME = 'Vibe Seller'
_LOOPBACK = frozenset({'127.0.0.1', 'localhost', '::1'})
# RFC 6749 §5.2 answers that mean "this grant is over": only a person
# signing in again helps. Anything else (a 5xx, a gateway page, a rate
# limit) may pass, and must not cost the user a sign-in.
_GRANT_OVER = frozenset({
    'invalid_grant',
    'invalid_client',
    'unauthorized_client',
})


class OAuthError(Exception):
    """A sign-in step failed. *reason* is what the panel translates."""

    def __init__(self, message: str, reason: str = 'sign_in_failed'):
        super().__init__(message)
        self.reason = reason


class GrantOver(OAuthError):
    """The authorization server refused the grant for good."""

    def __init__(self, message: str):
        super().__init__(message, 'expired')


def is_loopback(host: str | None) -> bool:
    return (host or '').strip('[]').lower() in _LOOPBACK


def _checked_url(raw: object, what: str) -> str:
    """An endpoint the server published: https, or http on this machine."""
    if isinstance(raw, str):
        parts = urlsplit(raw)
        if parts.hostname and (
            parts.scheme == 'https'
            or (parts.scheme == 'http' and is_loopback(parts.hostname))
        ):
            return raw
    raise OAuthError(f'The server published no usable {what}')


def _challenge_param(challenge: str, name: str) -> str | None:
    m = re.search(rf'\b{name}\s*=\s*"([^"]*)"', challenge, re.IGNORECASE)
    return m.group(1) if m else None


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f'{parts.scheme}://{parts.netloc}'


def _resource_urls(url: str, challenge: str) -> Iterator[str]:
    named = _challenge_param(challenge, 'resource_metadata')
    if named:
        yield _checked_url(named, 'resource metadata')
    path = urlsplit(url).path.rstrip('/')
    base = f'{_origin(url)}/.well-known/oauth-protected-resource'
    if path:
        yield base + path
    yield base


def _issuer_urls(issuer: str) -> Iterator[str]:
    origin, path = _origin(issuer), urlsplit(issuer).path.rstrip('/')
    yield f'{origin}/.well-known/oauth-authorization-server{path}'
    yield f'{origin}/.well-known/openid-configuration{path}'
    if path:
        yield f'{origin}{path}/.well-known/openid-configuration'


async def _get_json(url: str) -> dict | None:
    """The JSON object at *url*, or ``None`` when there is none."""
    async with await release_client(url) as client:
        resp = await client.get(
            url, timeout=TIMEOUT_S, headers={'Accept': 'application/json'}
        )
    if resp.status_code >= 500:
        raise OAuthError(f'HTTP {resp.status_code} from {_origin(url)}')
    if resp.status_code != 200:
        return None
    try:
        body = resp.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


async def discover(url: str, challenge: str) -> dict | None:
    """How to sign in to the MCP server at *url* — ``None`` if it
    offers no sign-in (a plain wrong/missing token)."""
    resource: dict | None = None
    for candidate in _resource_urls(url, challenge):
        resource = await _get_json(candidate)
        if resource:
            break
    issuers = (resource or {}).get('authorization_servers')
    issuer = issuers[0] if isinstance(issuers, list) and issuers else None
    # Servers older than RFC 9728 are their own authorization server.
    issuer = _checked_url(issuer or _origin(url), 'authorization server')
    meta: dict | None = None
    for candidate in _issuer_urls(issuer):
        meta = await _get_json(candidate)
        if meta and meta.get('authorization_endpoint'):
            break
        meta = None
    if meta is None:
        return None
    # RFC 8414 §3.3: metadata that names another issuer is not this
    # server's — following it would send the code somewhere else.
    if str(meta.get('issuer', '')).rstrip('/') != issuer.rstrip('/'):
        raise OAuthError('The sign-in metadata names another issuer')
    if 'S256' not in (meta.get('code_challenge_methods_supported') or []):
        raise OAuthError('The server does not support PKCE', 'unsupported')
    if not meta.get('registration_endpoint'):
        raise OAuthError(
            'The server does not let clients register themselves',
            'unsupported',
        )
    # The spec's order: what the 401 asked for, else what the resource
    # lists. ``offline_access`` is how some servers grant renewal.
    scope = _challenge_param(challenge, 'scope') or ' '.join(
        (resource or {}).get('scopes_supported') or []
    )
    if (
        scope
        and 'offline_access' in (meta.get('scopes_supported') or [])
        and 'offline_access' not in scope.split()
    ):
        scope += ' offline_access'
    methods = meta.get('token_endpoint_auth_methods_supported')
    return {
        'issuer': issuer,
        'authorization_endpoint': _checked_url(
            meta['authorization_endpoint'], 'authorization page'
        ),
        'token_endpoint': _checked_url(
            meta.get('token_endpoint'), 'token endpoint'
        ),
        'registration_endpoint': _checked_url(
            meta['registration_endpoint'], 'registration endpoint'
        ),
        'auth_method': _auth_method(methods),
        'resource': (resource or {}).get('resource') or url,
        'scope': scope,
    }


def _auth_method(supported: object) -> str:
    offered = supported if isinstance(supported, list) else []
    for method in ('none', 'client_secret_post', 'client_secret_basic'):
        if method in offered:
            return method
    return 'client_secret_basic' if not offered else 'none'


async def _post(url: str, what: str, **kwargs) -> httpx.Response:
    try:
        async with await release_client(url) as client:
            return await client.post(
                url,
                timeout=TIMEOUT_S,
                **{'headers': {'Accept': 'application/json'}, **kwargs},
            )
    except httpx.HTTPError as e:
        raise OAuthError(f'{what}: {type(e).__name__}', 'unreachable') from e


def _body(resp: httpx.Response) -> dict:
    try:
        body = resp.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


async def register(server: dict, redirect_uri: str) -> dict:
    """This install as a client of the server: ``{client_id, …}``."""
    payload = {
        'client_name': CLIENT_NAME,
        'redirect_uris': [redirect_uri],
        'grant_types': ['authorization_code', 'refresh_token'],
        'response_types': ['code'],
        'token_endpoint_auth_method': server['auth_method'],
    }
    if server['scope']:
        payload['scope'] = server['scope']
    resp = await _post(
        server['registration_endpoint'], 'Registration', json=payload
    )
    body = _body(resp)
    if resp.status_code not in (200, 201) or not body.get('client_id'):
        raise OAuthError(
            f'Registration refused: HTTP {resp.status_code} '
            f'{body.get("error_description") or body.get("error") or ""}'
        )
    return {
        'client_id': body['client_id'],
        'client_secret': body.get('client_secret'),
        'auth_method': body.get('token_endpoint_auth_method')
        or server['auth_method'],
    }


def authorization_request(
    server: dict, client: dict, redirect_uri: str
) -> tuple[str, str, str]:
    """``(url, state, verifier)`` for one trip to the sign-in page."""
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    query = {
        'response_type': 'code',
        'client_id': client['client_id'],
        'redirect_uri': redirect_uri,
        'state': state,
        'code_challenge': base64.urlsafe_b64encode(digest)
        .rstrip(b'=')
        .decode(),
        'code_challenge_method': 'S256',
        'resource': server['resource'],
    }
    if server['scope']:
        query['scope'] = server['scope']
    page = server['authorization_endpoint']
    joiner = '&' if urlsplit(page).query else '?'
    return f'{page}{joiner}{urlencode(query)}', state, verifier


async def _token(grant: dict, form: dict) -> dict:
    """One call to the token endpoint; the new tokens."""
    form = {**form, 'resource': grant['resource']}
    kwargs: dict = {}
    if grant['auth_method'] == 'client_secret_basic' and grant.get(
        'client_secret'
    ):
        kwargs['auth'] = (grant['client_id'], grant['client_secret'])
    else:
        form['client_id'] = grant['client_id']
        if grant.get('client_secret'):
            form['client_secret'] = grant['client_secret']
    resp = await _post(
        grant['token_endpoint'], 'Token request', data=form, **kwargs
    )
    body = _body(resp)
    if resp.status_code == 200 and body.get('access_token'):
        lifetime = body.get('expires_in')
        now = time.time()
        return {
            'access_token': body['access_token'],
            # A server that rotates sends a new one; one that does not
            # keeps the old one valid.
            'refresh_token': body.get('refresh_token')
            or grant.get('refresh_token'),
            'obtained_at': now,
            'expires_at': now + float(lifetime) if lifetime else None,
        }
    error = body.get('error')
    text = f'HTTP {resp.status_code} {error or ""}'.strip()
    if resp.status_code < 500 and error in _GRANT_OVER:
        raise GrantOver(text)
    raise OAuthError(f'Token request failed: {text}')


async def exchange(
    server: dict, client: dict, code: str, verifier: str, redirect_uri: str
) -> dict:
    """The grant to store, from the code the browser brought back."""
    grant = {
        **client,
        'token_endpoint': server['token_endpoint'],
        'resource': server['resource'],
    }
    tokens = await _token(
        grant,
        {
            'grant_type': 'authorization_code',
            'code': code,
            'redirect_uri': redirect_uri,
            'code_verifier': verifier,
        },
    )
    return {**grant, **tokens}


async def refresh(grant: dict) -> dict:
    """*grant* with new tokens. :class:`GrantOver` when it has ended."""
    if not grant.get('refresh_token'):
        raise GrantOver('The server gave no refresh token')
    tokens = await _token(
        grant,
        {
            'grant_type': 'refresh_token',
            'refresh_token': grant['refresh_token'],
        },
    )
    return {**grant, **tokens}
