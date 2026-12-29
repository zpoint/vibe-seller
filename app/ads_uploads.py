"""Uploading a store's ad reports to the ads service: the courier.

The agent names files on this machine and the ``fields`` the service
asks for (``vibe_seller_ads_upload``; when, what and how to upload is
the service's skill). This side does only what the service cannot: it
reads the files, so their rows never pass through the model's context,
and sends them the way the service takes a file —

1. ask for grants with each file's name, size and sha256 and the
   scope (``platform`` / ``marketplace`` from ``fields``). The
   service checks every rule there, before any byte moves, and answers
   one single-use grant per file (``method``, ``url``, ``headers``);
2. each file sent to its grant, as granted;
3. confirm with the grants' ``file_refs`` and ``fields``.

Every refusal is the service's own, passed on with each ``file_ref``
named back as the file it stands for.

**Only the store's own files.** A path must resolve inside the task's
store download folder or the task's own folder — never the rest of the
runtime directory (database, secrets, other stores' data).

**A grant's URL is a credential** (anyone holding it may write the
object until it expires), so it never reaches the agent, a log line or
an error message: errors name its host at most. The send takes the
decided network path for its host (``release_client`` over
``app/system_proxy.py``), like every other request the server makes.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from app import ads_client, ads_served
from app.config import DOWNLOADS_DIR, VIBE_SELLER_DIR
from app.models.store import Store
from app.update_check import release_client

logger = logging.getLogger(__name__)

SEND_TIMEOUT = 300.0
UPLOAD_TIMEOUT = 300.0

#: The ``fields`` that name the scope a grant is for.
_SCOPE_FIELDS = ('platform', 'marketplace')

UPLOAD_TOOL_REFUSAL = (
    '{path} is sent by `vibe_seller_ads_upload`, not by this tool.'
)


async def is_upload_call(session, method: str, path: str) -> bool:
    """Whether a relayed call is one only the upload tool sends (a
    grant's URL is in the answer)."""
    served = await ads_served.actions(session)
    bare = path.split('?', 1)[0].rstrip('/') or '/'
    return any(
        row['path'] == bare and row['method'].upper() == method.upper()
        for name, row in served.items()
        if name in ('upload_grant', 'upload_commit')
    )


class UploadRefused(Exception):
    """A request refused before anything was sent, or by the service.

    ``detail`` is what the agent is told: a sentence, or the service's
    own refusal (each file's reason) when it gave one.
    """

    def __init__(self, detail: Any):
        super().__init__(str(detail))
        self.detail = detail


def allowed_roots(store: Store, task_id: str) -> tuple[Path, ...]:
    """Where a file to upload may live: the store's downloads, the task's
    own folder."""
    roots = [VIBE_SELLER_DIR / 'tasks' / task_id]
    if store.slug:
        roots.append(DOWNLOADS_DIR / store.slug)
    return tuple(r.resolve() for r in roots)


def _local(raw: str, roots: tuple[Path, ...]) -> Path:
    expanded = os.path.expanduser(str(raw))
    if not os.path.isabs(expanded):
        raise UploadRefused(
            f'{raw}: give the absolute path (the store download folder '
            "is in the store's context)."
        )
    try:
        path = Path(expanded).resolve()
    except (OSError, RuntimeError):
        raise UploadRefused(f'{raw}: not a readable path.') from None
    if not any(path == r or r in path.parents for r in roots):
        raise UploadRefused(
            f"{raw}: outside this store's download folder and this "
            "task's folder — only files there are uploaded. Save or "
            'move the export there first.'
        )
    if not path.is_file():
        raise UploadRefused(f'{raw}: no such file.')
    return path


def _digest(path: Path) -> tuple[int, str]:
    sha = hashlib.sha256()
    size = 0
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            sha.update(chunk)
            size += len(chunk)
    return size, sha.hexdigest()


def describe(
    paths: list[str], roots: tuple[Path, ...]
) -> list[tuple[Path, dict]]:
    """Each file named, checked against *roots*, with what the service
    is told about it; blocking (reads the disk)."""
    out: list[tuple[Path, dict]] = []
    for raw in paths:
        path = _local(raw, roots)
        if any(path == seen for seen, _ in out):
            continue
        size, sha = _digest(path)
        out.append((path, {'filename': path.name, 'size': size, 'sha256': sha}))
    return out


def _form_value(value: Any) -> str:
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _origin(url: str) -> str:
    """The origin a grant's URL may be: https, or the service's own
    host (a service with no object store takes the bytes itself)."""
    parts = urlsplit(url)
    service = urlsplit(ads_client.SERVICE_URL)
    own = (parts.scheme, parts.netloc) == (service.scheme, service.netloc)
    if parts.scheme != 'https' and not own:
        raise UploadRefused(
            'The ads service answered an upload URL that is not https; '
            'nothing was sent.'
        )
    return f'{parts.scheme}://{parts.netloc}'


async def _send(grant: dict, path: Path) -> None:
    """Send one file to its grant: its method, url and headers."""
    url = str(grant.get('url') or '')
    origin = _origin(url)
    data = await asyncio.to_thread(path.read_bytes)
    headers = grant.get('headers')
    async with await release_client(origin) as client:
        try:
            response = await client.request(
                str(grant.get('method') or 'PUT').upper(),
                url,
                content=data,
                headers=headers if isinstance(headers, dict) else None,
                timeout=SEND_TIMEOUT,
            )
        except httpx.RequestError as exc:
            raise UploadRefused(
                f'{path.name}: could not reach the upload host '
                f'{urlsplit(origin).hostname} ({type(exc).__name__}); '
                'nothing was uploaded. Try again.'
            ) from None
    if response.status_code >= 400:
        raise UploadRefused(
            f'{path.name}: the upload host refused the file '
            f'({response.status_code}); nothing was uploaded. Try again.'
        )


def _named(value: Any, names: dict[str, str]) -> Any:
    """*value* with every file_ref replaced by the local file's name."""
    if not names:
        return value
    text = json.dumps(value, ensure_ascii=False)
    for ref, name in names.items():
        text = text.replace(ref, json.dumps(name, ensure_ascii=False)[1:-1])
    return json.loads(text)


def _grants(answer: Any, count: int) -> list[dict]:
    grants = answer.get('grants') if isinstance(answer, dict) else None
    if not isinstance(grants, list) or len(grants) != count:
        raise UploadRefused(
            'The ads service did not answer one upload URL per file; '
            'nothing was sent.'
        )
    return [g if isinstance(g, dict) else {} for g in grants]


async def upload(
    session,
    *,
    store: Store,
    task_id: str,
    files: list[str],
    fields: dict | None,
    headers: dict[str, str] | None = None,
) -> Any:
    """Upload *files* from *store*'s task, with the service's *fields*.

    Raises:
        UploadRefused: refused — here (a path outside the store's
            folders), or by the service.
    """
    fields = dict(fields or {})
    described = await asyncio.to_thread(
        describe, list(files or []), allowed_roots(store, task_id)
    )
    names: dict[str, str] = {}
    try:
        answer = await ads_client.action(
            session,
            'upload_grant',
            json_body={
                'files': [meta for _, meta in described],
                **{k: fields[k] for k in _SCOPE_FIELDS if k in fields},
            },
            headers=headers,
        )
        for (path, _), grant in zip(
            described, _grants(answer, len(described)), strict=True
        ):
            await _send(grant, path)
            names[str(grant.get('file_ref'))] = path.name
        result = await ads_client.action(
            session,
            'upload_commit',
            form={
                **{k: _form_value(v) for k, v in fields.items()},
                'file_refs': ','.join(names),
            },
            headers=headers,
            timeout=UPLOAD_TIMEOUT,
        )
    except ads_client.AdsServiceError as exc:
        refusal = exc.body if exc.body is not None else str(exc)
        raise UploadRefused(_named(refusal, names)) from None
    logger.info('ads upload for store %s: %d file(s)', store.id, len(described))
    return _named(result, names)
