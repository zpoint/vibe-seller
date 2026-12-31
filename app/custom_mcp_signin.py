"""Custom MCP servers a person signs in to: who holds and renews the grant.

THE INVARIANT: Vibe Seller is the only one that renews. A refresh token
is usually single use, so two holders would end each other's sign-in. A
task therefore never gets it: its launch config names a command
(``app/custom_mcp_headers.py``) that asks :func:`access_token` for the
current access token — on connect, and again when the vendor answers
``401`` mid-run, which Claude Code does by itself.

One lock per server (:data:`_locks`): ten agents that hit the same
expiry renew once and share the result, and two servers never wait for
each other. ``oauth_expired`` is written only when the vendor REFUSED
the grant; a network failure or a vendor's 5xx leaves it alone.

The daily ``mcp_sign_ins`` sync job renews every grant, used or not, so
a server nobody touched for months does not lapse from disuse.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
import secrets
import time

import httpx
from sqlalchemy import select, update

from app import custom_mcp_oauth as oauth
from app.custom_mcp import McpConfigError, normalize_server, seal, unseal
from app.custom_mcp_probe import ProbeError, probe
from app.database import async_session
from app.models.custom_mcp_server import CustomMcpServer

logger = logging.getLogger(__name__)

#: Renew this long before the expiry (less for a very short lifetime).
SKEW_S = 60.0
#: How long to wait for the vendor's word on a token (``_refused``). The
#: task's CLI is waiting for the answer and gives up after 10 s.
ASK_S = 4.0
FLOW_TTL_S = 15 * 60

_locks: dict[str, asyncio.Lock] = {}
_running: set[asyncio.Task] = set()
#: The access token each task was last given, per server. A task that
#: asks again had to reconnect: perhaps because the vendor dropped the
#: token before its stated expiry, perhaps only because it restarted.
_handed: dict[tuple[str, str], str] = {}


class NotSignedIn(Exception):
    """No such server, or not one that is signed in to."""


async def _load(server_id: str) -> CustomMcpServer:
    async with async_session() as db:
        row = await db.get(CustomMcpServer, server_id)
    if row is None or row.oauth_enc is None:
        raise NotSignedIn(server_id)
    return row


async def _store(server_id: str, old: str, **values) -> bool:
    """Write to the row still holding the grant we read (*old*): one
    signed in to again, or replaced, meanwhile wins."""
    async with async_session() as db:
        done = await db.execute(
            update(CustomMcpServer)
            .where(
                CustomMcpServer.id == server_id,
                CustomMcpServer.oauth_enc == old,
            )
            .values(**values)
        )
        await db.commit()
    return done.rowcount == 1


def _due(grant: dict) -> bool:
    expires = grant.get('expires_at')
    if expires is None:
        return False
    lifetime = expires - grant.get('obtained_at', 0)
    return time.time() >= expires - min(SKEW_S, lifetime * 0.1)


def _spent(grant: dict) -> bool:
    expires = grant.get('expires_at')
    return expires is not None and time.time() >= expires


async def _renew(row: CustomMcpServer, grant: dict) -> str:
    try:
        new = await oauth.refresh(grant)
    except oauth.GrantOver as e:
        logger.warning('Custom MCP %s needs a new sign-in: %s', row.name, e)
        await _store(row.id, row.oauth_enc, oauth_expired=True)
        raise
    except oauth.OAuthError as e:
        if _spent(grant):
            raise
        logger.info('Custom MCP %s not renewed yet: %s', row.name, e)
        return grant['access_token']
    if not await _store(row.id, row.oauth_enc, oauth_enc=seal(new)):
        # Signed in to again while we renewed: that grant is the one.
        latest = await _load(row.id)
        return unseal(latest.oauth_enc)['access_token']
    return new['access_token']


async def _refused(row: CustomMcpServer, token: str) -> bool:
    """Whether the vendor turns *token* away now — asked, not guessed.

    Renewing on a guess would end the token other tasks are using.
    """
    config = normalize_server(row.name, unseal(row.config_enc))
    try:
        async with asyncio.timeout(ASK_S):
            await probe(with_token(config, token))
    except ProbeError as e:
        return e.challenge is not None
    except TimeoutError:
        return False
    return False


async def _locked_token(
    server_id: str, task_id: str | None, rejected: str | None, renew: bool
) -> str:
    async with _locks.setdefault(server_id, asyncio.Lock()):
        row = await _load(server_id)
        if row.oauth_expired:
            raise oauth.GrantOver('Signed out')
        grant = unseal(row.oauth_enc)
        token = grant['access_token']
        # With no refresh token there is nothing to renew before the end.
        early = bool(grant.get('refresh_token')) and (
            renew
            or rejected == token
            or (
                _handed.get((task_id, server_id)) == token
                and not _due(grant)
                and await _refused(row, token)
            )
        )
        if early or _due(grant):
            token = await _renew(row, grant)
        if task_id:
            if len(_handed) > 5000:
                _handed.clear()
            _handed[task_id, server_id] = token
        return token


async def access_token(
    server_id: str,
    *,
    task_id: str | None = None,
    rejected: str | None = None,
    renew: bool = False,
) -> str:
    """The access token that works now, renewed first when needed.

    *rejected*: a token the vendor just refused. *renew*: renew even if
    it is not due (the daily job). :class:`~app.custom_mcp_oauth.GrantOver`
    when a person has to sign in again.
    """
    # Shielded: a caller that goes away between the vendor's answer and
    # our write would lose a single-use refresh token.
    task = asyncio.create_task(
        _locked_token(server_id, task_id, rejected, renew)
    )
    _running.add(task)
    task.add_done_callback(_running.discard)
    return await asyncio.shield(task)


def with_token(config: dict, token: str) -> dict:
    return {
        **config,
        'headers': {
            **config.get('headers', {}),
            'Authorization': f'Bearer {token}',
        },
    }


async def probe_signed_in(row: CustomMcpServer) -> dict:
    """The Test button for a signed-in server: the same second try a
    task makes. :class:`ProbeError` ``expired`` when a sign-in is due."""
    config = normalize_server(row.name, unseal(row.config_enc))
    try:
        token = await access_token(row.id)
        try:
            return await probe(with_token(config, token))
        except ProbeError as e:
            if e.challenge is None:
                raise
        fresh = await access_token(row.id, rejected=token)
        try:
            return await probe(with_token(config, fresh))
        except ProbeError as e:
            if e.challenge is None:
                raise
            await _store(
                row.id, (await _load(row.id)).oauth_enc, oauth_expired=True
            )
            raise ProbeError(str(e), 'expired') from e
    except oauth.OAuthError as e:
        raise ProbeError(str(e), e.reason) from e


async def renew_all() -> dict[str, str]:
    """Renew every live grant; ``{name: 'renewed' | 'expired' | error}``."""
    async with async_session() as db:
        rows = (
            await db.execute(
                select(CustomMcpServer.id, CustomMcpServer.name).where(
                    CustomMcpServer.oauth_enc.is_not(None),
                    CustomMcpServer.oauth_expired.is_(False),
                )
            )
        ).all()

    async def one(server_id: str) -> str:
        try:
            await access_token(server_id, renew=True)
        except oauth.GrantOver:
            return 'expired'
        except (oauth.OAuthError, McpConfigError, NotSignedIn) as e:
            return f'error: {e}'
        return 'renewed'

    results = await asyncio.gather(*(one(i) for i, _ in rows))
    return {name: r for (_, name), r in zip(rows, results, strict=True)}


async def any_signed_in() -> bool:
    async with async_session() as db:
        found = await db.execute(
            select(CustomMcpServer.id)
            .where(CustomMcpServer.oauth_enc.is_not(None))
            .limit(1)
        )
    return found.first() is not None


# ── signing in ──────────────────────────────────────────────────


@dataclass
class Flow:
    """One trip to a vendor's sign-in page, from the button to the row."""

    name: str
    label: str | None
    config: dict
    user_id: str
    replace: bool
    #: Set when an existing server is signed in to again.
    server_id: str | None
    redirect_uri: str
    server: dict
    client: dict
    url: str
    state: str
    verifier: str
    #: The UI's language, for the page the browser ends on.
    lang: str = 'en'
    id: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    started: float = field(default_factory=time.monotonic)
    status: str = 'pending'  # → 'done' | 'failed'
    reason: str | None = None
    error: str | None = None
    test: dict | None = None


_flows: dict[str, Flow] = {}


def flow(flow_id: str) -> Flow | None:
    for key in [
        k
        for k, f in _flows.items()
        if time.monotonic() - f.started > FLOW_TTL_S
    ]:
        del _flows[key]
    return _flows.get(flow_id)


async def sign_in_offer(config: dict, e: ProbeError) -> dict | None:
    """How to sign in to a server that just refused *config* — ``None``
    when the refusal is not about signing in (a key was sent and is
    wrong, or the server offers no sign-in)."""
    if e.challenge is None or config.get('type') == 'stdio':
        return None
    if any(k.lower() == 'authorization' for k in config.get('headers', {})):
        return None
    try:
        return await oauth.discover(config['url'], e.challenge)
    except httpx.HTTPError as err:
        raise oauth.OAuthError(type(err).__name__, 'unreachable') from err


async def start(
    *,
    name: str,
    label: str | None,
    config: dict,
    user_id: str,
    redirect_uri: str,
    replace: bool = False,
    server_id: str | None = None,
    lang: str = 'en',
) -> Flow:
    """Begin signing in: the flow whose ``url`` the browser opens."""
    try:
        await probe(config)
    except ProbeError as e:
        server = await sign_in_offer(config, e)
        if server is None:
            raise oauth.OAuthError(str(e), e.reason) from e
    else:
        raise oauth.OAuthError('This server needs no sign-in', 'not_needed')
    client = await oauth.register(server, redirect_uri)
    url, state, verifier = oauth.authorization_request(
        server, client, redirect_uri
    )
    new = Flow(
        name=name,
        label=label,
        config=config,
        user_id=user_id,
        replace=replace,
        server_id=server_id,
        redirect_uri=redirect_uri,
        server=server,
        client=client,
        url=url,
        state=state,
        verifier=verifier,
        lang=lang,
    )
    _flows[new.id] = new
    return new


async def _save(f: Flow, grant: dict) -> None:
    sealed = seal(grant)
    async with async_session() as db:
        if f.server_id:
            row = await db.get(CustomMcpServer, f.server_id)
            if row is None:
                raise oauth.OAuthError('The server was deleted meanwhile')
        else:
            row = (
                await db.execute(
                    select(CustomMcpServer).where(
                        CustomMcpServer.name == f.name
                    )
                )
            ).scalar_one_or_none()
            if row is not None and not f.replace:
                raise oauth.OAuthError('A server with this name exists')
            if row is None:
                row = CustomMcpServer(
                    name=f.name, enabled=True, created_by=f.user_id
                )
                db.add(row)
            row.label = f.label
            row.config_enc = seal(f.config)
        row.oauth_enc = sealed
        row.oauth_expired = False
        await db.commit()


async def finish(
    state: str, code: str | None, error: str | None, issuer: str | None
) -> Flow | None:
    """The browser came back. ``None``: no such sign-in is waiting."""
    f = next(
        (
            f
            for f in _flows.values()
            if f.status == 'pending'
            and f.state
            and secrets.compare_digest(f.state.encode(), state.encode())
        ),
        None,
    )
    if f is None or flow(f.id) is None:
        return None
    f.state = ''  # single use
    try:
        if issuer and issuer.rstrip('/') != f.server['issuer'].rstrip('/'):
            raise oauth.OAuthError('Answer from another issuer')
        if error or not code:
            raise oauth.OAuthError(
                error or 'No code',
                'denied' if error == 'access_denied' else 'sign_in_failed',
            )
        grant = await oauth.exchange(
            f.server, f.client, code, f.verifier, f.redirect_uri
        )
        f.test = {
            'ok': True,
            **await probe(with_token(f.config, grant['access_token'])),
        }
        await _save(f, grant)
    except (oauth.OAuthError, ProbeError) as e:
        logger.info('Sign-in to custom MCP %s failed: %s', f.name, e)
        f.status, f.reason, f.error = 'failed', e.reason, str(e)
    except Exception:
        f.status, f.reason, f.error = 'failed', 'sign_in_failed', ''
        raise
    else:
        f.status = 'done'
    return f
