"""The ``integration`` tool: workplace CLIs over MCP (Settings →
Integrations).

A thin adapter over ``app/routers/cli_integrations.py`` — the same
routes the Settings page calls, so the role checks (installs, logins,
enable/disable are admin-only) are the routes' own and the tool
cannot reach a state the UI cannot.

The one thing the routes cannot give an agent is the login's
``needs_user_action`` shape: the page polls and renders the QR, while
an agent must be TOLD what to relay and what to call next. ``login``
builds that result here — the QR as an MCP image block (the only
shape a client renders and a model can look at), the ``ask_user``
sentence to relay verbatim, and ``then``: the status call to make
once the person has acted.

No elicitation: this endpoint is stateless (one JSON-RPC document per
POST, no server-to-client stream), so a mid-call elicitation request
has no channel to travel on. The ``needs_user_action`` RESULT is the
mechanism — it works in every client.
"""

import asyncio
import time

from fastapi import HTTPException

from app.agent_mcp.actions import action_arg, action_schema, flag
from app.agent_mcp.files import IMAGES_KEY, image_block
from app.agent_mcp.registry import tool
from app.agent_mcp.support import (
    ErrorCode,
    McpContext,
    ToolError,
    call_route,
)
from app.cli_integrations.login import login_manager
from app.cli_integrations.registry import INTEGRATIONS
from app.routers import cli_integrations as cli_route
from app.routers.cli_integrations import (
    LoginRequest,
    PasteBackRequest,
)

#: The one-line sign-in instruction per login shape. ``hint`` is the
#: page's i18n key (``base.LoginStep.hint``); the QR flag and the
#: paste-back flag are the other two shapes a login presents.
_ASK_USER = {
    'scan_qr': (
        '请用对应的 App 扫码完成登录。 (Scan the QR code with the '
        "platform's app to finish signing in.)"
    ),
    'open_url': (
        '请打开这个链接，按页面提示完成登录。 (Open this link and follow '
        'the page to finish signing in.)'
    ),
    'paste_back': (
        '在浏览器里完成登录后，把最终跳转到的地址发给我。 (After '
        'finishing the sign-in in the browser, send me the address it '
        'ended on.)'
    ),
}

#: How long ``login`` waits for the CLI's first output (link / QR)
#: before answering with the view it has.
_LOGIN_SETTLE_SECONDS = 3.0

_INTEGRATION_ACTIONS = (
    'status',
    'install',
    'login',
    'login_status',
    'paste',
    'enable',
    'disable',
)

#: The platforms the registry serves — the schema enum.
_PLATFORMS = sorted(INTEGRATIONS)


def _platform_arg(args: dict) -> str:
    value = args.get('platform')
    if value not in INTEGRATIONS:
        raise ToolError(
            f'platform must be one of: {", ".join(_PLATFORMS)} (got {value!r})',
            code=ErrorCode.BAD_ARGUMENTS,
            next_step={
                'tool': 'integration',
                'args': {'action': 'status'},
            },
            guide='workplace-cli',
        )
    return value


def _card(card: dict) -> dict:
    """One platform's status, in the vocabulary get_started uses."""
    auth = card.get('auth')
    return {
        'key': card['key'],
        'title': card['title'],
        'installed': card['installed'],
        'signed_in': bool(auth and auth.get('usable')),
        'enabled': card['enabled'],
        'auth_reason': (auth or {}).get('reason'),
        'needs_setup': card.get('needs_setup'),
        'login': card.get('login'),
    }


async def _status_cards(ctx: McpContext, key: str | None) -> dict:
    cards = await call_route(cli_route.list_integrations, _user=ctx.user)
    wanted = cards['integrations']
    if key is not None:
        wanted = [c for c in wanted if c['key'] == key]
    return {'integrations': [_card(c) for c in wanted]}


def _login_needs_user(key: str, view: dict) -> dict:
    """The ``needs_user_action`` block for a running login.

    ``kind`` stays within the shared vocabulary (scan_qr / open_url /
    approve_in_browser / paste_secret): a paste-back login (the
    browser is on another computer) is an ``open_url`` whose
    ``ask_user`` says what to send back — the login view itself
    carries the ``paste_back`` flag for a client that wants to offer
    the paste box.
    """
    kind = 'scan_qr' if view.get('qr') else 'open_url'
    ask = (
        _ASK_USER['paste_back'] if view.get('paste_back') else (_ASK_USER[kind])
    )
    return {
        'kind': kind,
        'url': view.get('url'),
        'ask_user': ask,
        'then': {
            'tool': 'integration',
            'args': {'action': 'login_status', 'platform': key},
        },
        'login': view,
    }


async def _qr_image(key: str) -> list[dict]:
    """The running login's QR as an MCP image block, if it exists."""
    session = login_manager.get(key)
    path = session.qr_path() if session is not None else None
    if path is None:
        return []
    # image_block sniffs + reads (and may downscale): file I/O, off
    # the loop like every other user of it.
    block = await asyncio.to_thread(image_block, path)
    return [block] if block else []


async def _first_useful_view(key: str, fallback: dict) -> dict:
    """The first login view that says something, bounded.

    ``start_login`` returns while the CLI is still starting — the
    page polls for the link and the QR. An agent gets ONE result, so
    it must be the view worth relaying: a URL, a QR, or a terminal
    state. A couple of seconds covers a CLI's startup; past that the
    caller polls ``login_status`` like the page does.
    """
    deadline = time.monotonic() + _LOGIN_SETTLE_SECONDS
    while time.monotonic() < deadline:
        session = login_manager.get(key)
        if session is not None:
            view = session.view.public()
            if (
                view.get('url')
                or view.get('qr')
                or view.get('state') in ('failed', 'cancelled')
            ):
                return view
        await asyncio.sleep(0.1)
    return fallback


@tool(
    'integration',
    'Connect a workplace platform — WeCom, Feishu, DingTalk or Google '
    'Workspace (Settings → Integrations) — so tasks can use it: '
    'install its CLI, sign in, enable. This tool owns all four, Google '
    'Workspace included. Tasks can only use an enabled platform. '
    'Actions: status (every platform card, or one with platform), '
    'install (download the vendor CLI — network, admin), login (start '
    'a sign-in: returns needs_user_action — relay ask_user, show the '
    'QR or URL, then poll login_status; admin), login_status (the '
    'running login or the card), paste (relay the address the sign-in '
    'browser ended on, for a login on another computer), enable / '
    'disable (admin). Confirm with your user before install, login, '
    'enable or disable — admin actions that change what every task '
    'can reach.',
    action_schema(
        {
            'platform': {
                'type': ['string', 'null'],
                'enum': [*_PLATFORMS, None],
                'description': (
                    'The platform: wecom, feishu, dingtalk or gws '
                    '(Google Workspace). Optional for status; required '
                    'for every other action.'
                ),
            },
            'address': {
                'type': ['string', 'null'],
                'description': (
                    'paste: the address the sign-in browser ended on.'
                ),
            },
            'enable_after': {
                'type': ['boolean', 'null'],
                'description': (
                    'login: enable the platform once the sign-in '
                    'succeeds (default true).'
                ),
            },
        },
        actions=_INTEGRATION_ACTIONS,
    ),
    # Served as ``key`` until this release; clients on cached schemas
    # still send it.
    renamed_args={'key': 'platform'},
)
async def integration(ctx: McpContext, args: dict) -> dict:
    action = action_arg(args, _INTEGRATION_ACTIONS)

    if action == 'status':
        key = args.get('platform')
        if key is not None:
            _platform_arg(args)
        return await _status_cards(ctx, key)

    key = _platform_arg(args)
    integ = INTEGRATIONS[key]

    if action == 'install':
        result = await call_route(cli_route.install, key, _admin=ctx.user)
        return {
            **result,
            'note': (
                f'{integ.title} installed. Sign in next: '
                f'integration(action=login, platform={key}).'
            ),
        }

    if action == 'login':
        body = LoginRequest(
            enable_after=flag(args, 'enable_after', default=True)
        )
        started = await call_route(
            cli_route.start_login, key, body, _admin=ctx.user
        )
        view = await _first_useful_view(key, started)
        result = {
            'needs_user_action': _login_needs_user(key, view),
        }
        images = await _qr_image(key)
        if images:
            result[IMAGES_KEY] = images
        return result

    if action == 'login_status':
        # The login view is gone once the session ends — a finished
        # login reports through the platform card instead.
        try:
            view = await call_route(cli_route.login_view, key, _admin=ctx.user)
        except HTTPException:
            view = None
        cards = await _status_cards(ctx, key)
        return {'login': view, **cards}

    if action == 'paste':
        address = args.get('address')
        if not isinstance(address, str) or not address.strip():
            raise ToolError(
                'address is required for action=paste',
                code=ErrorCode.BAD_ARGUMENTS,
            )
        await call_route(
            cli_route.login_paste_back,
            key,
            PasteBackRequest(address=address.strip()),
            _admin=ctx.user,
        )
        return {
            'ok': True,
            'then': {
                'tool': 'integration',
                'args': {'action': 'login_status', 'platform': key},
            },
        }

    if action == 'enable':
        result = await call_route(cli_route.enable, key, _admin=ctx.user)
        return {**result, 'note': f'{integ.title} is now usable by tasks.'}

    # disable
    result = await call_route(cli_route.disable, key, _admin=ctx.user)
    return {
        **result,
        'note': f'{integ.title} disabled — tasks no longer see it.',
    }
