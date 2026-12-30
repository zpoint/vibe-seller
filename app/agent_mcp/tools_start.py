"""The ``get_started`` tool: this install's live state, in one call.

A one-line request ("下载昨天亚马逊的销售报告") needs two kinds of
facts before the first useful call: what Vibe Seller can do (the
``guide`` playbooks) and what THIS install has ready. This tool is
the second — the live half a static skill can never carry.

Everything here is read from the same routes and helpers the Settings
pages read (``call_route`` over the REST handlers, ``ads_auth_state``
for the binding states): one code path, so the tool cannot disagree
with the UI about what is set up.

No network leaves the machine except what the routes themselves do
(the workplace-CLI status probes the Settings page also runs). Admin-
only facts — a store's Ads API binding state — are shown to admins
only, matching the routes that own them.
"""

import json

from sqlalchemy import select

from app import ads_auth_state
from app.agent_mcp.capabilities import Capabilities, current_capabilities
from app.agent_mcp.registry import schema, tool
from app.agent_mcp.support import McpContext, call_route
from app.models.store import Store
from app.routers import (
    chat_bots as chat_bots_route,
    cli_integrations as cli_route,
    custom_mcp as custom_mcp_route,
    dida365_oauth as dida_route,
    email_accounts as email_route,
    profiles as profiles_route,
    schedules as schedules_route,
)

#: The binding state of a store's Ads API, in the vocabulary the
#: playbooks and ``ready_for`` speak. ``ads_auth_state.of`` returns
#: ok / expiring / expired / revoked / None; the tool folds that into
#: the three states an agent acts on.
_BOUND = {ads_auth_state.OK, ads_auth_state.EXPIRING}
_NEEDS_RENEWAL = {
    ads_auth_state.EXPIRED,
    ads_auth_state.REVOKED,
    ads_auth_state.EXPIRING,
}

_ADS_OFFER = (
    '我可以帮这家店直连亚马逊广告 API——比点后台更快更稳。要现在开始'
    '吗？你只需要在亚马逊的授权页上点一下同意。 (I can connect this '
    'store to the Amazon Ads API — faster and steadier than the web '
    'console. Want me to start it? You only need to approve on '
    "Amazon's page.)"
)
_STORE_OFFER = (
    '我可以先把店建好——你告诉我店名，浏览器用 Chrome 还是紫鸟？'
    ' (I can set the store up first — tell me the name, and whether it '
    'runs on Chrome or an anti-detect browser.)'
)
_EMAIL_ASK = (
    '我需要一个邮箱授权码（不是登录密码），用来把邮箱接进来。'
    ' (I need the mailbox authorization code — not its password — to '
    'connect it.)'
)
_GROUP_ASK = (
    '把群机器人的 Webhook 地址发我，我把它接进来。 (Send me the group '
    "bot's webhook URL and I will connect it.)"
)
_CLI_OFFER = (
    '我可以帮你接上企业微信——你只需要用企业微信 App 扫一下码。'
    ' (I can connect WeCom for you — you only need to scan the QR with '
    'the WeCom app.)'
)
_PROFILE_ASK = (
    '这台服务器还没有可用的 AI 配置，需要在「设置 → AI」里添加一个。'
    ' (This server has no usable AI profile yet — add one in Settings → '
    'AI.)'
)


#: What the chat reads instead of ``not_bound``: the state, and that it
#: stops nothing.
_UNBOUND_CHAT = 'not connected (optional: tasks use the ads console)'
_ADS_CHAT_NEXT = {
    'info': 'An admin connects it in Settings → Integrations (optional).'
}


def _ads_state(store) -> str | None:
    """The playbook vocabulary for a store's Ads API binding."""
    state = ads_auth_state.of(store)['state']
    if state in _BOUND:
        return 'bound'
    if state in _NEEDS_RENEWAL:
        return 'needs_renewal'
    return 'not_bound'


def _intent(ready: bool, missing: list[str], next_step: dict) -> dict:
    return {'ready': ready, 'missing': missing, 'next_step': next_step}


def _json_list(raw) -> list:
    """A JSON-text column (``Store.platforms`` & co.) as a real list.

    The row stores these as JSON text; the agent must never see the
    encoding (a string where a list belongs reads as data, not
    shape). Tolerant: empty, invalid or non-list values become [] —
    one odd row must not fail the whole answer.
    """
    if not isinstance(raw, str) or not raw.strip():
        return []
    try:
        value = json.loads(raw)
    except ValueError:
        return []
    return value if isinstance(value, list) else []


async def _store_blocks(ctx: McpContext, stores: list) -> list[dict]:
    is_admin = ctx.user.role == 'admin'
    return [
        {
            'id': s.id,
            'name': s.name,
            'browser_backend': s.browser_backend,
            'platforms': _json_list(s.platforms),
            'countries': _json_list(s.countries),
            # The Settings ads table is admin-only; so is this.
            'ads_api': _ads_state(s) if is_admin else None,
        }
        for s in stores
    ]


def _ready_for(
    *,
    stores: list,
    store_blocks: list[dict],
    emails: int,
    chat_channels: bool,
    ai_ready: bool,
    is_admin: bool,
    self_directed: bool,
) -> dict[str, dict]:
    """The common intents, each ready / missing / next step.

    The next step is what the playbook would do next: an ``ask_user``
    offer when a person must decide or provide something, a tool call
    when the gap is a plain follow-up the agent can make itself.
    """
    has_store = bool(stores)
    bound = any(b['ads_api'] == 'bound' for b in store_blocks)
    needs_renewal = any(b['ads_api'] == 'needs_renewal' for b in store_blocks)

    download = _intent(
        has_store,
        [] if has_store else ['a store'],
        {} if has_store else {'ask_user': _STORE_OFFER},
    )
    if is_admin:
        if bound:
            ads_missing, ads_next = [], {}
        elif needs_renewal or has_store:
            ads_missing, ads_next = (
                ['Ads API binding'],
                {'ask_user': _ADS_OFFER},
            )
        else:
            ads_missing, ads_next = (
                ['a store', 'Ads API binding'],
                {'ask_user': _STORE_OFFER},
            )
    else:
        # A member cannot see or change bindings; the honest next step
        # is to ask the person who can.
        ads_missing, ads_next = (
            ['Ads API binding (admin only)'],
            {
                'ask_user': (
                    '广告 API 的授权状态需要管理员查看。 (The Ads API binding '
                    'is managed by an admin — ask yours.)'
                )
            },
        )
    if ads_next and not self_directed:
        ads_next = _ADS_CHAT_NEXT
    ads_api = _intent(bound, ads_missing, ads_next)

    digest_missing = []
    digest_next = {}
    if not emails:
        digest_missing.append('an email account')
        digest_next = {'ask_user': _EMAIL_ASK}
    if not chat_channels:
        digest_missing.append('a chat destination')
        digest_next = digest_next or {'ask_user': _GROUP_ASK}
    digest = _intent(
        bool(emails) and chat_channels, digest_missing, digest_next
    )

    jobs = _intent(
        ai_ready,
        [] if ai_ready else ['an AI profile'],
        {} if ai_ready else {'ask_user': _PROFILE_ASK},
    )
    # Filing the user's own material needs nothing but the tools
    # themselves (workspace_file, manage_skill); the intent is listed
    # so a one-liner like "把这些资料加进来" finds its playbook.
    filing = _intent(True, [], {})
    return {
        'download_reports': download,
        'ads_via_api': ads_api,
        'ads_via_browser': download,
        'email_digest_to_chat': digest,
        'scheduled_jobs': jobs,
        'organise_knowledge': filing,
    }


_GET_STARTED_CORE = (
    'What THIS install can do right now, for your user: '
    'stores (browser, marketplaces, Amazon Ads API binding), email '
    'accounts, chat bots and workplace CLIs (WeCom/Feishu/DingTalk), '
    'schedules, the AI profile, and for each common intent (download '
    'reports, ads, email digest to a chat group, scheduled jobs, '
    'filing store knowledge 整理资料) whether it is ready and the '
    'next step when it is not. Read-only.'
)

_GET_STARTED_LEAD = (
    'Call this FIRST whenever the user asks anything about their '
    'online stores, ads, reports, email or WeCom/Feishu/DingTalk '
    'work. Vibe Seller does that work through its own logged-in '
    'browsers and integrations; do not build your own scripts or API '
    'clients for it. '
)

_GET_STARTED_CHAT = (
    ' The user connects the Ads API in Vibe Seller → Settings → Integrations.'
)


def _get_started_description(caps: Capabilities) -> str:
    if caps.self_directed:
        return _GET_STARTED_LEAD + _GET_STARTED_CORE
    return _GET_STARTED_CORE + _GET_STARTED_CHAT


@tool(
    'get_started',
    _get_started_description,
    schema({}),
    annotations={'readOnlyHint': True},
)
async def get_started(ctx: McpContext, args: dict) -> dict:
    is_admin = ctx.user.role == 'admin'
    stores = (await ctx.db.execute(select(Store))).scalars().all()
    store_blocks = await _store_blocks(ctx, stores)

    emails = await call_route(
        email_route.list_email_accounts, db=ctx.db, _user=ctx.user
    )
    bots = await call_route(
        chat_bots_route.list_chat_bots, db=ctx.db, _user=ctx.user
    )
    integrations = await call_route(cli_route.list_integrations, _user=ctx.user)
    dida = await call_route(dida_route.get_status, _user=ctx.user)
    custom_mcp = await call_route(
        custom_mcp_route.list_servers, db=ctx.db, _user=ctx.user
    )
    schedules = await call_route(
        schedules_route.list_schedules,
        store_id=None,
        db=ctx.db,
        _user=ctx.user,
    )
    ai = await call_route(profiles_route.get_readiness, _user=ctx.user)

    workplace = [
        {
            'key': card['key'],
            'title': card['title'],
            'installed': card['installed'],
            'signed_in': bool(card.get('auth') and card['auth'].get('usable')),
            'enabled': card['enabled'],
        }
        for card in integrations['integrations']
    ]
    upcoming = sorted(s.next_run for s in schedules if s.next_run)
    chat_channels = bool(bots) or any(w['enabled'] for w in workplace)

    return {
        'user': {
            'role': ctx.user.role,
            # What create_task uses when plan_mode is omitted.
            'plan_mode_default': ctx.user.plan_mode_default,
        },
        'stores': store_blocks
        if current_capabilities().self_directed
        else [
            {**b, 'ads_api': _UNBOUND_CHAT}
            if b['ads_api'] == 'not_bound'
            else b
            for b in store_blocks
        ],
        'email': {
            'accounts': [
                {'address': a.email, 'allow_send': a.allow_send} for a in emails
            ],
        },
        'workplace_clis': workplace,
        'chat_bots': [{'name': b.name, 'platform': b.platform} for b in bots],
        'ticktick': {'connected': bool(dida.get('connected'))},
        'custom_mcp_servers': {'count': len(custom_mcp)},
        'schedules': {
            'count': len(schedules),
            'next': upcoming[0] if upcoming else None,
        },
        'ai_profile_ready': bool(ai.get('ready')),
        'ready_for': [
            dict(intent, intent=name)
            for name, intent in _ready_for(
                stores=stores,
                store_blocks=store_blocks,
                emails=len(emails),
                chat_channels=chat_channels,
                ai_ready=bool(ai.get('ready')),
                is_admin=is_admin,
                self_directed=current_capabilities().self_directed,
            ).items()
        ],
        'note': (
            'guide(topic) carries the playbook for each intent; the '
            'Ads API binding shows for admins only.'
            if current_capabilities().self_directed
            else 'The Ads API binding shows for admins only.'
        ),
    }
