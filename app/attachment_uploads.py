"""Presigned task-attachment uploads.

The mirror image of ``app/signed_downloads.py``, and the close of the
gap M7's live runs exposed: both client models hand-copied a PDF's
base64 into the ``attachments`` argument and TRUNCATED it (2072 vs
2076 chars — still valid base64, so the server silently stored a
corrupt file; only the agent's own SHA check caught it). A model
retyping bytes is the wrong channel for files. The right channel is
the one ``app/skill_uploads.py`` established for skill archives: the
bytes stream from the agent's shell to a short-lived signed URL and
never cross the LLM at all.

Flow:

1. the ``upload_file`` MCP tool mints a one-shot ``put_url`` scoped
   to user + filename + declared size + expiry (the
   :data:`DOMAIN` tag, JSON-framed payload — same shape as the
   download signatures);
2. the agent runs ``curl -fsS -X PUT --data-binary @file '<url>'`` —
   the signature IS the authorization, no token in the shell;
3. ``create_task`` / ``send_message`` reference the ``upload_id`` via
   their ``attachment_uploads`` argument; :func:`consume_uploads`
   hands the staged bytes to the SAME routes the base64 path uses,
   so both channels land in the task workspace identically.

Contracts held here, in one place:

* **Signing** — HMAC-SHA256 over ``[upload_id, user_id, filename,
  declared_size, expires_at]`` with the domain-separated key from
  :func:`app.presigned.derived_key`; constant-time compare; 15 min
  TTL (:data:`UPLOAD_TTL_SECONDS`).
* **Single use** — an ``O_CREAT|O_EXCL`` claim file decides exactly
  one streaming attempt at a time (the OS picks the winner); the
  record's status refuses a re-USE of a consumed upload.
* **Bounded staging** — the declared size is refused up front if it
  passes the ONE attachment cap
  (``app.uploads.ATTACHMENT_MAX_UPLOAD_BYTES`` — the same number the
  base64 path enforces), and the STREAM is cut the moment it passes
  the declaration, so a lying client never lands more than its claim
  plus one chunk. A per-user PENDING limit
  (:data:`PENDING_PER_USER_LIMIT`) plus the lazy sweep bound the
  staging area a looping agent can fill.
* **Verified intake** — the staged record carries the file's SHA-256
  and exact size; ``consume_uploads`` refuses another user's ids,
  expired or unconsumed ones, and says which.
* **Never logged** — the ``put_url`` is a credential like the
  download URLs; ``app/url_redact.py``'s access-log filter masks its
  ``sig=`` query, and nothing here prints it (the tool result that
  carries it is the one deliberate disclosure).
"""

import asyncio
from datetime import UTC, datetime
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import shutil
import time
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.config import DATA_DIR
from app.models.user import User
from app.presigned import derived_key
from app.uploads import ATTACHMENT_MAX_UPLOAD_BYTES

logger = logging.getLogger(__name__)

# How long a minted upload URL stays valid, and how long a record
# (and its staged bytes) outlives that before the sweep removes it.
UPLOAD_TTL_SECONDS = 900
SWEEP_GRACE_SECONDS = 3600
# How many UNCONSUMED uploads one user may have staged at a time —
# the bound on the staging area between sweeps. Named in the refusal.
PENDING_PER_USER_LIMIT = 10
# Stream granularity (and so the memory ceiling per PUT).
CHUNK_BYTES = 256 * 1024

DOMAIN = b'vibe-seller.task-upload.v2'

UPLOAD_ID_RE = re.compile(r'^[0-9a-f]{32}$')


class UploadError(Exception):
    """A refused upload: carries the HTTP status and a plain message."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


# ── Signing ─────────────────────────────────────────────────


def _signing_key() -> bytes:
    """The HMAC key for this domain (see app.presigned.derived_key)."""
    return derived_key(DOMAIN)


def _signature(
    upload_id: str,
    user_id: str,
    filename: str,
    size: int,
    expires_at: int,
) -> str:
    payload = json.dumps([upload_id, user_id, filename, size, expires_at])
    return hmac.new(
        _signing_key(), payload.encode(), hashlib.sha256
    ).hexdigest()


def _verify_signature(
    upload_id: str,
    user_id: str,
    filename: str,
    size: int,
    expires_at: int,
    signature: str,
) -> bool:
    """Constant-time check of a put_url signature (not its expiry)."""
    if not isinstance(signature, str) or not signature:
        return False
    return hmac.compare_digest(
        _signature(upload_id, user_id, filename, size, expires_at),
        signature,
    )


# ── Records and staging ────────────────────────────────────


def _uploads_dir() -> Path:
    return DATA_DIR / 'attachment-uploads'


def _upload_dir(upload_id: str) -> Path:
    """The upload's staging dir — only ever under ``attachment-uploads/``.

    The id shape is validated FIRST: ``upload_id`` arrives from a tool
    argument, and an unchecked ``../`` in it would walk out.
    """
    if not UPLOAD_ID_RE.match(upload_id or ''):
        raise UploadError(404, 'Unknown upload')
    return _uploads_dir() / upload_id


def _state_path(upload_id: str) -> Path:
    return _upload_dir(upload_id) / 'state.json'


def _bytes_path(upload_id: str) -> Path:
    return _upload_dir(upload_id) / 'file.bin'


def _load_record(upload_id: str) -> dict | None:
    try:
        data = json.loads(_state_path(upload_id).read_text('utf-8'))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


async def load_record(upload_id: str) -> dict | None:
    """The record for *upload_id* (the state file read off the loop)."""
    return await asyncio.to_thread(_load_record, upload_id)


def _save_record(record: dict) -> None:
    path = _state_path(record['upload_id'])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(record), encoding='utf-8')
    os.replace(tmp, path)


def sweep_stale() -> int:
    """Drop upload records (and staged bytes) past their lifetime.

    Called on ``begin`` and ``consume`` — the only two places that
    create state — so nothing accumulates without a daemon.
    """
    root = _uploads_dir()
    if not root.is_dir():
        return 0
    cutoff = time.time() - (UPLOAD_TTL_SECONDS + SWEEP_GRACE_SECONDS)
    removed = 0
    for entry in root.iterdir():
        try:
            record = _load_record(entry.name)
            created = (record or {}).get('created_at', 0)
            stale = record is None or float(created) < cutoff
        except (UploadError, ValueError):
            stale = True
        if stale:
            shutil.rmtree(entry, ignore_errors=True)
            removed += 1
    return removed


def _pending_count(user_id: str) -> int:
    """How many of *user_id*'s uploads still count as pending.

    A record counts while it still MATTERS: not yet past its
    ``expires_at`` (a minted-but-never-PUT upload whose URL is dead
    can never become anything — the sweep will take it — and leaving
    it in the count locked an agent that abandoned a batch out of
    ``upload_file`` for the whole TTL + grace window, observed live
    as a ~75-minute lockout after 10 abandoned mints), and not yet
    consumed (a consumed upload's bytes are gone; only its tombstone
    waits for the sweep).
    """
    root = _uploads_dir()
    if not root.is_dir():
        return 0
    now = time.time()
    count = 0
    for entry in root.iterdir():
        if not UPLOAD_ID_RE.match(entry.name):
            continue
        record = _load_record(entry.name)
        if not record or record.get('user_id') != user_id:
            continue
        if record.get('status') == 'consumed':
            continue
        try:
            expires = float(record.get('expires_at') or 0)
        except (TypeError, ValueError):
            expires = 0.0
        if expires < now:
            continue
        count += 1
    return count


def create_upload(
    user_id: str, filename: str, mime_type: str, size: int, base_url: str
) -> dict:
    """Mint a presigned single-use attachment upload, ready to ``PUT``.

    The declared *size* is part of the signature: a PUT that streams
    more than it declared is cut mid-stream (413), and a declaration
    over the attachment cap never mints at all.
    """
    sweep_stale()
    if not isinstance(filename, str) or not filename.strip():
        raise UploadError(400, 'filename is required')
    if not isinstance(mime_type, str) or not mime_type.strip():
        raise UploadError(400, 'mime_type is required')
    try:
        size = int(size)
    except (TypeError, ValueError):
        size = -1
    if size < 1:
        raise UploadError(400, 'size (the file size in bytes) is required')
    if size > ATTACHMENT_MAX_UPLOAD_BYTES:
        raise UploadError(
            413,
            f'{filename!r} is {size} bytes — the per-file attachment '
            f'cap is {ATTACHMENT_MAX_UPLOAD_BYTES} bytes',
        )
    pending = _pending_count(user_id)
    if pending >= PENDING_PER_USER_LIMIT:
        raise UploadError(
            429,
            f'You have {pending} unconsumed uploads staged (the limit '
            f'is {PENDING_PER_USER_LIMIT}); use or let them expire '
            'before minting more',
        )
    upload_id = uuid.uuid4().hex
    now = int(time.time())
    expires_at = now + UPLOAD_TTL_SECONDS
    filename = filename.strip()
    mime_type = mime_type.strip()
    record = {
        'upload_id': upload_id,
        'user_id': user_id,
        'filename': filename,
        'mime_type': mime_type,
        'declared_size': size,
        'expires_at': expires_at,
        'created_at': now,
        'status': 'pending',
        'size': None,
        'sha256': None,
    }
    _save_record(record)
    signature = _signature(upload_id, user_id, filename, size, expires_at)
    put_path = (
        f'/api/attachment-uploads/{upload_id}'
        f'?uid={user_id}&exp={expires_at}&sig={signature}'
    )
    return {
        'upload_id': upload_id,
        'put_url': f'{base_url.rstrip("/")}{put_path}',
        'put_path': put_path,
        'filename': filename,
        'mime_type': mime_type,
        'size': size,
        'expires_at': datetime.fromtimestamp(expires_at, UTC).isoformat(),
    }


async def check_put_request(request, db: AsyncSession, upload_id: str):
    """Validate a signed PUT before any body byte is read.

    Raises :class:`UploadError`; returns the record when the request
    is good. A signature in the query is judged on its own merits
    FIRST (a failed signature is a refusal, never a fallback to
    another credential the request might carry); without one, the
    ordinary cookie/bearer flow runs — same rule as the downloads.
    """
    record = await asyncio.to_thread(_load_record, upload_id)
    if record is None:
        raise UploadError(404, 'Unknown upload')
    user_id = request.query_params.get('uid', '')
    raw_expires = request.query_params.get('exp', '')
    signature = request.query_params.get('sig', '')
    try:
        expires_at = int(raw_expires)
    except (TypeError, ValueError):
        expires_at = -1
    if signature:
        if not _verify_signature(
            upload_id,
            user_id,
            record.get('filename', ''),
            int(record.get('declared_size') or 0),
            expires_at,
            signature,
        ):
            raise UploadError(403, 'Invalid upload signature')
        if expires_at < int(time.time()):
            raise UploadError(403, 'Upload URL has expired')
        user = await db.get(User, user_id)
        if user is None or not user.is_active:
            raise UploadError(403, 'Invalid upload signature')
    else:
        user = await get_current_user(request, db)
        if user.id != record.get('user_id'):
            raise UploadError(403, 'This upload belongs to another user')
    return record


def _claim(upload_id: str) -> None:
    """Atomically claim the upload before a body byte is read.

    ``O_CREAT|O_EXCL`` — the OS makes exactly one winner among
    concurrent PUTs; the claim is released when the attempt ends so a
    failed attempt can be retried while the record's status still
    refuses a re-USE.
    """
    try:
        fd = os.open(
            _bytes_path(upload_id).parent / 'claim',
            os.O_CREAT | os.O_EXCL | os.O_WRONLY,
        )
    except FileExistsError as exc:
        raise UploadError(
            409, 'An upload for this id is already in progress'
        ) from exc
    os.close(fd)


def _release_claim(upload_id: str) -> None:
    (_upload_dir(upload_id) / 'claim').unlink(missing_ok=True)


async def stage_stream(upload_id: str, chunks) -> dict:
    """Stream the file to staging, bounded by the DECLARED size.

    The cap is the record's ``declared_size`` (itself bounded by the
    attachment cap at mint time): a stream that crosses its own
    declaration is cut mid-flight — a lying client never lands more
    than it claimed plus one chunk. Every file operation runs in a
    thread; the event loop only counts bytes.
    """
    record = await asyncio.to_thread(_load_record, upload_id)
    if record is None:
        raise UploadError(404, 'Unknown upload')
    if record.get('status') != 'pending':
        raise UploadError(403, 'Upload URL already used')
    cap = int(record.get('declared_size') or 0)
    dest = await asyncio.to_thread(_prepare_staging, upload_id)
    total = 0
    digest = hashlib.sha256()
    try:
        out = await asyncio.to_thread(open, dest, 'wb')
        try:
            async for chunk in chunks:
                total += len(chunk)
                if total > cap:
                    raise UploadError(
                        413,
                        f'Body passed the declared {cap} bytes — the '
                        'upload was cut; mint a new URL with the true '
                        'size',
                    )
                digest.update(chunk)
                await asyncio.to_thread(out.write, chunk)
        finally:
            await asyncio.to_thread(out.close)
        if total != cap:
            raise UploadError(
                413,
                f'Body is {total} bytes, the URL was minted for {cap} '
                '— the declaration is part of the signature; mint a '
                'new URL with the true size',
            )
        record.update({
            'status': 'staged',
            'size': total,
            'sha256': digest.hexdigest(),
        })
        await asyncio.to_thread(_save_record, record)
    except Exception:
        await asyncio.to_thread(_discard_staging, dest)
        raise
    finally:
        await asyncio.to_thread(_release_claim, upload_id)
    return {
        'upload_id': upload_id,
        'filename': record['filename'],
        'size': total,
        'sha256': digest.hexdigest(),
        'status': 'staged',
    }


def _prepare_staging(upload_id: str) -> Path:
    """Claim the upload and return its staging path (sync target)."""
    dest = _bytes_path(upload_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _claim(upload_id)
    return dest


def _discard_staging(dest: Path) -> None:
    dest.unlink(missing_ok=True)


def consume_uploads(user_id: str, upload_ids: list) -> list[dict]:
    """The staged uploads for *upload_ids* — or the reason there is none.

    The tool-side gate: correct shape, the caller's own uploads,
    actually staged, inside their lifetime. Consumed EXACTLY once —
    the bytes go, the refusal to reuse stays. Returns one dict per
    file with ``filename``, ``mime_type``, ``data`` (bytes) and
    ``sha256``.
    """
    if not isinstance(upload_ids, list):
        raise UploadError(400, 'attachment_uploads must be an array')
    out = []
    for raw in upload_ids:
        if not isinstance(raw, str) or not UPLOAD_ID_RE.match(raw or ''):
            raise UploadError(404, f'Unknown upload: {raw!r}')
        record = _load_record(raw)
        if record is None:
            raise UploadError(404, f'Unknown upload: {raw}')
        if record.get('user_id') != user_id:
            raise UploadError(403, 'This upload belongs to another user')
        if record.get('status') == 'pending':
            raise UploadError(
                400,
                f'{record.get("filename")!r} has not been uploaded yet '
                f'(upload_id {raw})',
            )
        if record.get('status') != 'staged':
            raise UploadError(403, f'Upload {raw} already consumed')
        data = _bytes_path(raw).read_bytes()
        out.append({
            'upload_id': raw,
            'filename': record['filename'],
            'mime_type': record['mime_type'],
            'data': data,
            'sha256': record.get('sha256'),
            'size': len(data),
        })
        _bytes_path(raw).unlink(missing_ok=True)
        record['status'] = 'consumed'
        _save_record(record)
    sweep_stale()
    return out
