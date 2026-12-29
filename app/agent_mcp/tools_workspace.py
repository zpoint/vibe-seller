"""The workspace-facing tools: ``list_stores`` and ``read_knowledge``.

Split out of ``tools.py`` when that module passed the repo's 800-line
limit; the contract they follow is documented there.
"""

import posixpath

from app.agent_mcp.capabilities import Capabilities
from app.agent_mcp.files import (
    DEFAULT_PAGE_CHARS,
    normalise_separators,
    paged_text,
)
from app.agent_mcp.paging import budgeted_page
from app.agent_mcp.registry import schema, tool
from app.agent_mcp.support import (
    GUIDE_TROUBLESHOOTING,
    ErrorCode,
    McpContext,
    ToolError,
    call_route,
    store_slug_for,
)
from app.routers import stores as stores_route
from app.workspace.manager import workspace_manager

# The only subtrees read_knowledge may touch.
_KNOWLEDGE_ROOTS = ('knowledge/', 'stores/')

_PATH_RULE = (
    'path must be relative, without "..", under knowledge/ or '
    'stores/ (this tool is read-only over the knowledge base)'
)


def _validated_path(raw: object) -> str:
    """Confinement for a read_knowledge path, enforced up front.

    A prefix check alone is not confinement: ``knowledge/../x``
    STARTS with ``knowledge/`` and then climbs out of it, and the
    workspace manager's own guard only confines to the workspace
    ROOT — so without this the tool could read any workspace file,
    not just the knowledge base. The contract is enforced BEFORE any
    resolution:

    * backslashes are normalised to ``/`` first
      (:func:`app.agent_mcp.files.normalise_separators`) — so a
      Windows-spelled ``knowledge/..\\data\\jwt_secret`` becomes
      ``knowledge/../data/jwt_secret`` and is REFUSED by the ``..``
      rule below, while a plain ``stores\\acme\\notes.md`` reads as
      the file its caller meant;
    * no absolute path, and
    * no ``..`` segment ANYWHERE — even one that would land back
      inside the allowed roots (``knowledge/a/../b``). From the
      string alone an escape attempt and a harmless hop are
      indistinguishable, and this tool has exactly two legal roots;
      a caller that means ``b`` can say ``b``.

    Then the separators that are safe to collapse (``./``, ``//``,
    trailing ``/``) are normalized, and the result must sit under
    one of the roots.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ToolError(
            'path must be a non-empty string', guide=GUIDE_TROUBLESHOOTING
        )
    candidate = normalise_separators(raw)
    if candidate.startswith('/'):
        raise ToolError(_PATH_RULE, guide=GUIDE_TROUBLESHOOTING)
    if any(part == '..' for part in candidate.split('/')):
        raise ToolError(_PATH_RULE, guide=GUIDE_TROUBLESHOOTING)
    normalized = posixpath.normpath(candidate)
    if not normalized.startswith(_KNOWLEDGE_ROOTS):
        raise ToolError(_PATH_RULE, guide=GUIDE_TROUBLESHOOTING)
    return normalized


_LIST_STORES = (
    'List the stores configured on this server — id, name, browser '
    'backend, platforms and countries — to pick the store a task acts '
    'on: pass its name as store_id to create_task (its slug or id '
    'works too).'
)

_LIST_STORES_ADMIN = (
    " For one store's full settings (browser config, Ziniao binding) "
    'use manage_store.'
)


def _list_stores_description(caps: Capabilities) -> str:
    return _LIST_STORES + (_LIST_STORES_ADMIN if caps.self_directed else '')


@tool(
    'list_stores',
    _list_stores_description,
    schema(),
    annotations={'readOnlyHint': True},
)
async def list_stores(ctx: McpContext, args: dict) -> dict:
    stores = await call_route(
        stores_route.list_stores, db=ctx.db, _user=ctx.user
    )
    return {
        'stores': [
            {
                'id': store['id'],
                'name': store['name'],
                'browser_backend': store['browser_backend'],
                'platforms': store['platforms'],
                'countries': store['countries'],
            }
            for store in stores
        ]
    }


@tool(
    'read_knowledge',
    "Look things up in the server's knowledge base: shared platform "
    'notes under knowledge/ and per-store notes under stores/. Call it '
    'with no path to list what is there (store_id or section narrows '
    'the list), or with a path to read one file a page at a time. '
    'Read-only — to change a file, see its history or restore a '
    'version, use workspace_file, which edits the same files the way '
    'the web UI does.',
    schema({
        'path': {
            'type': ['string', 'null'],
            'description': (
                'File to read, relative to the workspace root '
                '(e.g. "knowledge/catalog.md"). Omit to list.'
            ),
        },
        'store_id': {
            'type': ['string', 'null'],
            'description': (
                "Restrict the listing to one store's notes (stores/<slug>/)."
            ),
        },
        'section': {
            'type': ['string', 'null'],
            'enum': ['knowledge', 'stores', None],
            'description': 'Restrict the listing to one section.',
        },
        'limit': {
            'type': 'integer',
            'minimum': 1,
            'maximum': 200,
            'description': 'Maximum number of files to list.',
        },
        'offset': {
            'type': 'integer',
            'minimum': 0,
            'description': (
                'read only: first character of the page (default 0).'
            ),
        },
        'read_limit': {
            'type': 'integer',
            'minimum': 1,
            'maximum': 32000,
            'description': (
                'read only: page size in characters (default 8000, '
                'max 32000). The answer states total_chars and '
                'next_offset — page through them to read a file to '
                'its end.'
            ),
        },
    }),
    annotations={'readOnlyHint': True},
)
async def read_knowledge(ctx: McpContext, args: dict) -> dict:
    path = args.get('path')
    section = args.get('section')

    if path:
        path = _validated_path(path)
        try:
            content = await workspace_manager.read_file(path)
        except FileNotFoundError as exc:
            raise ToolError(
                f'File not found: {path}',
                code=ErrorCode.NOT_FOUND,
                next_step={
                    'tool': 'workspace_file',
                    'args': {'action': 'tree'},
                },
            ) from exc
        except ValueError as exc:
            raise ToolError(str(exc), guide=GUIDE_TROUBLESHOOTING) from exc
        # The same paging contract the file tools answer with.
        return paged_text(
            path,
            content,
            args.get('offset') or 0,
            args.get('read_limit') or DEFAULT_PAGE_CHARS,
        )

    # The dispatcher clamps `limit` into the schema's declared range.
    limit = args.get('limit') or 50
    tree = await workspace_manager.list_tree()
    files = [
        item
        for item in tree
        if not item.get('is_dir')
        and str(item.get('path', '')).startswith(_KNOWLEDGE_ROOTS)
    ]
    if section == 'knowledge':
        files = [
            item
            for item in files
            if str(item.get('path', '')).startswith('knowledge/')
        ]
    elif section == 'stores':
        files = [
            item
            for item in files
            if str(item.get('path', '')).startswith('stores/')
        ]
    store_id = args.get('store_id')
    if store_id:
        prefix = f'stores/{await store_slug_for(ctx, store_id)}/'
        files = [
            item
            for item in files
            if str(item.get('path', '')).startswith(prefix)
        ]
    # The listing is bounded by count AND by the shared page-size
    # budget (paging.py) — entries are tiny, so at the current limit
    # cap (200 × ~100 chars) this never fires, but a listing can
    # never outgrow a client's tool-output limit by construction.
    listed, _next = budgeted_page(
        files, 0, limit, lambda item: len(str(item.get('path') or ''))
    )
    budget_cut = len(listed) < min(limit, len(files))
    return {
        'files': [
            {
                'path': item.get('path'),
                'size': item.get('size'),
            }
            for item in listed
        ],
        'total': len(files),
        'truncated': len(files) > len(listed),
        **(
            {
                'note': (
                    'page stopped at the size budget — narrow the '
                    'listing with limit, store_id or section'
                )
            }
            if budget_cut
            else {}
        ),
    }
