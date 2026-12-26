"""File plumbing shared by the operator toolset (the A rows).

Three contracts live here so every file-shaped tool answers with the
SAME shape and the SAME limits (ops-expansion rule 4):

* **Inline vs download.** A decodable text file up to
  :data:`MAX_INLINE_BYTES` is returned inline; anything else answers
  with metadata plus an absolute download URL on this server (the
  task-file tools hand out a SHORT-LIVED SIGNED version of it, so an
  agent's shell — which holds no token — can run the GET; see
  ``app/signed_downloads.py``), and a binary up to
  :data:`MAX_BLOB_BYTES` additionally rides along as an MCP
  ``resource`` content item (base64 ``blob`` + mimeType).
* **Uploads.** Tools accept ``attachments`` as
  ``{filename, mime_type, content_base64}``, capped at
  :data:`MAX_UPLOAD_BYTES`, decoded here and handed to the SAME upload
  routes the UI posts to — as a real :class:`fastapi.UploadFile`,
  built the way FastAPI's multipart parser would build it.
* **Path confinement.** Every path argument is validated up front
  (``_validated_path`` in ``tools_workspace.py``, generalised here):
  backslashes read as ``/`` (:func:`normalise_separators`), then no
  absolute path and no ``..`` anywhere — the route's own guard stays
  as the second line.

This module registers no tools; it exists so the rules above have one
home shared by ``tools_task_files.py`` and ``tools_workspace_files.py``.
"""

import base64
import binascii
import hashlib
import io
import logging
from pathlib import Path, PurePosixPath
import posixpath
import shlex

from fastapi import UploadFile
from starlette.datastructures import Headers

from app import attachment_uploads
from app.agent_mcp.support import (
    GUIDE_TROUBLESHOOTING,
    McpContext,
    ToolError,
)
from app.chat_channels import context as chat_context
from app.uploads import ATTACHMENT_MAX_UPLOAD_BYTES

logger = logging.getLogger(__name__)

#: Key a tool result uses to hand the dispatcher pictures to SHOW; they
#: leave as MCP ``image`` content blocks, not as JSON (router.py).
IMAGES_KEY = '_images'
# around 5 MB ENCODED (Claude's API limit), so the raw ceiling is ~3/4
# of that; anything larger is downscaled for viewing — the download URL
# still serves the original.
MAX_IMAGE_BLOCK_BYTES = 3_500_000
# Longest edge of a downscaled preview: what vision models see anyway.
PREVIEW_MAX_EDGE = 1568
# Past this an image is not decoded for a preview at all (decoding a
# huge file costs memory and seconds); the URL still serves it.
MAX_PREVIEW_SOURCE_BYTES = 50 * 1024 * 1024
# All image blocks in ONE tool reply, raw bytes. A client forwards the
# reply to its model, whose request has a size ceiling; past this budget
# further images are shrunk to previews or listed without being shown.
MAX_REPLY_IMAGE_BYTES = 8 * 1024 * 1024

# Rule 4 ceilings, one definition each.
# Text at or under this size is returned inline.
MAX_INLINE_BYTES = 256 * 1024
# A binary at or under this size also rides along as a base64 blob.
MAX_BLOB_BYTES = 5 * 1024 * 1024
# A decoded upload may not exceed this — ONE number shared with the
# presigned upload path (``app.uploads.ATTACHMENT_MAX_UPLOAD_BYTES``
# owns it; see the rationale there). Base64 inflates ~4/3, so the
# ENCODED argument is rejected proportionally earlier.
MAX_UPLOAD_BYTES = ATTACHMENT_MAX_UPLOAD_BYTES
# How many attachments one tool call accepts, and the total DECODED
# bytes a call's attachments may sum to (the per-file cap alone would
# let a call stage count × cap). The total is set BELOW what the
# endpoint's 64 MB body cap allows after base64 inflation (~53 MB
# encoded), so the specific "your attachments are too big" answer
# wins over a generic body-size refusal.
MAX_ATTACHMENTS_PER_CALL = 10
MAX_ATTACHMENTS_TOTAL_BYTES = 40 * 1024 * 1024

# Text the agent is handed for one inline file. Even an inlinable file
# can be large for a context window; the existing read budget
# (``support.MAX_FILE_CHARS``) applies on top of the byte ceiling.
_TEXT_DECODINGS = ('utf-8', 'gb18030')

# ── paging (the M6 files core) ─────────
#
# A file read is an EXPLICIT, pageable contract, never a silent
# trim: the response always states ``total_chars`` and the offset
# served, and ``next_offset`` (or None) says how to continue. The
# default window matches the historical read budget, so a bare read
# behaves exactly as before — with the difference that the answer now
# says there is more and how to get it.
#
# Documents an agent cannot read from base64 (PDF, docx, xlsx) are
# NOT parsed here (M7: the user's decision) — the tools hand out a
# signed download URL and the agent parses the file with its own
# tools, which do it better than a bounded server-side extractor.

# The default page (matches support.MAX_FILE_CHARS, the historical
# read budget) and the largest page a caller may ask for.
DEFAULT_PAGE_CHARS = 8_000
MAX_PAGE_CHARS = 32_000
# Files up to this size are paged from their full decoded text. A
# larger text file keeps the bounded-preview behaviour — paging it
# would mean materialising tens of megabytes per call just to serve
# one window.
PAGING_MAX_BYTES = 2 * 1024 * 1024


def paged_text(path: str, text: str, offset: int, limit: int, **extra) -> dict:
    """The one paging contract every file-read tool answers with.

    ``offset``/``limit`` are character counts (the same unit the
    historical trim used — one unit, no line arithmetic). The window
    is pure slicing, so the same offset on the same text returns the
    same characters on every call.
    """
    window = text[offset : offset + limit]
    return {
        'path': path,
        'encoding': 'text',
        'content': window,
        'offset': offset,
        'total_chars': len(text),
        'next_offset': (offset + limit if offset + limit < len(text) else None),
        **extra,
    }


# MIME types that mean "this is text" (with ``text/*``). Anything
# else is treated as binary UNLESS it is an unknown type that decodes
# as strict UTF-8 — see :func:`_is_text_candidate` for why GB18030
# cannot be the detector.
_TEXTY_TYPES = frozenset({
    'application/json',
    'application/xml',
    'application/javascript',
    'application/yaml',
    'application/x-yaml',
    'image/svg+xml',
})


def _is_text_candidate(mime_type: str, data: bytes) -> bool:
    """Whether this file may be returned as inline text.

    The route's own MIME guess (from the filename) is the primary
    signal. For an unknown type, strict UTF-8 decodability decides —
    GB18030 CANNOT be the detector: it accepts almost every byte
    sequence, so a PNG "decodes" and would be handed to the agent as
    mojibake text. (A GB18030-only text file still reaches the agent
    through its download URL, and the workspace reader decodes it
    properly on the read path that knows to try.)
    """
    if mime_type.startswith('text/') or mime_type in _TEXTY_TYPES:
        return True
    if mime_type == 'application/octet-stream':
        try:
            data.decode('utf-8')
        except UnicodeDecodeError:
            return False
        return True
    return False


def absolute_url(ctx: McpContext, path: str) -> str:
    """An absolute URL for *path* on THIS server, as the caller sees it.

    Built from the request's own base URL, so a server behind a proxy
    answers with the host the agent already reached it on.

    TRUST MODEL (documented, deliberate): Starlette's ``base_url``
    follows the client-controlled ``Host`` header, so a caller CAN
    make the tool print ``http://<their-host>/api/...``. The URL is
    inert text — fetching it sends nothing anywhere — but an agent
    that follows it would hand its bearer to that host. Behind a
    reverse proxy the operator pins the header (proxy_set_header
    Host), which is the real fix; on a LAN deployment the Host header
    is not attacker-influenceable for a directly-connected agent. If
    this needs to be server-authoritative, a configured external base
    URL replaces ``request.base_url`` — nothing else in this function
    changes.
    """
    base = str(ctx.request.base_url).rstrip('/')
    return f'{base}{path}'


def normalise_separators(raw: str) -> str:
    """One separator convention for every path-like tool argument.

    A model client on Windows writes its native separators
    (``stores\\acme\\notes.md``); the tree it names is a server-side
    POSIX one, so the backslash is a spelling of ``/`` and nothing
    more. Converting BEFORE any confinement check keeps the check
    honest — ``knowledge/..\\data`` becomes ``knowledge/../data`` and
    the ``..`` rule still refuses it — while the caller's meaning
    ("this file") survives instead of dying on an error about
    separators. Every path validator in the toolset normalises through
    here, so a path means the same file whichever tool takes it.
    """
    return raw.strip().replace('\\', '/')


def validated_task_path(raw: object) -> str:
    """Confinement for a path INSIDE a task workspace.

    The task-file route's own guard (``_safe_task_file``: resolve, then
    require the result to sit under the task dir) stays as the second
    line; this up-front check keeps the obvious escapes out of the
    route and matches the read_knowledge rules: relative paths only,
    no ``..`` anywhere, backslashes normalised to ``/`` first (see
    :func:`normalise_separators`).
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ToolError(
            'path must be a non-empty string', guide=GUIDE_TROUBLESHOOTING
        )
    candidate = normalise_separators(raw)
    if candidate.startswith('/'):
        raise ToolError(
            'path must be relative (no leading /)',
            guide=GUIDE_TROUBLESHOOTING,
        )
    if any(part == '..' for part in candidate.split('/')):
        raise ToolError(
            'path may not contain ".."', guide=GUIDE_TROUBLESHOOTING
        )
    return posixpath.normpath(candidate)


def decode_text(data: bytes) -> str | None:
    """The file's text, if it decodes as one of the known text encodings.

    The workspace reader tries UTF-8 then GB18030 (platform exports);
    the same pair decides "text" here so a tool and the UI agree about
    what a file is. Strict both times — an ``errors='ignore'`` decode
    would accept almost any bytes and hand a binary back as mojibake
    text. (A caller decoding a BOUNDED PREFIX should slice off a few
    tail bytes first: a cut mid–multi-byte-character must not fail an
    otherwise decodable file.)
    """
    for encoding in _TEXT_DECODINGS:
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, ValueError):
            continue
    return None


def file_result(
    ctx: McpContext,
    *,
    path: str,
    abs_path,
    mime_type: str,
    download_path: str,
    offset: int = 0,
    limit: int = DEFAULT_PAGE_CHARS,
) -> dict:
    """One file, shaped by rule 4: paged text, or URL (+ blob).

    ``abs_path`` is the validated on-disk location the ROUTE resolved —
    the tool never goes looking for the file itself. ``offset`` /
    ``limit`` page the text by characters; the response always states ``total_chars`` and
    ``next_offset`` so the caller can read a file to its end.
    """
    # A route's FileResponse carries its path as a str.
    abs_path = Path(abs_path)
    size = abs_path.stat().st_size
    payload: dict = {
        'path': path,
        'size': size,
        'mime_type': mime_type,
    }
    if size <= PAGING_MAX_BYTES:
        data = abs_path.read_bytes()
        if _is_text_candidate(mime_type, data):
            text = decode_text(data)
            if text is not None:
                payload.update(paged_text(path, text, offset, limit, size=size))
                return payload
    # Too large for paging, or a binary (a document is NOT parsed
    # server-side — the agent downloads it and reads it with its own
    # tools): the URL is always there; a small binary also rides
    # along as a blob.
    payload['encoding'] = 'url'
    payload['url'] = absolute_url(ctx, download_path)
    # An image is SHOWN (an MCP image block), so the operator — or the
    # model driving it — can look at the result, not just fetch it. When
    # the block carries the ORIGINAL bytes, repeating them as a base64
    # blob would double the reply (and feed the client model megabytes
    # of base64 tokens), so it carries no blob. A downscaled preview is
    # not the file: then the original still rides along as the blob.
    shown = image_block(abs_path)
    if shown is not None:
        payload[IMAGES_KEY] = [shown]
        payload['shown_as_image'] = True
        if not shown.get('preview'):
            return payload
        payload['shown_as_preview'] = True
    if size <= MAX_BLOB_BYTES:
        data = abs_path.read_bytes()
        payload['blob'] = base64.b64encode(data).decode('ascii')
    else:
        payload['note'] = (
            f'File is larger than the {MAX_BLOB_BYTES // (1024 * 1024)} MB '
            'in-tool limit — download it from the URL instead.'
        )
    return payload


def sniff_image_type(data: bytes) -> str | None:
    """The real image type from magic bytes (kie.ai returns WEBP or
    JPEG under a ``.png`` name — the extension is not evidence)."""
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


def image_block(abs_path, max_bytes: int | None = None) -> dict | None:
    """An MCP image for ``abs_path``, or None when it is not a viewable
    image (or too big to show and no preview fits ``max_bytes``).

    Only the first bytes are read to decide whether it is an image at
    all — a 1 GB archive is never loaded to learn it is not one. An image
    within ``max_bytes`` goes as-is; a larger one (up to
    :data:`MAX_PREVIEW_SOURCE_BYTES`) is downscaled to a JPEG preview of
    at most :data:`PREVIEW_MAX_EDGE` px — enough to judge the picture,
    while the download URL keeps the full-resolution file. Blocking
    (file I/O, Pillow): call it off the event loop.
    """
    if max_bytes is None:
        max_bytes = MAX_IMAGE_BLOCK_BYTES
    path = Path(abs_path)
    try:
        size = path.stat().st_size
        with path.open('rb') as fh:
            head = fh.read(16)
    except OSError:
        return None
    mime = sniff_image_type(head)
    if mime is None:
        return None
    if size <= max_bytes:
        return {
            'data': base64.b64encode(path.read_bytes()).decode('ascii'),
            'mime_type': mime,
            'preview': False,
        }
    if size > MAX_PREVIEW_SOURCE_BYTES:
        return None
    try:
        from PIL import Image  # noqa: PLC0415 — optional dependency

        img = Image.open(path)
        img.thumbnail((PREVIEW_MAX_EDGE, PREVIEW_MAX_EDGE))
        buf = io.BytesIO()
        img.convert('RGB').save(buf, format='JPEG', quality=85)
    except Exception:  # noqa: BLE001 — no Pillow / undecodable: no preview
        logger.info('no preview for %s', abs_path, exc_info=True)
        return None
    if buf.tell() > max_bytes:
        return None
    return {
        'data': base64.b64encode(buf.getvalue()).decode('ascii'),
        'mime_type': 'image/jpeg',
        'preview': True,
    }


def decode_upload(raw: object, *, what: str = 'attachment') -> tuple:
    """Validate one ``{filename, mime_type, content_base64, sha256?}``
    entry.

    Returns ``(filename, mime_type, bytes)``. The 10 MB cap is checked
    against the DECODED size, with the encoded length as an early-out —
    a payload past the cap is refused before it is materialised, BEFORE
    anything is created around it. Any file type is accepted, the same
    as the upload routes (``app.uploads``).

    An optional ``sha256`` (hex) is verified after decoding: a model
    hand-copying base64 truncates it (measured twice in M7's live
    runs — still valid base64, silently corrupt on the server), and
    the hash turns that into a refusal the caller can act on instead
    of a corrupt file only its own diligence catches.
    """
    if not isinstance(raw, dict):
        raise ToolError(
            f'each {what} must be an object with filename, '
            'mime_type and content_base64',
            guide=GUIDE_TROUBLESHOOTING,
        )
    filename = raw.get('filename')
    mime_type = raw.get('mime_type')
    encoded = raw.get('content_base64')
    if not isinstance(filename, str) or not filename.strip():
        raise ToolError(
            f'{what} filename is required', guide=GUIDE_TROUBLESHOOTING
        )
    if not isinstance(mime_type, str) or not mime_type.strip():
        raise ToolError(
            f'{what} mime_type is required', guide=GUIDE_TROUBLESHOOTING
        )
    if not isinstance(encoded, str) or not encoded.strip():
        raise ToolError(
            f'{what} content_base64 is required', guide=GUIDE_TROUBLESHOOTING
        )
    if len(encoded) > (MAX_UPLOAD_BYTES // 3 + 4) * 4:
        raise ToolError(
            f'{what} {filename!r} exceeds the 10 MB upload limit',
            guide=GUIDE_TROUBLESHOOTING,
        )
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ToolError(
            f'{what} {filename!r} is not valid base64',
            guide=GUIDE_TROUBLESHOOTING,
        ) from exc
    if len(data) > MAX_UPLOAD_BYTES:
        raise ToolError(
            f'{what} {filename!r} exceeds the 10 MB upload limit',
            guide=GUIDE_TROUBLESHOOTING,
        )
    declared_hash = raw.get('sha256')
    if isinstance(declared_hash, str) and declared_hash.strip():
        actual = hashlib.sha256(data).hexdigest()
        if actual != declared_hash.strip().lower():
            raise ToolError(
                f'{what} {filename!r} failed its sha256 check — the '
                f'bytes hash to {actual[:16]}…, not the declared '
                f'{declared_hash.strip()[:16]}… . The base64 was '
                'likely altered or truncated in transit; when you '
                'have a shell, upload_file (a signed PUT URL) is the '
                'reliable channel',
                guide=GUIDE_TROUBLESHOOTING,
            )
    return filename.strip(), mime_type.strip(), data


def decode_uploads(raw: object) -> list[tuple]:
    """Validate a whole ``attachments`` argument (list of uploads).

    The per-entry rules come from :func:`decode_upload` (the per-file
    ceiling, the base64 shape; any file type); the CALL-level
    caps (count, total decoded bytes) live in
    :func:`attachment_problem` and are enforced at the dispatcher, so
    a tool that forgets this helper is still bounded.
    """
    if not isinstance(raw, list):
        raise ToolError(
            'attachments must be an array', guide=GUIDE_TROUBLESHOOTING
        )
    problem = attachment_problem(raw)
    if problem:
        raise ToolError(problem, guide=GUIDE_TROUBLESHOOTING)
    return [decode_upload(item) for item in raw]


def _decoded_size_estimate(encoded: str) -> int:
    """The decoded size of a base64 string, from its length alone.

    An UPPER bound (padding included), computed without decoding —
    the call-level total cap must be checkable before any of the
    payload is materialised.
    """
    return (len(encoded) // 4) * 3


def attachment_problem(raw: object) -> str | None:
    """Why an ``attachments`` argument is over the call-level caps.

    The policy, in ONE place, so every tool that accepts attachments
    (create_task, send_message, and any future one) is bounded the
    same way without each having to remember:

    * at most :data:`MAX_ATTACHMENTS_PER_CALL` entries — a hundred
      files is not a task instruction, it is a denial of service on
      the server's own memory;
    * at most :data:`MAX_ATTACHMENTS_TOTAL_BYTES` decoded in total —
      the per-file ceiling alone would let one call stage
      count × ceiling.

    The total is computed from the base64 LENGTHS (an upper bound),
    so a hostile payload is refused without being decoded.
    """
    if not isinstance(raw, list):
        return None  # the schema check reports the type problem
    if len(raw) > MAX_ATTACHMENTS_PER_CALL:
        return (
            f'attachments accepts at most {MAX_ATTACHMENTS_PER_CALL} '
            f'items (got {len(raw)})'
        )
    total = 0
    for item in raw:
        if not isinstance(item, dict):
            continue
        encoded = item.get('content_base64')
        if isinstance(encoded, str):
            total += _decoded_size_estimate(encoded)
    if total > MAX_ATTACHMENTS_TOTAL_BYTES:
        return (
            'attachments total about '
            f'{total // (1024 * 1024)} MB — the per-call ceiling is '
            f'{MAX_ATTACHMENTS_TOTAL_BYTES // (1024 * 1024)} MB'
        )
    return None


def as_upload_file(filename: str, mime_type: str, data: bytes) -> UploadFile:
    """An :class:`UploadFile` built the way FastAPI's parser would.

    The upload routes read ``file.filename``, ``file.content_type`` and
    stream ``file.read()``; constructing the object with real headers
    (instead of subclassing) means the routes cannot tell this call
    from the multipart POST the web UI makes.
    """
    return UploadFile(
        file=io.BytesIO(data),
        filename=filename,
        headers=Headers({'content-type': mime_type}),
    )


def consume_upload_files(ctx: McpContext, upload_ids) -> list[tuple]:
    """Staged presigned uploads as ``(filename, mime_type, bytes)``.

    The tool-side half of the upload flow (``app.attachment_uploads``
    owns the rules): every id must be the CALLER's own staged upload.
    Returns the same tuple shape :func:`decode_upload` does, so a
    caller can treat both channels identically. The count is capped
    at :data:`MAX_ATTACHMENTS_PER_CALL` — the same ceiling the base64
    path has.
    """
    if not isinstance(upload_ids, list):
        raise ToolError(
            'attachment_uploads must be an array', guide=GUIDE_TROUBLESHOOTING
        )
    if len(upload_ids) > MAX_ATTACHMENTS_PER_CALL:
        raise ToolError(
            f'attachment_uploads accepts at most {MAX_ATTACHMENTS_PER_CALL} '
            f'items (got {len(upload_ids)})',
            guide=GUIDE_TROUBLESHOOTING,
        )
    try:
        staged = attachment_uploads.consume_uploads(ctx.user.id, upload_ids)
    except attachment_uploads.UploadError as exc:
        raise ToolError(
            _with_staged_files(exc.message),
            guide=GUIDE_TROUBLESHOOTING,
        ) from exc
    return [
        (item['filename'], item['mime_type'], item['data']) for item in staged
    ]


def _with_staged_files(message: str) -> str:
    """*message*, plus the files a chat has staged when it has any: an
    upload id copied by hand is easy to mistype, and the notice that
    carried it is not in front of the model any more."""
    files = chat_context.staged_files()
    if not files:
        return message
    return (
        f'{message}. Files this chat has staged: {"; ".join(files)} — '
        'pass the upload_id alone in attachment_uploads.'
    )


def safe_filename(raw: str, taken: set[str]) -> str:
    """The local file name a task-produced path downloads under.

    The name comes from the task's own output (untrusted), and the
    command the client EXECUTES writes it on the user's machine:

    * only the final path component — a subfolder path must not
      create directories (or escape one);
    * never option-looking (``-rf``) and never a dotfile
      (``.zshrc`` would overwrite the user's real one) — a neutral
      numbered name instead;
    * unique within one result: two subfolders can each carry a
      ``sales.csv``, and the second becomes ``sales-2.csv``.

    *taken* is the set of names already handed out in this result;
    the chosen name is added to it.
    """
    name = PurePosixPath(raw).name
    if not name or name in ('.', '..') or name.startswith(('-', '.')):
        # Untrusted and unsafe as a local target. A numbered neutral
        # name — the fallback never keeps the original stem, so a
        # hostile name cannot smuggle itself through the dedup path.
        number = 1
        while (name := f'file-{number}') in taken:
            number += 1
    elif name in taken:
        stem = PurePosixPath(name).stem or 'file'
        suffix = PurePosixPath(name).suffix
        number = 2
        while (name := f'{stem}-{number}{suffix}') in taken:
            number += 1
    taken.add(name)
    return name


def save_commands(path: str, url: str, taken: set[str] | None = None) -> dict:
    """Ready-to-run shell commands that fetch *url* next to the caller.

    A signed URL sitting in a result is a trap twice observed: models
    hand the link to the user and call the file delivered. The
    COMMAND is the deliverable — run it and the file exists. Every
    result that carries a signed download URL carries these beside
    it, so the path of least resistance is the one that actually
    delivers.

    *path* is the workspace path of the file (it may name a
    subfolder); the local name is :func:`safe_filename`'s — final
    component only, safe, unique via *taken* (a fresh set when the
    caller hands out a single name). The POSIX target is prefixed
    ``./`` so the name can never read as a curl option; quoting is
    ``shlex``. The PowerShell form doubles embedded single quotes
    (its only escaping rule inside single quotes) and writes
    ``.\\<name>``.
    """
    name = safe_filename(path, taken if taken is not None else set())
    ps_name = '.\\' + name.replace("'", "''")
    ps_url = url.replace("'", "''")
    return {
        'save_to_disk': (
            f'curl -fsSL -o {shlex.quote("./" + name)} {shlex.quote(url)}'
        ),
        'save_to_disk_windows': (
            f"Invoke-WebRequest -Uri '{ps_url}' -OutFile '{ps_name}'"
        ),
    }
