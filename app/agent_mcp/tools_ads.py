"""The ``ads_api`` tool: the Amazon Ads API binding over MCP
(Settings → Integrations).

A thin adapter over ``app/routers/ads.py``'s binding routes — the
same routes the Settings page calls, so the admin-only permission
checks are the routes' own. Advertising itself is NOT here: task
agents reach the ads service through their own in-task door
(``/api/ads/call``), and binding stays human-sanctioned — the Amazon
approve click is always the person's.

``authorize`` and ``open_consent`` answer with the shared
``needs_user_action`` shape: what the person must do (open the
consent URL — for an anti-detect store, in the STORE's own browser),
the sentence to relay, and the status call to make afterwards. The
consent URL must never be opened in the user's everyday browser: it
would authorize the wrong Amazon account, which is worse than a
failure.
"""

from sqlalchemy import select

from app import ads_auth_state
from app.agent_mcp.actions import action_arg, action_schema, flag
from app.agent_mcp.registry import tool
from app.agent_mcp.support import (
    ErrorCode,
    McpContext,
    ToolError,
    call_route,
)
from app.models.store import Store
from app.routers import ads as ads_route
from app.routers.ads import UnbindIn

_ADS_API_ACTIONS = (
    'status',
    'authorize',
    'open_consent',
    'sync',
    'unbind',
)

_ADS_OFFER = (
    '我可以帮这家店直连亚马逊广告 API——比点后台更快更稳。要现在开始'
    '吗？你只需要在亚马逊的授权页上点一下同意。 (I can connect this '
    'store to the Amazon Ads API — faster and steadier than the web '
    'console. Want me to start it? You only need to approve on '
    "Amazon's page.)"
)


async def _store(ctx: McpContext, store_id: str) -> Store:
    store = await ctx.db.get(Store, store_id)
    if store is None:
        stores = (await ctx.db.execute(select(Store))).scalars().all()
        known = ', '.join(f'{s.name} ({s.id})' for s in stores) or 'none'
        raise ToolError(
            f'Store not found: {store_id}. Known stores: {known}. '
            'get_started lists them.',
            code=ErrorCode.NOT_FOUND,
            next_step={'tool': 'get_started', 'args': {}},
            guide='troubleshooting',
        )
    return store


def _binding(store: Store) -> dict:
    """A store's binding state, in the shared vocabulary."""
    info = ads_auth_state.of(store)
    state = info['state']
    if state in (ads_auth_state.OK, ads_auth_state.EXPIRING):
        bound = 'bound'
    elif state is not None:
        bound = 'needs_renewal'
    else:
        bound = 'not_bound'
    return {
        'store_id': store.id,
        'name': store.name,
        'ads_api': bound,
        'expires_at': info.get('expires_at'),
        'days_left': info.get('days_left'),
    }


@tool(
    'ads_api',
    'The Amazon Ads API binding (Settings → Integrations): per store, '
    'whether ad tasks go through the direct API or the web console. '
    'Actions: status (every store binding — local, no network), '
    'authorize (mint the Amazon consent link for a store: returns '
    'needs_user_action — CONFIRM WITH YOUR USER FIRST, and the person '
    'approves on Amazon; admin), open_consent (open the waiting link '
    "in the STORE's own browser — for an anti-detect store this is "
    'the only right browser; admin), sync (upload stores and read '
    'back authorizations from the service — network; admin), unbind '
    "(withdraw a store's authorization, optionally purging its ad "
    'history — confirm with your user first; admin). Binding is per '
    'store, Amazon-only; an unbound store still runs ad tasks through '
    'its browser.',
    action_schema(
        {
            'store_id': {
                'type': ['string', 'null'],
                'description': (
                    'The store (get_started lists ids). Required for '
                    'authorize, open_consent and unbind.'
                ),
            },
            'region': {
                'type': ['string', 'null'],
                'description': (
                    'authorize: the Amazon ads region of the consent '
                    "link ('EU', 'NA' or 'FE'; default 'EU')."
                ),
            },
            'purge': {
                'type': ['boolean', 'null'],
                'description': (
                    "unbind: also delete the store's ad history on "
                    'the service (default false — renewing carries on '
                    'where it stopped).'
                ),
            },
        },
        actions=_ADS_API_ACTIONS,
    ),
)
async def ads_api(ctx: McpContext, args: dict) -> dict:
    action = action_arg(args, _ADS_API_ACTIONS)

    if action == 'status':
        stores = (await ctx.db.execute(select(Store))).scalars().all()
        return {'stores': [_binding(s) for s in stores]}

    if action == 'sync':
        # Deployment-wide: uploads every store, reads every
        # authorization back. No store_id of its own.
        return await call_route(
            ads_route.sync_stores, db=ctx.db, _user=ctx.user
        )

    store_id = args.get('store_id')
    if not isinstance(store_id, str) or not store_id.strip():
        raise ToolError(
            f'store_id is required for action={action}. get_started '
            'lists the stores.',
            code=ErrorCode.BAD_ARGUMENTS,
            next_step={'tool': 'get_started', 'args': {}},
        )
    store = await _store(ctx, store_id.strip())

    if action == 'authorize':
        region = args.get('region') or 'EU'
        body = await call_route(
            ads_route.store_auth_url,
            store.id,
            region=region,
            db=ctx.db,
            _user=ctx.user,
        )
        # The consent must be approved by the person, in the browser
        # the route names — open_in says which ('ziniao' = the store's
        # own browser; use open_consent for that).
        return {
            'needs_user_action': {
                'kind': (
                    'approve_in_browser'
                    if body.get('open_in') == 'ziniao'
                    else 'open_url'
                ),
                'url': body.get('url'),
                'expires_at': body.get('expires_at'),
                'ask_user': (
                    '在亚马逊的授权页上用这家店的卖家账号登录并同意授权'
                    '。授权页要在店铺自己的浏览器里打开。 (Sign in with '
                    "this store's Amazon seller account on the consent "
                    'page and approve. The page must open in the '
                    "store's own browser.)"
                ),
                'then': {
                    'tool': 'ads_api',
                    'args': {'action': 'status'},
                },
                'open_in': body.get('open_in'),
            },
        }

    if action == 'open_consent':
        result = await call_route(
            ads_route.open_consent, store.id, db=ctx.db, _user=ctx.user
        )
        return {
            **result,
            'note': (
                "The consent page is open in the store's browser. "
                'The person approves on Amazon; poll '
                'ads_api(action=status) for the binding.'
            ),
        }

    # unbind
    result = await call_route(
        ads_route.unbind_store,
        store.id,
        UnbindIn(purge=flag(args, 'purge')),
        db=ctx.db,
        _user=ctx.user,
    )
    return {
        **result,
        'note': (
            f'{store.name} unbound — its ad tasks run through the '
            'browser again.'
        ),
    }
