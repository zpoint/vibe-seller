"""Signing in to custom MCP servers (OAuth) — see app/custom_mcp_signin.py.

The browser must run on the machine Vibe Seller runs on: vendors send
it back to ``http://127.0.0.1:<port>`` / ``localhost`` only (RFC 8252),
an address any other device resolves to itself.
"""

import html
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import custom_mcp_signin as signin, telemetry
from app.auth import get_current_user, require_admin
from app.custom_mcp import (
    McpConfigError,
    display_label,
    normalize_server,
    parse_pasted,
    unseal,
)
from app.custom_mcp_oauth import GrantOver, OAuthError, is_loopback
from app.database import get_db
from app.models.custom_mcp_server import CustomMcpServer
from app.models.user import User
from app.routers.custom_mcp import (
    CustomMcpCreate,
    config_error,
    get_or_404,
    keyed_by_link,
    name_taken,
)
from app.telemetry_events import TelemetryEvent

logger = logging.getLogger(__name__)

router = APIRouter(prefix='/api/custom-mcp-servers', tags=['custom-mcp'])


def _redirect_uri(request: Request) -> str:
    if not is_loopback(request.base_url.hostname):
        raise HTTPException(
            status_code=400,
            detail={
                'code': 'sign_in_local_only',
                'message': 'Sign in on the computer Vibe Seller runs on',
            },
        )
    return f'{request.base_url}api/custom-mcp-servers/sign-in/callback'


async def _start(**kwargs) -> dict:
    try:
        f = await signin.start(**kwargs)
    except OAuthError as e:
        raise HTTPException(
            status_code=400,
            detail={
                'code': 'connect_failed',
                'name': kwargs['name'],
                'label': kwargs['label'] or kwargs['name'],
                'error': str(e),
                'reason': e.reason,
            },
        ) from e
    return {'flow_id': f.id, 'url': f.url}


@router.post('/sign-in')
async def sign_in_new(
    data: CustomMcpCreate,
    request: Request,
    lang: str = 'en',
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin),
):
    """Begin signing in to a pasted server; it is saved when that ends."""
    redirect_uri = _redirect_uri(request)
    typed = (data.name or '').strip() or None
    try:
        servers = parse_pasted(data.config, typed)
        label = display_label(typed)
        if len(servers) != 1:
            raise McpConfigError('Add this server on its own', 'sign_in_alone')
    except McpConfigError as e:
        raise HTTPException(status_code=400, detail=config_error(e)) from e
    servers = await keyed_by_link(db, servers, label)
    if not data.replace:
        await name_taken(db, servers)
    ((name, config),) = servers.items()
    return await _start(
        name=name,
        label=label,
        config=config,
        user_id=user.id,
        redirect_uri=redirect_uri,
        replace=data.replace,
        lang=lang,
    )


@router.post('/{server_id}/sign-in')
async def sign_in_again(
    server_id: str,
    request: Request,
    lang: str = 'en',
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin),
):
    redirect_uri = _redirect_uri(request)
    row = await get_or_404(db, server_id)
    try:
        config = normalize_server(row.name, unseal(row.config_enc))
    except McpConfigError as e:
        raise HTTPException(status_code=400, detail=config_error(e)) from e
    return await _start(
        name=row.name,
        label=row.label,
        config=config,
        user_id=user.id,
        redirect_uri=redirect_uri,
        server_id=row.id,
        lang=lang,
    )


def _page(ok: bool, lang: str) -> HTMLResponse:
    zh = lang.lower().startswith('zh')
    if ok:
        text = (
            '授权完成，可以关闭这个页面了。'
            if zh
            else 'Authorized. You can close this page.'
        )
    else:
        text = (
            '授权没有完成，请回到 Vibe Seller 重试。'
            if zh
            else 'Not authorized. Go back to Vibe Seller and try again.'
        )
    return HTMLResponse(
        '<!doctype html><meta charset="utf-8"><title>Vibe Seller</title>'
        '<body style="font:16px system-ui;text-align:center;padding:80px 16px">'
        f'{html.escape(text)}</body>',
        status_code=200 if ok else 400,
    )


@router.get('/sign-in/callback', response_class=HTMLResponse)
async def callback(
    state: str = '',
    code: str | None = None,
    error: str | None = None,
    iss: str | None = None,
):
    """Where the vendor sends the browser. No session: the one-time
    ``state`` ties it to the admin who started. Nothing from the query
    is shown on the page."""
    f = await signin.finish(state, code, error, iss)
    ok = f is not None and f.status == 'done'
    if ok:
        telemetry.send(
            TelemetryEvent.CUSTOM_MCP_ADDED,
            {
                'transport': f.config.get('type'),
                'replaced': bool(f.server_id or f.replace),
                'signed_in': True,
            },
        )
    return _page(ok, f.lang if f else 'en')


@router.get('/sign-in/{flow_id}')
async def sign_in_status(flow_id: str, user: User = Depends(require_admin)):
    f = signin.flow(flow_id)
    if f is None or f.user_id != user.id:
        # Timed out, or the server restarted meanwhile.
        return {'status': 'failed', 'reason': 'timeout', 'name': None}
    return {
        'status': f.status,
        'reason': f.reason,
        'error': f.error,
        'name': f.name,
        'test': f.test,
    }


@router.get('/attention')
async def needs_signing_in_again(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Enabled servers whose authorization expired, for the top bar.
    Admins only: nobody else can sign in again."""
    if user.role != 'admin':
        return {'items': []}
    rows = await db.execute(
        select(CustomMcpServer)
        .where(
            CustomMcpServer.oauth_expired.is_(True),
            CustomMcpServer.enabled.is_(True),
        )
        .order_by(CustomMcpServer.name)
    )
    return {
        'items': [
            {'key': r.name, 'title': r.label or r.name}
            for r in rows.scalars().all()
        ]
    }


@router.get('/{server_id}/headers')
async def current_headers(
    server_id: str,
    task: str = '',
    user: User = Depends(get_current_user),
):
    """The sign-in header a running task sends the vendor now — for
    ``app/custom_mcp_headers.py`` only, never a person or an API token."""
    if user.role != 'ai_bot':
        raise HTTPException(status_code=403, detail='For running tasks only')
    try:
        token = await signin.access_token(server_id, task_id=task or None)
    except signin.NotSignedIn as e:
        raise HTTPException(status_code=404, detail='Not signed in') from e
    except GrantOver as e:
        raise HTTPException(
            status_code=409,
            detail='The authorization expired: an admin has to authorize '
            'this server again in Settings → Integrations → Custom MCP',
        ) from e
    except OAuthError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    return {'Authorization': f'Bearer {token}'}
