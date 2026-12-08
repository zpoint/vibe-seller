"""Files a schedule hands every run, the way a task gets its uploads.

One path in, whoever brings the file:

* the user, in the create / edit form — the file is staged first
  (``POST /api/schedule-attachments/staged``);
* the agent drafting a schedule from a chat — the files it names in its
  workspace are staged by the draft call;
* an outside agent over ``/api/mcp`` — its presigned uploads are staged.

Saving the schedule (create or edit) names the staged ids; they become
``ScheduleAttachment`` rows and files under
``data/schedule-attachments/<schedule id>/`` in the same commit, so
nothing can fire between the save and its files. Each run then gets its
own copy in its ``uploads/`` plus a ``TaskAttachment`` row
(:func:`give_run_attachments`) — the same place and the same row a file
the user attaches to a task gets, so the agent reads it the same way.
"""

import asyncio
from dataclasses import dataclass
import json
import mimetypes
from pathlib import Path
import re
import shutil
import time
import uuid

from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DATA_DIR
from app.models.schedule import Schedule
from app.models.schedule_attachment import ScheduleAttachment
from app.models.task_attachment import TaskAttachment
from app.uploads import MAX_UPLOAD_SIZE, human_size, safe_suffix, save_upload
from app.workspace.manager import VIBE_SELLER_DIR

STAGING_DIR = DATA_DIR / 'schedule-staging'
ATTACHMENTS_DIR = DATA_DIR / 'schedule-attachments'
# A drafted schedule's files wait as long as the draft can be reopened
# and saved; a form upload nobody saved goes with them.
STAGING_TTL_SECONDS = 30 * 86_400
MAX_FILES = 20
_META = 'meta.json'
_ID_RE = re.compile(r'^[0-9a-f]{32}$')


@dataclass
class StagedFile:
    id: str
    file_name: str
    file_type: str
    file_size: int
    path: Path

    def public(self) -> dict:
        return {
            'id': self.id,
            'file_name': self.file_name,
            'file_type': self.file_type,
            'file_size': self.file_size,
        }


def stored_name(file_name: str | None) -> str:
    """A file name safe on every OS, keeping the extension."""
    stem = (
        re.sub(r'[^A-Za-z0-9._-]', '_', Path(file_name or 'upload').stem)
        or 'upload'
    )
    return f'{stem}{safe_suffix(file_name) or ".bin"}'


def _guess_type(name: str) -> str:
    return mimetypes.guess_type(name)[0] or 'application/octet-stream'


def _new_item() -> tuple[str, Path]:
    sid = uuid.uuid4().hex
    item = STAGING_DIR / sid
    item.mkdir(parents=True)
    return sid, item


def _finish_item(
    sid: str, item: Path, path: Path, name: str, ftype: str
) -> StagedFile:
    size = path.stat().st_size
    meta = {'file_name': name, 'file_type': ftype, 'file_size': size}
    (item / _META).write_text(json.dumps(meta), encoding='utf-8')
    return StagedFile(sid, name, ftype, size, path)


def sweep_staging() -> None:
    """Drop staged items older than the TTL (best effort)."""
    if not STAGING_DIR.is_dir():
        return
    cutoff = time.time() - STAGING_TTL_SECONDS
    for child in STAGING_DIR.iterdir():
        try:
            if child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
        except OSError:
            continue


async def stage_upload(file: UploadFile) -> StagedFile:
    """Stage a multipart upload (the form, the REST API)."""
    await asyncio.to_thread(sweep_staging)
    sid, item = await asyncio.to_thread(_new_item)
    name = file.filename or 'untitled'
    dest = item / stored_name(name)
    try:
        await save_upload(file, dest)
    except BaseException:
        await asyncio.to_thread(shutil.rmtree, item, True)
        raise
    return await asyncio.to_thread(
        _finish_item,
        sid,
        item,
        dest,
        name,
        file.content_type or _guess_type(name),
    )


def stage_bytes(name: str, data: bytes, ftype: str | None) -> StagedFile:
    """Stage bytes an outside agent uploaded (``/api/mcp``). Blocking:
    call it in a thread."""
    sweep_staging()
    sid, item = _new_item()
    dest = item / stored_name(name)
    dest.write_bytes(data)
    return _finish_item(sid, item, dest, name, ftype or _guess_type(name))


def stage_path(src: Path) -> StagedFile:
    """Stage a copy of a file in a task workspace (a chat draft).
    Blocking: call it in a thread."""
    size = src.stat().st_size
    if size > MAX_UPLOAD_SIZE:
        raise HTTPException(
            status_code=400,
            detail=(
                f'{src.name} is {human_size(size)}; a schedule attachment '
                f'can be at most {human_size(MAX_UPLOAD_SIZE)}.'
            ),
        )
    sweep_staging()
    sid, item = _new_item()
    dest = item / stored_name(src.name)
    shutil.copyfile(src, dest)
    return _finish_item(sid, item, dest, src.name, _guess_type(src.name))


def staged(sid: str) -> StagedFile | None:
    """The staged item ``sid`` names, if it is still there."""
    if not isinstance(sid, str) or not _ID_RE.match(sid):
        return None
    item = STAGING_DIR / sid
    try:
        meta = json.loads((item / _META).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    files = [p for p in item.iterdir() if p.name != _META and p.is_file()]
    if len(files) != 1:
        return None
    return StagedFile(
        sid,
        meta['file_name'],
        meta['file_type'],
        int(meta['file_size']),
        files[0],
    )


def discard_staged(ids: list[str]) -> None:
    for sid in ids:
        if isinstance(sid, str) and _ID_RE.match(sid):
            shutil.rmtree(STAGING_DIR / sid, ignore_errors=True)


def _unique(dest_dir: Path, name: str, taken: set[str]) -> Path:
    stem, suffix = Path(name).stem, Path(name).suffix
    candidate, n = name, 2
    while candidate in taken or (dest_dir / candidate).exists():
        candidate = f'{stem}-{n}{suffix}'
        n += 1
    taken.add(candidate)
    return dest_dir / candidate


def _copy_in(pairs: list[tuple[Path, Path]]) -> None:
    for src, dest in pairs:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)


def remove_files(paths: list[Path]) -> None:
    for p in paths:
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)


async def _staged_items(ids: list[str] | None) -> list[StagedFile]:
    """The staged files ``ids`` name, or 400 — before anything is
    written."""
    items = []
    for sid in dict.fromkeys(ids or []):
        item = await asyncio.to_thread(staged, sid)
        if item is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    f'Attachment {sid} is not staged (it expired or was '
                    'already saved). Upload it again.'
                ),
            )
        items.append(item)
    return items


async def _attach(
    db: AsyncSession, schedule_id: str, items: list[StagedFile]
) -> None:
    """Rows and copies for ``items``, in the caller's transaction."""
    count = await db.scalar(
        select(func.count())
        .select_from(ScheduleAttachment)
        .where(ScheduleAttachment.schedule_id == schedule_id)
    )
    if (count or 0) + len(items) > MAX_FILES:
        raise HTTPException(
            status_code=400,
            detail=f'A schedule can have at most {MAX_FILES} attachments.',
        )
    dest_dir = ATTACHMENTS_DIR / schedule_id
    taken: set[str] = set()
    pairs = []
    for item in items:
        dest = _unique(dest_dir, stored_name(item.file_name), taken)
        pairs.append((item.path, dest))
        db.add(
            ScheduleAttachment(
                schedule_id=schedule_id,
                file_name=item.file_name,
                file_path=str(dest),
                file_type=item.file_type,
                file_size=item.file_size,
            )
        )
    await asyncio.to_thread(_copy_in, pairs)


async def detach(
    db: AsyncSession, schedule_id: str, ids: list[str] | None
) -> list[Path]:
    """Drop the schedule's attachments ``ids`` (rows now; the caller
    removes the returned files once it commits)."""
    if not ids:
        return []
    rows = list(
        (
            await db.execute(
                select(ScheduleAttachment).where(
                    ScheduleAttachment.schedule_id == schedule_id,
                    ScheduleAttachment.id.in_(ids),
                )
            )
        ).scalars()
    )
    missing = set(ids) - {r.id for r in rows}
    if missing:
        raise HTTPException(
            status_code=404,
            detail=f'No such attachment on this schedule: {sorted(missing)}',
        )
    for row in rows:
        await db.delete(row)
    return [Path(r.file_path) for r in rows]


async def detach_all(db: AsyncSession, schedule_id: str) -> Path:
    """Delete every attachment row; returns the dir to remove after the
    commit."""
    rows = (
        await db.execute(
            select(ScheduleAttachment).where(
                ScheduleAttachment.schedule_id == schedule_id
            )
        )
    ).scalars()
    for row in rows:
        await db.delete(row)
    return ATTACHMENTS_DIR / schedule_id


async def attachment_list(db: AsyncSession, schedule_id: str) -> list[dict]:
    rows = (
        await db.execute(
            select(ScheduleAttachment)
            .where(ScheduleAttachment.schedule_id == schedule_id)
            .order_by(ScheduleAttachment.created_at)
        )
    ).scalars()
    return [
        {
            'id': r.id,
            'file_name': r.file_name,
            'file_type': r.file_type,
            'file_size': r.file_size,
        }
        for r in rows
    ]


def _plan_run_copies(
    task_id: str, rows: list[ScheduleAttachment], have: set[str]
) -> list[tuple[ScheduleAttachment, Path, Path]]:
    """(row, source, dest) for each attachment this run lacks.

    A run's copy is named after the file; one the user put in the same
    name first keeps its place and the copy takes a suffixed name keyed
    on the attachment, so asking twice never copies twice.
    """
    up = VIBE_SELLER_DIR / 'tasks' / task_id / 'uploads'
    out = []
    for row in rows:
        src = Path(row.file_path)
        name = stored_name(row.file_name)
        primary = up / name
        alt = up / f'{Path(name).stem}-{row.id[:8]}{Path(name).suffix}'
        if str(primary) in have or str(alt) in have or not src.is_file():
            continue
        out.append((row, src, alt if primary.exists() else primary))
    return out


async def give_run_attachments(
    db: AsyncSession, task_id: str, schedule_id: str
) -> int:
    """Copy the schedule's attachments into this run's ``uploads/``,
    each with a ``TaskAttachment`` row — what a user's create-time
    upload gets. Idempotent: a follow-up turn or a retry adds nothing.
    Commits; returns how many files it added."""
    rows = list(
        (
            await db.execute(
                select(ScheduleAttachment).where(
                    ScheduleAttachment.schedule_id == schedule_id
                )
            )
        ).scalars()
    )
    if not rows:
        return 0
    have = set(
        (
            await db.execute(
                select(TaskAttachment.file_path).where(
                    TaskAttachment.task_id == task_id
                )
            )
        ).scalars()
    )
    plan = await asyncio.to_thread(_plan_run_copies, task_id, rows, have)
    if not plan:
        return 0
    await asyncio.to_thread(_copy_in, [(src, dest) for _, src, dest in plan])
    for row, _src, dest in plan:
        db.add(
            TaskAttachment(
                task_id=task_id,
                file_name=row.file_name,
                file_path=str(dest),
                file_type=row.file_type,
                file_size=row.file_size,
            )
        )
    await db.commit()
    return len(plan)


@dataclass
class AttachmentEdit:
    """What a save did on disk, to settle once its commit lands."""

    staged_ids: list[str]
    dropped: list[Path]


def pop_edit_ids(update: dict) -> tuple[list[str] | None, list[str] | None]:
    """An edit's (staged ids to add, attachment ids to drop), taken
    out of its field updates."""
    return update.pop('attachment_ids', None), update.pop(
        'remove_attachment_ids', None
    )


async def edit_attachments(
    db: AsyncSession,
    schedule: Schedule,
    add: list[str] | None,
    drop: list[str] | None = None,
) -> AttachmentEdit:
    """Apply a save's attachment changes in its transaction. The staged
    ids are checked before anything is written; a save that touches no
    file writes nothing here."""
    items = await _staged_items(add)
    if not items and not drop:
        return AttachmentEdit([], [])
    await db.flush()  # a new schedule's id
    dropped = await detach(db, schedule.id, drop)
    await _attach(db, schedule.id, items)
    return AttachmentEdit([i.id for i in items], dropped)


async def finish_edit(edit: AttachmentEdit) -> None:
    """After the commit: the staged items and dropped files go."""
    await asyncio.to_thread(discard_staged, edit.staged_ids)
    await asyncio.to_thread(remove_files, edit.dropped)


async def delete_all(db: AsyncSession, schedule_id: str) -> AttachmentEdit:
    """Drop every attachment of a schedule being deleted; its folder
    goes in :func:`finish_edit`."""
    folder = await detach_all(db, schedule_id)
    return AttachmentEdit([], [folder])
