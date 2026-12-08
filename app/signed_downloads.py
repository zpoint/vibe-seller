"""Short-lived signed GET URLs for task-file downloads.

Why this exists (measured, M5/M7): an external agent's SHELL never
holds the ``vst_`` token — that lives in the MCP client config — so
every download URL the tools handed out was dead on arrival to
``curl``. The agent then went looking for the files on disk (M5's
transcripts: ``find`` across the home directory, ``ps``). The
download the tools promise must be downloadable by the very agent
they promise it to.

The pattern is the one ``app/skill_uploads.py`` established for the
upload direction, applied to downloads:

* **Signing** — HMAC-SHA256 with a key DERIVED from the install's JWT
  secret (domain-separated; a leaked download key cannot forge a
  session cookie and vice versa) over an UNAMBIGUOUS encoding of
  ``[user_id, task_id, path, expires_at]`` (JSON — no separator a
  path could contain). The PATH slot is the sentinel
  :data:`ZIP_MARKER` for the whole-workspace ZIP.
* **Short TTL** — :data:`DOWNLOAD_TTL_SECONDS` (15 min): a URL in an
  agent's transcript is spent quickly; a fresh one costs one
  ``task_files`` call, which the tool result says out loud.
* **GET-only** — the signed routes are GET routes; nothing else
  honors the signature.
* **Re-checked at download time** — the signature names the user, and
  the route still resolves that user from the database (active, not
  deleted) and the task directory before a byte is served. A signed
  URL grants exactly what that user's own cookie would get on the
  same route — never more.
* **Never logged** — the full signed URL is a credential; no code
  path here prints it (the tool result that carries it is the one
  deliberate disclosure, like the upload side's ``put_url``).

The existing cookie/bearer authentication on those routes keeps
working unchanged; a signature is an ALTERNATIVE credential for the
same user, not a second permission model.
"""

from datetime import UTC, datetime
import hashlib
import hmac
import json
import time

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.presigned import derived_key

# How long a minted download URL stays valid. Long enough for an agent
# to finish a turn and run its download; short enough that a URL
# pasted into a transcript is worthless soon after.
DOWNLOAD_TTL_SECONDS = 900

# The ``path`` slot of a whole-workspace ZIP signature. A NUL-prefixed
# sentinel: no file path can equal it (a validated workspace path
# never contains a NUL), so a ZIP signature can never validate on the
# single-file route — not even for a file literally named "zip".
ZIP_MARKER = '\x00zip'

# Query-parameter names on the signed URLs.
_PARAM_USER = 'uid'
_PARAM_EXPIRES = 'exp'
_PARAM_SIGNATURE = 'sig'


def _signing_key() -> bytes:
    """The HMAC key for this domain (see :func:`app.presigned.derived_key`)."""
    return derived_key(b'vibe-seller.task-download.v2')


def _signature(user_id: str, task_id: str, path: str, expires_at: int) -> str:
    # JSON: an unambiguous framing — no separator any path or id could
    # contain, so no "field A swallowing field B" shape exists.
    payload = json.dumps([user_id, task_id, path, expires_at])
    return hmac.new(
        _signing_key(), payload.encode(), hashlib.sha256
    ).hexdigest()


def _verify(
    user_id: str,
    task_id: str,
    path: str,
    expires_at: int,
    signature: str,
) -> bool:
    """Constant-time check of a download signature (not its expiry)."""
    if not isinstance(signature, str) or not signature:
        return False
    return hmac.compare_digest(
        _signature(user_id, task_id, path, expires_at), signature
    )


def signed_download_path(
    user_id: str, task_id: str, path: str, ttl: int = DOWNLOAD_TTL_SECONDS
) -> tuple[str, int]:
    """The signed query for a task-file (or ZIP) download route.

    Returns ``(query_string, expires_at)`` where *path* is the
    workspace-relative file path (already percent-encoded into the
    route by the caller) or :data:`ZIP_MARKER` for the ZIP route; the
    caller appends the query to the route path it built. The signature
    covers the RAW path string — the route decodes the URL back to the
    same string before checking.
    """
    expires_at = int(time.time()) + int(ttl)
    signature = _signature(user_id, task_id, path, expires_at)
    query = (
        f'?{_PARAM_USER}={user_id}&{_PARAM_EXPIRES}={expires_at}'
        f'&{_PARAM_SIGNATURE}={signature}'
    )
    return query, expires_at


def expires_at_iso(expires_at: int) -> str:
    """The expiry as the tool result reports it."""
    return datetime.fromtimestamp(expires_at, UTC).isoformat()


def has_signature(request) -> bool:
    """Whether this request presents a download signature at all."""
    return _PARAM_SIGNATURE in request.query_params


async def check_signed_request(
    request, db: AsyncSession, task_id: str, path: str
) -> User:
    """Resolve a signed download request, or refuse it.

    The route-side gate for requests WITHOUT a cookie or bearer: the
    signature must verify over exactly this (user, task, path), be
    unexpired, and name a user that is still active — the same liveness
    check any credential gets. Raises 401/403; returns the user the
    URL was minted for, so the route's own task/dir validation runs
    exactly as it would for that user's cookie.
    """
    user_id = request.query_params.get(_PARAM_USER, '')
    raw_expires = request.query_params.get(_PARAM_EXPIRES, '')
    signature = request.query_params.get(_PARAM_SIGNATURE, '')
    try:
        expires_at = int(raw_expires)
    except (TypeError, ValueError):
        expires_at = -1
    if not _verify(user_id, task_id, path, expires_at, signature):
        raise HTTPException(403, 'Invalid download signature')
    if expires_at < int(time.time()):
        raise HTTPException(403, 'Download URL has expired')
    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(403, 'Invalid download signature')
    return user
