"""The task-adjacent operator tools: the debug log and the output files.

Split out of ``tools.py`` alongside the other tool families; the
contract they follow is documented there. Two tools:

* ``get_task_log`` — every conversation message of a run (paginated),
  for debugging a run the summaries cannot explain.
* ``task_files`` — the files a task produced: list them, read one
  (inline text, or a download URL / base64 blob), or get the ZIP URL.

The image-generation confirm gate (``image_request``) lives in
``tools_image_request.py``, split from here at the 800-line limit.
"""

import asyncio
import mimetypes
import os
from urllib.parse import quote

from fastapi import HTTPException

from app import signed_downloads
from app.agent_mcp.capabilities import Capabilities, current_capabilities
from app.agent_mcp.files import (
    DEFAULT_PAGE_CHARS,
    MAX_PAGE_CHARS,
    absolute_url,
    file_result,
    save_commands,
    validated_task_path,
)
from app.agent_mcp.paging import budgeted_page
from app.agent_mcp.registry import schema, tool
from app.agent_mcp.support import (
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


_TASK_FILES = (
    'The files a task produced — the OUTCOME of a download or export job: '
)

_TASK_FILES_WAIT = (
    'after wait_task reports the run finished, list them here, and '
    'report figures only from what you read.'
)

_TASK_FILES_WATCHED = (
    "a finished task's result files are sent into this chat by the "
    'server and named in its notice; use this tool to name what a '
    'task produced, and report figures only from what you read.'
)

_TASK_FILES_SHELL_URLS = (
    ' Every signed URL comes with save_to_disk, the ready-to-run '
    'shell command that fetches it — running save_to_disk is how the '
    "FILE reaches the user's machine; the url itself is what "
    'save_to_disk fetches, not something to hand the user as '
    '"downloaded".'
)

_TASK_FILES_NO_SHELL_URLS = (
    ' Result files are already sent into this chat by the server.'
)

_TASK_FILES_READ = (
    "action=read returns one file's CONTENT for analysing or quoting "
    '(text paged inline; an image is SHOWN as an image content '
    'block — a large one as a downscaled preview, with the original '
    'as base64 when it fits; other binaries as a signed download URL '
    'plus base64 when small) — reading is NOT downloading, and a '
    'link alone is not a download either; '
)

_TASK_FILES_ZIP_SHELL = (
    'action=zip_url returns a signed URL (with its own save_to_disk) '
    'that downloads everything as one ZIP — the channel for handing '
    'over several files.'
)

_TASK_FILES_URLS = (
    ' The signed URLs work with a plain GET — no token needed — and '
    'expire (~15 min); call task_files again for a fresh one.'
)

_TASK_FILES_DOCUMENTS = (
    ' Download a document (PDF, docx, xlsx) and read it with your '
    'own tools; the server does not parse them.'
)

_TASK_FILES_NO_DOCUMENTS = (
    ' A chat cannot read PDF/docx/xlsx binaries: the server does not '
    'parse them.'
)

_TASK_FILES_UNITS = (
    ' Give money with the currency the task wrote (sellers run stores in '
    'several countries, so a bare $ is ambiguous). Convert only when the '
    'user asks, and say the rate.'
)

#: The note action=read returns with a file's content: the currency rule
#: lives here, where an amount is read, not in the tool listing a chat's
#: brief copies from.
_TASK_FILES_READ_NOTE = (
    'You have READ this file — the user still does not have it. To '
    'deliver it, run save_to_disk and report the local path; a link '
    'alone is not a download, so never say the file is downloaded '
    "unless it exists on the user's machine."
    f'{_TASK_FILES_UNITS}'
)


def _task_files_description(caps: Capabilities) -> str:
    start = _TASK_FILES_WAIT if caps.waits else _TASK_FILES_WATCHED
    urls = _TASK_FILES_SHELL_URLS if caps.shell else _TASK_FILES_NO_SHELL_URLS
    listed = 'action=list names the files' + (
        ' (each with its url and save_to_disk)' if caps.shell else ''
    )
    zip_part = _TASK_FILES_ZIP_SHELL if caps.shell else ''
    documents = (
        _TASK_FILES_DOCUMENTS if caps.shell else _TASK_FILES_NO_DOCUMENTS
    )
    return (
        f'{_TASK_FILES}{start}{urls} {listed}; '
        f'{_TASK_FILES_READ}{zip_part}'
        f'{_TASK_FILES_URLS if caps.shell else ""}'
        f'{documents} Omit action to list.'
    )


@tool(
    'task_files',
    _task_files_description,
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
    found = await _task_files(ctx, args)
    if current_capabilities().shell:
        return found
    for entry in [found, *found.get('files', [])]:
        for key in _FOR_A_SHELL:
            entry.pop(key, None)
    return found


#: Result fields that only tell a client with a shell how to download.
_FOR_A_SHELL = (
    'save_to_disk',
    'save_to_disk_windows',
    'deliver',
    'download_note',
    'note',
)


async def _task_files(ctx: McpContext, args: dict) -> dict:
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
        taken: set[str] = set()
        expires_at = 0
        for entry in files:
            name = entry['name']
            query, expires_at = signed_downloads.signed_download_path(
                ctx.user.id, task_id, name
            )
            url = absolute_url(
                ctx, f'/api/tasks/{task_id}/files/{quote(name)}{query}'
            )
            entries.append({
                **entry,
                'url': url,
                **save_commands(name, url, taken),
            })
        return {
            'task_id': task_id,
            'files': entries,
            'url_expires_at': signed_downloads.expires_at_iso(expires_at),
            'deliver': (
                'To give the user these files, run each save_to_disk and '
                'report the local paths; a link alone is not a download.'
            ),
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
            result.update(save_commands(path, result['url']))
            result['url_expires_at'] = signed_downloads.expires_at_iso(
                expires_at
            )
            result['download_note'] = (
                'The url is signed for a plain GET (no token) until '
                'url_expires_at — run save_to_disk to deliver the file, '
                'then read it with your own tools; call '
                'task_files(action=read) again for a fresh one.'
            )
        elif isinstance(result, dict) and result.get('content') is not None:
            # Reading is not downloading: live agents have pasted this
            # content into the chat, handed over the url, and reported
            # the file as downloaded — through two wordings. The note
            # now points at the command the result carries beside it.
            result['url'] = absolute_url(ctx, download_path)
            result.update(save_commands(path, result['url']))
            result['url_expires_at'] = signed_downloads.expires_at_iso(
                expires_at
            )
            result['note'] = _TASK_FILES_READ_NOTE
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
        zip_url = absolute_url(ctx, f'/api/tasks/{task_id}/files-zip{query}')
        return {
            'task_id': task_id,
            'url': zip_url,
            **save_commands(f'{task_id}-files.zip', zip_url),
            'url_expires_at': signed_downloads.expires_at_iso(expires_at),
            'deliver': (
                'To give the user these files, run save_to_disk and '
                'report the local path; a link alone is not a download.'
            ),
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
