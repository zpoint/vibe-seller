"""The workspace-file tools: ``workspace_file``.

One tool over the workspace the web UI's Workspace view edits:
the tree, file read/write/delete, per-file git history / version /
reset, the structured view, store-profile scaffolding, and the
knowledge sync. Every action calls the REST route the UI calls
(``app/routers/workspace.py``) — the L1 read-only guard, the
catalog-stub validation and the git auto-commit are the route's own
behaviour, so an MCP write lands in the same audited history a UI
write does.

``read_knowledge`` (tools_workspace.py) stays as the read-only
knowledge tool; this one is the write-capable superset over the roots
the UI may edit.
"""

import asyncio
from pathlib import Path
import posixpath
from urllib.parse import quote

from app.agent_mcp.files import (
    DEFAULT_PAGE_CHARS,
    PAGING_MAX_BYTES,
    decode_text,
    file_result,
    normalise_separators,
)
from app.agent_mcp.registry import schema, tool
from app.agent_mcp.support import (
    GUIDE_TROUBLESHOOTING,
    MAX_FILE_CHARS,
    McpContext,
    ToolError,
    call_route,
    require,
    trim,
)
from app.browser.wrapper import validate_store_slug
from app.routers import sync as sync_route, workspace as workspace_route
from app.schemas.workspace import (
    FileResetRequest,
    FileWriteRequest,
    StoreProfileCreateRequest,
)
from app.sync import state as sync_state
from app.sync.jobs import KNOWLEDGE_JOB

# The roots the UI's workspace editor may touch — read_knowledge's
# two read-only roots, plus the skills tree (the skills tools and the
# UI's skill editor live under .claude/skills/). Everything else in
# the workspace (task dirs, .venv, settings) is not UI-editable and
# not tool-editable either.
_EDITABLE_ROOTS = ('knowledge/', 'stores/', '.claude/skills/')

_PATH_RULE = (
    'path must be relative, without "..", under knowledge/, stores/ '
    'or .claude/skills/ (the workspace roots the web UI edits)'
)

# read: bytes pulled from an oversize file for its inline preview
# (see the read action). Bounds the memory one read can spend.
_PREVIEW_BYTES = 64 * 1024

_ACTIONS = (
    'tree',
    'read',
    'write',
    'delete',
    'history',
    'version',
    'reset',
    'structured',
    'store_profile',
    'knowledge_sync',
    'knowledge_status',
    'knowledge_meta',
)


def _read_prefix(path: str, count: int) -> bytes:
    """Read at most ``count`` bytes of ``path`` (blocking — a thread)."""
    with open(path, 'rb') as fh:
        return fh.read(count)


def _validated_workspace_path(raw: object) -> str:
    """Confinement for a workspace path, enforced up front.

    The same contract as read_knowledge's ``_validated_path``
    (tools_workspace.py) with the roots widened to what the UI may
    EDIT: backslashes normalised to ``/`` first
    (:func:`app.agent_mcp.files.normalise_separators` — a
    Windows-spelled path means the same file), no absolute path, no
    ``..`` anywhere (checked AFTER the normalisation, so a
    backspelled climb-out is still refused) — then normalized, and
    the result must sit under an editable root. The route's own
    ``_safe_path`` / L1 guards stay as the second line.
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
    if not normalized.startswith(_EDITABLE_ROOTS):
        raise ToolError(_PATH_RULE, guide=GUIDE_TROUBLESHOOTING)
    return normalized


def _validated_prefix(raw: object) -> str:
    """Confinement for a tree-scope prefix — a DIRECTORY name.

    A bare root (``knowledge``) is legal as a prefix even though it
    is not a file path under ``knowledge/``; anything deeper goes
    through the same validation as a path.
    """
    if isinstance(raw, str) and raw.strip() in (
        'knowledge',
        'stores',
        '.claude/skills',
    ):
        return raw.strip()
    return _validated_workspace_path(raw)


@tool(
    'workspace_file',
    'Read and edit the workspace knowledge the web UI edits: shared '
    'notes under knowledge/, per-store notes under stores/, and '
    'skills under .claude/skills/. Actions: tree (list), read, '
    'write, delete, history (git log for one file), version (a file '
    'at a commit), reset (restore a file to a commit), structured '
    '(the grouped view), store_profile (scaffold a store folder), '
    'knowledge_sync / knowledge_status / knowledge_meta (the '
    'knowledge git sync). Writes are committed to the workspace git '
    'history, exactly like a UI write. To only look something up in '
    'knowledge/ or stores/, read_knowledge is the read-only view.',
    schema(
        {
            'action': {
                'type': 'string',
                'enum': list(_ACTIONS),
                'description': 'What to do.',
            },
            'path': {
                'type': ['string', 'null'],
                'description': (
                    'Workspace-relative path (e.g. '
                    '"stores/acme/notes.md"). Required for read, '
                    'write, delete, history, version, reset.'
                ),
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
                    'read only: page size in characters (default '
                    '8000, max 32000). The answer states total_chars '
                    'and next_offset. A document (PDF, docx, xlsx) '
                    'or other binary answers with a download URL '
                    'instead — read it with your own tools.'
                ),
            },
            'content': {
                'type': ['string', 'null'],
                'description': 'write only: the full new file content.',
            },
            'commit': {
                'type': ['string', 'null'],
                'description': (
                    'version/reset only: the commit sha (from history).'
                ),
            },
            'max_count': {
                'type': 'integer',
                'minimum': 1,
                'maximum': 200,
                'description': 'history only: how many commits (max 200).',
            },
            'prefix': {
                'type': ['string', 'null'],
                'description': (
                    'tree only: only paths under this prefix '
                    '(e.g. "stores/acme/").'
                ),
            },
            'limit': {
                'type': 'integer',
                'minimum': 1,
                'maximum': 500,
                'description': 'tree only: how many entries (max 500).',
            },
            'slug': {
                'type': ['string', 'null'],
                'description': 'store_profile only: the store slug.',
            },
            'name': {
                'type': ['string', 'null'],
                'description': 'store_profile only: the store name.',
            },
            'platform': {
                'type': ['string', 'null'],
                'description': 'store_profile only (e.g. "amazon").',
            },
            'country': {
                'type': ['string', 'null'],
                'description': 'store_profile only (e.g. "SA").',
            },
            'backend': {
                'type': ['string', 'null'],
                'description': (
                    'store_profile only: "chrome" (default) or "ziniao".'
                ),
            },
        },
        required=['action'],
    ),
)
async def workspace_file(ctx: McpContext, args: dict) -> dict:
    action = require(args, 'action')

    if action not in _ACTIONS:
        raise ToolError(
            f'Unknown action {action!r} — accepted: {", ".join(_ACTIONS)}',
            next_step={'tool': 'workspace_file', 'args': {'action': 'tree'}},
        )

    if action == 'tree':
        prefix = None
        if args.get('prefix'):
            prefix = _validated_prefix(args.get('prefix'))
        # The dispatcher clamps `limit` into the schema's 1..500.
        limit = args.get('limit') or 200
        tree = await call_route(workspace_route.list_tree, _user=ctx.user)
        entries = [
            item
            for item in tree
            if str(item.get('path', '')).startswith(_EDITABLE_ROOTS)
            and (
                prefix is None
                or str(item.get('path', '')).startswith(f'{prefix}/')
            )
        ]
        return {
            'files': [
                {
                    'path': item.get('path'),
                    'is_dir': item.get('is_dir'),
                    'size': item.get('size'),
                }
                for item in entries[:limit]
            ],
            'total': len(entries),
            'truncated': len(entries) > limit,
        }

    if action == 'structured':
        # The FULL listing, not the page's lazy one: an agent cannot
        # expand folders, so its contract keeps every run-data file.
        return await call_route(
            workspace_route.structured_payload, _user=ctx.user
        )

    if action == 'store_profile':
        slug = require(args, 'slug')
        name = require(args, 'name')
        try:
            # The slug becomes a path segment (stores/<slug>/); the
            # route checks it too — checking here keeps the MCP error
            # a ToolError instead of an opaque 422 from pydantic.
            validate_store_slug(slug)
        except ValueError as e:
            raise ToolError(str(e), guide=GUIDE_TROUBLESHOOTING) from e
        result = await call_route(
            workspace_route.create_store_profile,
            StoreProfileCreateRequest(
                slug=slug,
                name=name,
                platform=args.get('platform') or '',
                country=args.get('country') or '',
                backend=args.get('backend') or 'chrome',
            ),
            _user=ctx.user,
        )
        return result

    if action == 'knowledge_sync':
        # Manual run of the central sync scheduler's knowledge job.
        return await call_route(
            sync_route.run_sync, KNOWLEDGE_JOB, _user=ctx.user
        )
    if action == 'knowledge_status':
        return await call_route(
            workspace_route.knowledge_sync_status, _user=ctx.user
        )
    if action == 'knowledge_meta':
        return await sync_state.get_dict(KNOWLEDGE_JOB) or {}

    # Every remaining action is about ONE path.
    path = _validated_workspace_path(args.get('path'))

    if action == 'read':
        # Stat BEFORE reading (the task-files discipline): a file over
        # the inline cap must not be materialised whole just to be
        # trimmed or refused. read_file_raw only resolves + validates
        # the path (FileResponse reads lazily), so its `.path` is the
        # size probe. The read itself is ONE implementation shared
        # with task_files (``file_result``): paged text, or URL
        # (+ blob) — the same contract on both
        # sides of the workspace. Oversize text (> PAGING_MAX_BYTES)
        # keeps the bounded-prefix preview, honestly marked.
        raw = await call_route(
            workspace_route.read_file_raw, path=path, _user=ctx.user
        )
        size = Path(raw.path).stat().st_size
        if size > PAGING_MAX_BYTES:
            # 64 KiB covers the 8000-char window in every text encoding
            # the reader knows (≤4 bytes/char). The strict decoder gets
            # the head MINUS a few tail bytes: a prefix cut
            # mid–multi-byte-character must not fail an otherwise
            # decodable file, and the dropped tail is far past what the
            # window shows anyway.
            head = await asyncio.to_thread(
                _read_prefix, raw.path, _PREVIEW_BYTES + 16
            )
            text = decode_text(head[:-16])
            if text is None:
                return await asyncio.to_thread(
                    file_result,
                    ctx,
                    path=path,
                    abs_path=raw.path,
                    mime_type=raw.media_type,
                    download_path=(
                        f'/api/workspace/file/raw?path={quote(path)}'
                    ),
                )
            return {
                'path': path,
                'size': size,
                'content': text[:MAX_FILE_CHARS],
                'truncated': True,
                'note': (
                    f'file is {size:,} bytes, above the '
                    f'{PAGING_MAX_BYTES // (1024 * 1024)} MB paging '
                    'limit — showing the head; the raw URL serves all '
                    'of it'
                ),
            }
        return await asyncio.to_thread(
            file_result,
            ctx,
            path=path,
            abs_path=raw.path,
            mime_type=raw.media_type,
            # The dispatcher clamps offset/limit into the declared
            # range; the defaults page the first window.
            offset=args.get('offset') or 0,
            limit=args.get('read_limit') or DEFAULT_PAGE_CHARS,
            download_path=(f'/api/workspace/file/raw?path={quote(path)}'),
        )

    if action == 'write':
        content = args.get('content')
        if not isinstance(content, str) or not content.strip():
            raise ToolError(
                'content is required for action=write',
                guide=GUIDE_TROUBLESHOOTING,
            )
        result = await call_route(
            workspace_route.write_file,
            path=path,
            body=FileWriteRequest(content=content),
            # An external agent is no task: the catalog-run write rules
            # (app/knowledge_contract.py) never apply to it.
            task_id=None,
            db=ctx.db,
            _user=ctx.user,
        )
        return result

    if action == 'delete':
        # An external agent is no task: the agent delete rule
        # (app/workspace/agent_files.delete_error) is for task agents.
        return await call_route(
            workspace_route.delete_file,
            path=path,
            task_id=None,
            db=ctx.db,
            _user=ctx.user,
        )

    if action == 'history':
        # The dispatcher clamps `max_count` into the schema's 1..200.
        max_count = args.get('max_count') or 50
        return await call_route(
            workspace_route.file_history,
            path=path,
            max_count=max_count,
            _user=ctx.user,
        )

    if action == 'version':
        commit = require(args, 'commit')
        result = await call_route(
            workspace_route.file_version,
            path=path,
            commit=commit,
            _user=ctx.user,
        )
        content, truncated = trim(result['content'], MAX_FILE_CHARS)
        return {
            'path': path,
            'commit': commit,
            'content': content,
            'truncated': truncated,
        }

    if action == 'reset':
        commit = require(args, 'commit')
        return await call_route(
            workspace_route.reset_file,
            body=FileResetRequest(path=path, commit=commit),
            _user=ctx.user,
        )

    raise ToolError(
        f'Unhandled action {action!r}', guide=GUIDE_TROUBLESHOOTING
    )  # pragma: no cover
