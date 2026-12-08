"""One definition of what may be uploaded, and how big.

Split out because this contract lived in three places that had already
drifted: create-task attachments capped at 10MB
(``routers/attachments.py``), chat staging at 15MB
(``routers/tasks_files.py``), and the browser hardcoding a third copy.
Same contract, different ceilings — so the same image was refused in
the New Task dialog and accepted in the chat box of the task it just
created. Import from here; do not re-declare.

The cap is served to the frontend via ``GET /api/settings``
(``max_upload_size``) so the dialog's hint text and its rejection
message are derived from this number rather than repeating it.

**Size is enforced while streaming, never after.** The previous
``content = await file.read()`` then ``len(content) > CAP`` order made
the cap useless as protection: the whole body was materialised in
memory *before* anything decided it was too big, so a client could
spend 1GB of RAM to earn a 400. Peak memory here is one chunk.
"""

from pathlib import Path
import re

from fastapi import HTTPException, UploadFile
from fastapi.responses import FileResponse

# Any file type may be uploaded: the agent reads it from the task
# workspace, and a spreadsheet or a zip is as useful to it as a photo.
# What IS restricted is how a file is SERVED back to the browser (see
# ``serve_file``): only these render inline. Everything else downloads,
# so an uploaded .html / .svg can never run script on the app origin.
INLINE_SERVE_TYPES = frozenset({
    'image/png',
    'image/jpeg',
    'image/gif',
    'image/webp',
    'application/pdf',
})

# Product detail images ("详情图") routinely run 10-30MB, which the old
# 10MB ceiling refused outright. These files are pass-through material:
# the agent receives an absolute path (see task_runner_context), not the
# bytes, so a large upload does not enter the model context.
MAX_UPLOAD_SIZE = 100 * 1024 * 1024

# The MCP attachment cap — ONE number for every way an external agent
# hands the server a file: the base64 ``attachments`` argument
# (app/agent_mcp/files.py) and the presigned upload URL
# (app/attachment_uploads.py). Deliberately NOT MAX_UPLOAD_SIZE: a UI
# multipart upload STREAMS to disk, while an MCP attachment is base64
# inside a JSON document the endpoint parses in memory — a 100 MB file
# would mean a ~137 MB JSON string and a multi-hundred-MB parse. 10 MB
# keeps one attachment at roughly 14 MB of JSON; the 64 MB endpoint
# body cap (router.MAX_BODY_BYTES) bounds a whole call. An agent with
# a larger file uses the presigned upload URL, which streams.
ATTACHMENT_MAX_UPLOAD_BYTES = 10 * 1024 * 1024

# Read granularity, and therefore the memory ceiling per upload.
_CHUNK_SIZE = 1024 * 1024

# Multipart framing (boundaries, part headers) rides along with the
# payload, so a body at exactly the cap is legitimately a little larger.
_MULTIPART_SLACK = 1024 * 1024


def human_size(num_bytes: int) -> str:
    """`104857600` -> `'100MB'`. Used in API error detail."""
    mb = num_bytes / (1024 * 1024)
    return f'{mb:.0f}MB' if mb >= 1 else f'{num_bytes}B'


def safe_suffix(filename: str | None) -> str:
    """The file's extension, lowercased and ASCII-only ('' if unusable).

    Kept so the agent (and the OS) can tell a .xlsx from a .csv; anything
    outside ``[a-z0-9]`` or implausibly long is dropped rather than
    written into a path.
    """
    suffix = Path(filename or '').suffix.lower()
    if re.fullmatch(r'\.[a-z0-9]{1,16}', suffix):
        return suffix
    return ''


def serve_file(path: Path, filename: str, media_type: str | None):
    """A ``FileResponse`` that never lets an upload render as a page.

    Only ``INLINE_SERVE_TYPES`` are served inline with their own type
    (thumbnails, the PDF viewer). Every other file is served as
    ``application/octet-stream`` with ``Content-Disposition: attachment``,
    and ``nosniff`` stops the browser from guessing its way back to HTML.
    """
    headers = {'X-Content-Type-Options': 'nosniff'}
    if media_type in INLINE_SERVE_TYPES:
        return FileResponse(
            path=str(path),
            filename=filename,
            media_type=media_type,
            content_disposition_type='inline',
            headers=headers,
        )
    return FileResponse(
        path=str(path),
        filename=filename,
        media_type='application/octet-stream',
        headers=headers,
    )


def declared_body_too_large(content_length: str | None) -> bool:
    """True when a request announces a body past the cap.

    Checked in middleware, before the multipart parser runs: by the time
    a route's dependencies are solved Starlette has already spooled the
    whole body to a temp file, so a guard at that point saves neither
    memory nor disk. A missing or unparseable header (chunked transfer)
    returns False — ``save_upload`` is the backstop.
    """
    if content_length is None:
        return False
    try:
        declared = int(content_length)
    except ValueError:
        return False
    return declared > MAX_UPLOAD_SIZE + _MULTIPART_SLACK


async def save_upload(file: UploadFile, dest: Path) -> int:
    """Stream `file` to `dest`, aborting past the cap. Returns bytes written.

    Raises 413 the moment the running total crosses the limit, and
    removes the partial file — the caller never sees a truncated
    attachment on disk.
    """
    total = 0
    try:
        with dest.open('wb') as out:
            while chunk := await file.read(_CHUNK_SIZE):
                total += len(chunk)
                if total > MAX_UPLOAD_SIZE:
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            'File too large '
                            f'(max {human_size(MAX_UPLOAD_SIZE)})'
                        ),
                    )
                out.write(chunk)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    if total == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail='Empty file')
    return total


class _BodyTooLarge(Exception):
    """Raised inside the receive channel; converted to a 413 below."""


def _is_multipart(scope) -> bool:
    for key, value in scope.get('headers', ()):
        if key == b'content-type':
            return value.lower().startswith(b'multipart/form-data')
    return False


def _content_length(scope) -> str | None:
    for key, value in scope.get('headers', ()):
        if key == b'content-length':
            return value.decode('latin-1')
    return None


async def _send_413(send) -> None:
    body = (
        b'{"detail":"File too large (max '
        + human_size(MAX_UPLOAD_SIZE).encode()
        + b')"}'
    )
    await send({
        'type': 'http.response.start',
        'status': 413,
        'headers': [
            (b'content-type', b'application/json'),
            (b'content-length', str(len(body)).encode()),
        ],
    })
    await send({'type': 'http.response.body', 'body': body})


class UploadBodyLimitMiddleware:
    """Bound an upload's body before anything buffers it.

    Pure ASGI rather than ``@app.middleware('http')`` because only the
    ``receive`` channel sees bytes before the multipart parser does.
    FastAPI awaits ``request.form()`` while solving a route's
    parameters and Starlette spools each part to a temp file on the
    way, so by the time any route code — or any ``Depends`` guard —
    runs, an unbounded body is already on disk.

    A ``Content-Length`` check alone does not close that: a chunked
    request declares no length, and ``save_upload`` bounds only MEMORY
    because the spool has already happened by then. Counting on
    ``receive`` bounds the spool itself, declared or chunked alike.

    Scoped to ``multipart/form-data``: applying it to every route would
    quietly become a global API body cap and answer a large JSON
    ``PUT`` with "File too large".

    Must be registered BEFORE ``CORSMiddleware``. Starlette's
    ``add_middleware`` inserts at the front of the list, so the last
    one added ends up outermost — and a 413 emitted outside CORS
    reaches a cross-origin caller as an opaque network error instead of
    a readable status.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not _is_multipart(scope):
            await self.app(scope, receive, send)
            return

        if declared_body_too_large(_content_length(scope)):
            await _send_413(send)
            return

        ceiling = MAX_UPLOAD_SIZE + _MULTIPART_SLACK
        seen = 0

        async def counting_receive():
            nonlocal seen
            message = await receive()
            if message['type'] == 'http.request':
                seen += len(message.get('body', b''))
                if seen > ceiling:
                    raise _BodyTooLarge
            return message

        responded = False

        async def watching_send(message):
            nonlocal responded
            if message['type'] == 'http.response.start':
                responded = True
            await send(message)

        try:
            await self.app(scope, counting_receive, watching_send)
        except _BodyTooLarge:
            # The parser was mid-read, so nothing has been sent yet in
            # every realistic case — but check, because sending a
            # second response start would break the connection.
            if not responded:
                await _send_413(send)
