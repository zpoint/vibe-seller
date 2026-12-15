"""The task-adjacent operator tools: the debug log, the output files,
and the image-generation confirm gate.

Split out of ``tools.py`` alongside the other tool families; the
contract they follow is documented there. Three tools:

* ``get_task_log`` — every conversation message of a run (paginated),
  for debugging a run the summaries cannot explain.
* ``task_files`` — the files a task produced: list them, read one
  (inline text, or a download URL / base64 blob), or get the ZIP URL.
* ``image_request`` — see and resolve the confirm card a task agent's
  image-generation proposal is parked on.
"""

import asyncio
import mimetypes
import os
from urllib.parse import quote

from fastapi import HTTPException

from app import signed_downloads, vision_catalog
from app.agent_mcp.files import (
    DEFAULT_PAGE_CHARS,
    IMAGES_KEY,
    MAX_IMAGE_BLOCK_BYTES,
    MAX_PAGE_CHARS,
    MAX_REPLY_IMAGE_BYTES,
    absolute_url,
    as_upload_file,
    decode_uploads,
    file_result,
    image_block,
    validated_task_path,
)
from app.agent_mcp.paging import budgeted_page
from app.agent_mcp.registry import schema, tool
from app.agent_mcp.support import (
    GUIDE_TROUBLESHOOTING,
    MAX_TEXT_CHARS,
    TERMINAL_STATUSES,
    ErrorCode,
    McpContext,
    ToolError,
    call_route,
    require,
    task_not_found,
    trim,
)
from app.models.task import Task
from app.routers import (
    tasks as tasks_route,
    tasks_conversation as conversation_route,
    tasks_files as tasks_files_route,
    vision as vision_route,
)

# get_task_log pagination: the default page and its ceiling. A debug
# log exists to be paged through, not dumped.
DEFAULT_LOG_LIMIT = 100
MAX_LOG_LIMIT = 500

# task_files on a task whose workspace has not appeared yet: how long
# to wait before trying again (the task is still running; the files
# are coming).
FILES_NOT_READY_RETRY_AFTER_S = 5


@tool(
    'get_task_log',
    'The debug log for one task: every conversation message the run '
    'recorded (user, assistant, tool calls and their results, notices), '
    'oldest first, paginated with offset/limit — what the UI shows in '
    'debug mode. Use when get_task is not enough — a run that failed '
    'mid-way, or a result you cannot explain from the summary.',
    schema(
        {
            'task_id': {'type': 'string', 'description': 'The task id.'},
            'offset': {
                'type': 'integer',
                'minimum': 0,
                'description': 'Skip this many messages (default 0).',
            },
            'limit': {
                'type': 'integer',
                'minimum': 1,
                'maximum': MAX_LOG_LIMIT,
                'description': (
                    'How many messages to return '
                    f'(default {DEFAULT_LOG_LIMIT}, max {MAX_LOG_LIMIT}). '
                    'A page also stops at a size budget, so it may hold '
                    'fewer — follow next_offset either way.'
                ),
            },
        },
        required=['task_id'],
    ),
    # Served until v0.4.3 (removed in #414 when the step pipeline
    # went away); five installs still send it from cached schemas.
    retired_args={
        'messages_limit': ('messages_limit is no longer used; use limit')
    },
    annotations={'readOnlyHint': True},
)
async def get_task_log(ctx: McpContext, args: dict) -> dict:
    task_id = require(args, 'task_id')
    # The dispatcher clamps offset/limit into the schema's declared
    # range, so what arrives is already offset >= 0 and limit in
    # 1..MAX_LOG_LIMIT.
    offset = args.get('offset') or 0
    limit = args.get('limit') or DEFAULT_LOG_LIMIT

    # The task row itself is read through the same route get_task uses,
    # so a missing task answers the same way here.
    task = await call_route(
        tasks_route.get_task, task_id, db=ctx.db, _user=ctx.user
    )
    messages = await call_route(
        conversation_route.get_task_messages, task_id, db=ctx.db, _user=ctx.user
    )

    # A page is bounded by MESSAGE COUNT (limit) and by SIZE: a page
    # stops before crossing the character budget, so one page can
    # never outgrow a client's tool-output limit and get spilled to a
    # file the model has to grep (M6b's observed workaround). A page
    # always carries at least one message; a single message larger
    # than the whole budget is served trimmed, and says so.
    page, next_offset = budgeted_page(
        messages, offset, limit, lambda m: len(m.get('content') or '')
    )
    trimmed_single = False
    rendered = []
    for m in page:
        content, cut = trim(m['content'], MAX_TEXT_CHARS)
        if cut:
            trimmed_single = True
        rendered.append({
            'id': m['id'],
            'role': m['role'],
            'content': content,
            'created_at': m['created_at'],
        })
    result = {
        'task_id': task.id,
        'title': task.title,
        'status': task.status,
        'error': task.error,
        'messages': rendered,
        'messages_total': len(messages),
        'offset': offset,
        # How to get the next page (None: this was the last). A page
        # may hold FEWER messages than `limit` asked for — the size
        # budget decided; keep calling with next_offset.
        'next_offset': next_offset,
        'truncated': next_offset is not None,
    }
    if trimmed_single:
        result['note'] = (
            'One or more messages exceed the per-message trim and were '
            'cut — read the task transcript in the UI for the full text.'
        )
    return result


def _files_not_ready(task_id: str, status) -> ToolError:
    """The not_ready answer for a task whose workspace is still to come.

    Observed live (PostHog): agents call ``task_files`` in parallel
    bursts while the task is still running, before its workspace
    exists, and the route 404 read as a dead end. The honest answer
    is "not yet" — with the wait that ends when the files can exist.
    """
    return ToolError(
        f"The task's files are not ready yet — its workspace has not "
        f'been created (the task is {status}). Wait for it to '
        'finish, then list the files again.',
        code=ErrorCode.NOT_READY,
        retry_after_s=FILES_NOT_READY_RETRY_AFTER_S,
        next_step={'tool': 'wait_task', 'args': {'task_id': task_id}},
    )


def _workspace_exists(task_id: str) -> bool:
    """Whether the task's on-disk workspace dir is there (metadata)."""
    return (tasks_files_route._TASKS_DIR / task_id).is_dir()


@tool(
    'task_files',
    'The files a task produced — the OUTCOME of a download or export '
    'job: after wait_task reports the run finished, list them here, '
    'and report figures only from what you read. action=list names '
    'them, each with a short-lived SIGNED download URL — fetching '
    'that URL with your shell (curl -o) is how the FILE reaches the '
    "user's machine; action=read returns one file's CONTENT for "
    'analysing or quoting (text paged inline; an image is SHOWN as '
    'an image content block — a large one as a downscaled preview, '
    'with the original as base64 when it fits; other binaries as a '
    'signed download URL plus base64 when small) — reading is NOT '
    'downloading: "downloaded" means the url was fetched (curl -o) '
    "and the file exists on the user's machine; if you cannot save "
    'files, hand over the short-lived url and say THAT, not '
    '"downloaded"; action=zip_url returns a signed URL that '
    'downloads everything as one ZIP — the channel for handing over '
    'several files. The signed '
    'URLs work with a plain GET — no token needed — and expire '
    '(~15 min); call task_files again for a fresh one. Download a '
    'document (PDF, docx, xlsx) and read it with your own tools; the '
    'server does not parse them. Omit action to list.',
    schema(
        {
            'task_id': {'type': 'string', 'description': 'The task id.'},
            'action': {
                'type': 'string',
                'enum': ['list', 'read', 'zip_url'],
                'default': 'list',
                'description': 'What to do (default list).',
            },
            'path': {
                'type': ['string', 'null'],
                'description': (
                    'The file to read, relative to the task workspace '
                    '(required for action=read).'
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
                'maximum': MAX_PAGE_CHARS,
                'description': (
                    'read only: page size in characters (default '
                    f'{DEFAULT_PAGE_CHARS}, max {MAX_PAGE_CHARS}). The '
                    'answer states total_chars and next_offset — page '
                    'through them to read a text file to its end.'
                ),
            },
        },
        required=['task_id'],
    ),
    annotations={'readOnlyHint': True},
)
async def task_files(ctx: McpContext, args: dict) -> dict:
    task_id = require(args, 'task_id')
    # A bare "what did it produce?" call means list — the same
    # default read_knowledge gives a bare path-less call.
    action = args.get('action') or 'list'

    # The task row is read here so every action answers a missing
    # task the same way: not_found with the listing that names real
    # ids (a deleted task's lingering directory is not a listing).
    task = await ctx.db.get(Task, task_id)
    if not task:
        raise task_not_found(task_id)
    # A non-terminal task whose workspace has not appeared yet owes
    # its files LATER — not_ready, not a 404 dead end (see
    # ``_files_not_ready``). A terminal one simply has none.
    files_pending = (
        task.status not in TERMINAL_STATUSES and not _workspace_exists(task_id)
    )

    if action == 'list':
        if files_pending:
            raise _files_not_ready(task_id, task.status)
        files = await call_route(
            tasks_files_route.list_task_files, task_id, _user=ctx.user
        )
        entries = []
        expires_at = 0
        for entry in files:
            name = entry['name']
            query, expires_at = signed_downloads.signed_download_path(
                ctx.user.id, task_id, name
            )
            entries.append({
                **entry,
                'url': absolute_url(
                    ctx, f'/api/tasks/{task_id}/files/{quote(name)}{query}'
                ),
            })
        return {
            'task_id': task_id,
            'files': entries,
            'url_expires_at': signed_downloads.expires_at_iso(expires_at),
            'note': (
                'Each url is signed for a plain GET (no token) until '
                'url_expires_at; call task_files again for fresh ones.'
            ),
        }

    if action == 'read':
        path = validated_task_path(args.get('path'))
        if files_pending:
            raise _files_not_ready(task_id, task.status)
        try:
            response = await call_route(
                tasks_files_route.download_task_file,
                task_id,
                path,
                _user=ctx.user,
            )
        except HTTPException as exc:
            if exc.status_code == 404:
                # A terminal task keeps its workspace; a missing file
                # there is a wrong path, and the listing names the
                # real ones.
                raise ToolError(
                    f'No file {path!r} in this task.',
                    code=ErrorCode.NOT_FOUND,
                    next_step={
                        'tool': 'task_files',
                        'args': {'task_id': task_id},
                    },
                ) from exc
            raise
        # The signature covers the path AS VALIDATED (the raw form the
        # route decodes back out of the URL), so it is minted from
        # `path`, not its quoted spelling.
        query, expires_at = signed_downloads.signed_download_path(
            ctx.user.id, task_id, path
        )
        # Percent-encoded like the workspace branch: a filename with
        # '?' or '#' would otherwise truncate the URL at the first
        # delimiter. '/' stays a separator (quote's default safe set).
        download_path = f'/api/tasks/{task_id}/files/{quote(path)}{query}'
        # File reads and an image preview's Pillow decode block: keep
        # them off the event loop (SSE streams share it).
        result = await asyncio.to_thread(
            file_result,
            ctx,
            path=path,
            abs_path=response.path,
            # The file's own type, not the served one: the route serves
            # anything that is not an inline-safe type as octet-stream
            # (app.uploads.serve_file), which would hide that a .xlsx
            # is a spreadsheet.
            mime_type=(
                mimetypes.guess_type(path)[0] or 'application/octet-stream'
            ),
            # The dispatcher clamps offset/limit into the declared
            # range; the defaults page the first window.
            offset=args.get('offset') or 0,
            limit=args.get('read_limit') or DEFAULT_PAGE_CHARS,
            download_path=download_path,
        )
        if isinstance(result, dict) and result.get('encoding') == 'url':
            result['url_expires_at'] = signed_downloads.expires_at_iso(
                expires_at
            )
            result['download_note'] = (
                'The url is signed for a plain GET (no token) until '
                'url_expires_at — download it and read it with your own '
                'tools; call task_files(action=read) again for a fresh '
                'one.'
            )
        elif isinstance(result, dict) and result.get('content') is not None:
            # Reading is not downloading: a live agent once pasted this
            # content into the chat, handed over the url, and reported
            # the file as downloaded. The FILE reaches the user's
            # machine only when something fetches the url — say so at
            # the point of temptation, not only in the playbook.
            result['url'] = absolute_url(ctx, download_path)
            result['url_expires_at'] = signed_downloads.expires_at_iso(
                expires_at
            )
            result['note'] = (
                "This is the file's content, for reading and quoting. To "
                'give the user the file itself, download the url with '
                'your shell (curl -o) and tell them the local path. If '
                'you cannot save files, give them the url to open NOW '
                '(it is short-lived) — either way, do not call the file '
                'downloaded unless it exists on their machine.'
            )
        return result

    if action == 'zip_url':
        # The route builds (and validates the task dir for) the exact
        # archive the URL serves. Called directly, its cleanup
        # BackgroundTask never runs (nothing sends the response), so
        # the temp file is removed here — the URL re-builds it on
        # demand, exactly as the UI's download link does.
        if files_pending:
            raise _files_not_ready(task_id, task.status)
        try:
            response = await call_route(
                tasks_files_route.download_task_files_zip,
                task_id,
                _user=ctx.user,
            )
        except HTTPException as exc:
            if exc.status_code == 404:
                raise ToolError(
                    'The task has no files to zip — its workspace is '
                    'empty or gone.',
                    code=ErrorCode.NOT_FOUND,
                    next_step={
                        'tool': 'task_files',
                        'args': {'task_id': task_id},
                    },
                ) from exc
            raise
        tmp = getattr(response, 'path', None)
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        query, expires_at = signed_downloads.signed_download_path(
            ctx.user.id, task_id, signed_downloads.ZIP_MARKER
        )
        return {
            'task_id': task_id,
            'url': absolute_url(ctx, f'/api/tasks/{task_id}/files-zip{query}'),
            'url_expires_at': signed_downloads.expires_at_iso(expires_at),
            'note': (
                'The url is signed for a plain GET (no token) until '
                'url_expires_at; call task_files(action=zip_url) again '
                'for a fresh one.'
            ),
        }

    raise ToolError(
        f'Unknown action {action!r} — accepted: list, read, zip_url',
        next_step={
            'tool': 'task_files',
            'args': {'task_id': task_id, 'action': 'list'},
        },
    )


# The card fields an operator needs to decide. The full catalog is
# dropped from the compact block (wait_task carries it in trimmed
# form); image_request(action=get) returns the whole card. The card's
# own optional label (``kind``: "main"/"infographic"/…) is renamed
# ``image_kind`` here so the pending block's ``kind`` can stay the
# DISCRIMINATOR (``image_confirm``).
_IMAGE_CARD_FIELDS = (
    'request_id',
    'prompt',
    'model',
    'reference_images',
    'output_name',
)


def compact_image_card(card: dict) -> dict:
    """The pending-card fields wait_task reports (models → ids only)."""
    compact = {field: card.get(field) for field in _IMAGE_CARD_FIELDS}
    compact['image_kind'] = card.get('kind')
    models = card.get('models') or []
    compact['models'] = [m.get('id') for m in models if m.get('id')]
    return compact


# A confirm card may carry this many references; more is a mistake,
# and every one shown costs an image block in the reply. The route
# enforces the same cap (``vision.MAX_CARD_REFERENCES``).
MAX_CARD_REFERENCES = vision_route.MAX_CARD_REFERENCES
# Below this much budget left, a further image is not even attempted.
MIN_SHOWN_IMAGE_BYTES = 32 * 1024


def _task_ref_path(task_id: str, ref: str):
    """The on-disk file for a workspace-relative reference, or None.

    Same confinement as the generator (``vision._resolve_reference``):
    resolved, and still inside this task's directory.
    """
    if not isinstance(ref, str) or ref.startswith(('http://', 'https://')):
        return None
    task_dir = (vision_route._TASKS_DIR / task_id).resolve()
    local = (task_dir / ref).resolve()
    if not local.is_relative_to(task_dir) or not local.is_file():
        return None
    return local


def _show_references(task_id: str, refs: list) -> tuple[list, list]:
    """``(reference entries, image blocks)`` for a card's references.

    Workspace files are SHOWN; a remote URL is listed, never fetched by
    the server (that would be an SSRF hop) — the client can open it.
    All blocks share :data:`MAX_REPLY_IMAGE_BYTES`: the client forwards
    this reply to its model, whose request has a ceiling, so once the
    budget runs low images shrink to previews and then are only listed.
    Blocking (file I/O, Pillow) — run it in a thread.
    """
    entries, images = [], []
    budget = MAX_REPLY_IMAGE_BYTES
    for ref in (refs or [])[:MAX_CARD_REFERENCES]:
        entry = {'ref': ref}
        local = _task_ref_path(task_id, ref)
        if local is None:
            if isinstance(ref, str) and ref.startswith(('http://', 'https://')):
                entry['url'] = ref
            else:
                entry['not_shown'] = 'not a file in this task'
        elif budget < MIN_SHOWN_IMAGE_BYTES:
            # Spent: don't open (let alone decode) what can't be shown.
            entry['not_shown'] = 'reply image budget spent; use task_files'
        else:
            block = image_block(
                local, max_bytes=min(MAX_IMAGE_BLOCK_BYTES, budget)
            )
            if block is not None:
                budget -= len(block['data']) * 3 // 4
                images.append({k: block[k] for k in ('data', 'mime_type')})
                entry['shown'] = len(images)  # 1-based image number
            else:
                entry['not_shown'] = (
                    'not a viewable image here (type, size or decoding)'
                    '; task_files can still download it'
                )
        entries.append(entry)
    return entries, images


def _confirm_model(
    card: dict, requested: str, task_id: str
) -> tuple[str, str | None]:
    """The card model to confirm, or a ToolError naming the valid ones.

    The route silently keeps the agent's proposal for an id outside the
    card — fine for a stale browser card, wrong for an operator who
    asked for something specific and would never hear it was ignored.
    A retired id (``gpt-image-2-2k``) maps to its successor, said so.
    """
    ids = [m.get('id') for m in card.get('models') or [] if m.get('id')]
    if requested in ids:
        return requested, None
    mapped = vision_catalog.retired_successor(requested)
    if mapped in ids:
        return mapped, f'{requested} was retired; confirmed {mapped} instead.'
    raise ToolError(
        f'Unknown model {requested!r} for this card. Choose one of: '
        + ', '.join(ids),
        next_step={
            'tool': 'image_request',
            'args': {'task_id': task_id, 'action': 'get'},
        },
    )


async def _collect_references(
    ctx: McpContext, task_id: str, args: dict, existing: int
):
    """References the operator adds on confirm, as the card's own
    "add reference" does: workspace paths, URLs, or uploaded images
    (saved through the SAME upload route the card posts to).

    Everything is validated — count included, against the card's
    ``existing`` references — BEFORE an upload is written. Returns
    ``(added references, paths this call uploaded)``; the uploads are
    removed again if a later upload or the confirm itself fails."""
    paths = args.get('add_references') or []
    uploads = decode_uploads(args.get('reference_uploads') or [])
    total = existing + len(paths) + len(uploads)
    if total > MAX_CARD_REFERENCES:
        raise ToolError(
            f'A card takes at most {MAX_CARD_REFERENCES} reference images '
            f'in total; this one has {existing} and you added '
            f'{len(paths) + len(uploads)}.',
            guide=GUIDE_TROUBLESHOOTING,
        )
    for filename, mime_type, _ in uploads:
        if not mime_type.startswith('image/'):
            raise ToolError(
                f'reference_uploads: {filename} is {mime_type}, not an image',
                guide=GUIDE_TROUBLESHOOTING,
            )
    added: list[str] = []
    uploaded: list[str] = []
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip():
            raise ToolError(
                'add_references entries must be strings',
                guide=GUIDE_TROUBLESHOOTING,
            )
        ref = raw.strip()
        if ref.startswith(('http://', 'https://')):
            added.append(ref)
            continue
        ref = validated_task_path(ref)
        if _task_ref_path(task_id, ref) is None:
            raise ToolError(
                f'add_references: {ref!r} is not a file in this task — '
                'list them with task_files(action=list)',
                code=ErrorCode.NOT_FOUND,
                next_step={'tool': 'task_files', 'args': {'task_id': task_id}},
            )
        added.append(ref)
    try:
        for filename, mime_type, data in uploads:
            saved = await call_route(
                vision_route.upload_reference,
                task_id,
                as_upload_file(filename, mime_type, data),
                current_user=ctx.user,
            )
            added.append(saved['path'])
            uploaded.append(saved['path'])
    except BaseException:
        _remove_uploads(task_id, uploaded)
        raise
    return added, uploaded


def _remove_uploads(task_id: str, paths: list[str]) -> None:
    """Delete uploads this call wrote, when the call did not land."""
    for rel in paths:
        local = _task_ref_path(task_id, rel)
        if local is not None:
            local.unlink(missing_ok=True)


@tool(
    'image_request',
    'See and resolve the image-generation confirm card a task agent is '
    'parked on: the agent proposed an image (prompt, model) and the '
    'server is WAITING for a human decision. action=get shows the card '
    '— prompt, the proposed model, every selectable model with its '
    'per-image price, and the reference images themselves (as images). '
    'action=confirm approves it, optionally with an edited prompt, a '
    'different model (one of the card ids), and extra reference images '
    '(task files, URLs, or uploads); action=cancel refuses it. To '
    'answer in words instead (e.g. "make it brighter"), send_message '
    'retires the card and the agent replies. The finished image lands '
    "in the task's generated_images/ — task_files(action=read) shows "
    'it; action=zip_url downloads everything. A card is a checkpoint: '
    'show it to your user unless they already told you to proceed.',
    schema(
        {
            'task_id': {'type': 'string', 'description': 'The task id.'},
            'action': {
                'type': 'string',
                'enum': ['get', 'confirm', 'cancel'],
                'description': 'What to do with the card.',
            },
            'request_id': {
                'type': ['string', 'null'],
                'description': (
                    'From action=get. Omit to use the card the task is '
                    'holding right now.'
                ),
            },
            'prompt': {
                'type': ['string', 'null'],
                'description': (
                    'confirm only: an edited prompt (your user may '
                    'change what was proposed).'
                ),
            },
            'model': {
                'type': ['string', 'null'],
                'description': (
                    "confirm only: a model id from the card's models "
                    '(an unknown id is an error, not silently ignored).'
                ),
            },
            'add_references': {
                'type': ['array', 'null'],
                'items': {'type': 'string'},
                'description': (
                    'confirm only: extra reference images — paths of '
                    'files already in the task (task_files list) or '
                    'http(s) URLs.'
                ),
            },
            'reference_uploads': {
                'type': ['array', 'null'],
                'items': {
                    'type': 'object',
                    'properties': {
                        'filename': {'type': 'string'},
                        'mime_type': {'type': 'string'},
                        'content_base64': {'type': 'string'},
                    },
                    'required': ['filename', 'mime_type', 'content_base64'],
                },
                'description': (
                    'confirm only: reference images to upload from your '
                    'side (e.g. a product photo your user gave you).'
                ),
            },
        },
        required=['task_id', 'action'],
    ),
)
async def image_request(ctx: McpContext, args: dict) -> dict:
    task_id = require(args, 'task_id')
    action = require(args, 'action')

    # The task row is read here so a missing task answers not_found
    # with the listing that names real ids — the pending-card route
    # alone would answer "no card" for a task that does not exist.
    if not await ctx.db.get(Task, task_id):
        raise task_not_found(task_id)

    pending = await call_route(
        vision_route.get_pending_image_request,
        task_id,
        current_user=ctx.user,
    )

    if action == 'get':
        if not pending.get('pending'):
            return {
                'task_id': task_id,
                'pending': False,
                'note': (
                    'No image request is waiting. The task may still be '
                    'working; wait_task reports one the moment it appears.'
                ),
            }
        entries, images = await asyncio.to_thread(
            _show_references, task_id, pending.get('reference_images') or []
        )
        out = {'task_id': task_id, 'pending': True, **pending}
        out['references'] = entries
        if images:
            out[IMAGES_KEY] = images
        return out

    if action not in ('confirm', 'cancel'):
        raise ToolError(
            f'Unknown action {action!r} — accepted: get, confirm, cancel',
            next_step={
                'tool': 'image_request',
                'args': {'task_id': task_id, 'action': 'get'},
            },
        )

    request_id = args.get('request_id') or pending.get('request_id')
    if not request_id or not pending.get('pending'):
        raise ToolError(
            'No pending image request for this task — call '
            'image_request(action=get) first.',
            code=ErrorCode.CONFLICT,
            next_step={
                'tool': 'image_request',
                'args': {'task_id': task_id, 'action': 'get'},
            },
        )
    if request_id != pending.get('request_id'):
        raise ToolError(
            f'Card {request_id} is no longer pending — the task now holds '
            f'{pending.get("request_id")}; call image_request(action=get).',
            code=ErrorCode.CONFLICT,
            next_step={
                'tool': 'image_request',
                'args': {'task_id': task_id, 'action': 'get'},
            },
        )
    body: dict = {'request_id': request_id, 'action': action}
    notes = []
    if action == 'confirm':
        # Only pass the edits the caller actually made: an explicit
        # null must not override the proposed prompt.
        if isinstance(args.get('prompt'), str) and args['prompt'].strip():
            body['prompt'] = args['prompt'].strip()
        if isinstance(args.get('model'), str) and args['model'].strip():
            body['model'], note = _confirm_model(
                pending, args['model'].strip(), task_id
            )
            if note:
                notes.append(note)
        added, uploaded = await _collect_references(
            ctx, task_id, args, len(pending.get('reference_images') or [])
        )
        if added:
            body['added_references'] = added
    else:
        uploaded = []
    try:
        await call_route(
            vision_route.confirm_task_image,
            task_id,
            body,
            current_user=ctx.user,
        )
    except BaseException:
        # The card was superseded/resolved meanwhile: nothing will ever
        # read what this call uploaded.
        _remove_uploads(task_id, uploaded)
        raise
    out = {
        'task_id': task_id,
        'ok': True,
        'action': action,
        'request_id': request_id,
        'note': (
            'The decision was delivered; the task agent continues with '
            'it. Follow the task with wait_task; the image lands in '
            'generated_images/ (task_files shows it).'
        ),
    }
    if action == 'confirm':
        out['model'] = body.get('model') or pending.get('model')
        if body.get('added_references'):
            out['added_references'] = body['added_references']
    if notes:
        out['notes'] = notes
    return out
