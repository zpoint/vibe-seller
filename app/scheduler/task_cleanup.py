"""Daily auto-delete of old terminal tasks.

Reads ``task_retention_days`` from AppSettings (default
``DEFAULT_TASK_RETENTION_DAYS``). 0 keeps tasks forever.

Every run, whatever the task retention, also deletes run data untouched
past its window (``run_data_cleanup.py``: the task retention, capped at
180 days) and the transcripts of tasks that no longer exist
(``app/workspace/task_transcripts.py``).

Besides the DB-driven deletes, the run sweeps ORPHAN task folders:
directories under ``tasks/`` no ``tasks`` row owns (a test suite once
wrote them straight into a real home with no row — a long-lived
install had 3,164). A folder is swept only when the newest mtime of it
and everything in it is older than the retention window, and it is
removed with ``remove_task_workspace`` so shared-resource links are
cleared first, never a bare ``rmtree``.

The 03:30 ``CronTrigger`` lives on an in-memory scheduler with no
catch-up, so a machine that is off at 03:30 never cleans anything.
``boot_catchup`` (called a few minutes after boot, in the background)
makes up one missed run when the last successful one is over 24 h ago
or missing; the run time is recorded in AppSettings.

This is a system job; it never creates a Schedule row, so it
isn't visible in the user's schedules list.
"""

import asyncio
from datetime import UTC, datetime, timedelta
import logging
import os
from pathlib import Path
import time

from sqlalchemy import select

from app.config import VIBE_SELLER_DIR
from app.database import async_session
from app.models.app_settings import AppSettings
from app.models.task import Task
from app.scheduler.run_data_cleanup import (
    run_data_retention_days,
    sweep_run_data,
)
from app.task_delete import delete_task, list_expired_task_ids
from app.workspace.task_links import remove_task_workspace
from app.workspace.task_transcripts import sweep_orphan_transcripts

logger = logging.getLogger(__name__)

DEFAULT_TASK_RETENTION_DAYS = 30
TASK_RETENTION_KEY = 'task_retention_days'
# When the last successful run was recorded, and the boot catch-up's
# delay past startup (never in the boot health-check's way).
LAST_RUN_KEY = 'task_cleanup_last_run'
BOOT_CATCHUP_DELAY_S = 180.0
_CATCHUP_INTERVAL = timedelta(hours=24)
# A transcript whose task row is gone is swept once it is a day old, so a
# task created while the sweep runs is never taken for a deleted one.
_ORPHAN_TRANSCRIPT_MIN_AGE_S = 86400.0


async def _read_retention_days() -> int:
    async with async_session() as db:
        row = await db.get(AppSettings, TASK_RETENTION_KEY)
        if not row or not row.value:
            return DEFAULT_TASK_RETENTION_DAYS
        try:
            return int(row.value)
        except ValueError:
            return DEFAULT_TASK_RETENTION_DAYS


async def _record_last_run() -> None:
    async with async_session() as db:
        row = await db.get(AppSettings, LAST_RUN_KEY)
        stamp = datetime.now(UTC).isoformat()
        if row:
            row.value = stamp
        else:
            db.add(AppSettings(key=LAST_RUN_KEY, value=stamp))
        await db.commit()


def _newest_mtime(folder: Path) -> float:
    """The newest mtime of *folder* and everything in it.

    Symlinks are stated as links (``lstat``), never followed: a task
    folder links the shared ``knowledge/`` / ``stores/`` trees, and
    their recent files must not keep an old orphan alive — nor should
    the sweep walk them. ``-inf`` when nothing can be stated — a
    folder that cannot be read is kept, never swept on a guess.
    """
    newest = float('-inf')
    stack: list[Path] = [folder]
    while stack:
        d = stack.pop()
        try:
            if d is folder:
                newest = d.stat().st_mtime
            entries = list(os.scandir(d))
        except OSError:
            continue
        for entry in entries:
            try:
                newest = max(newest, entry.stat(follow_symlinks=False).st_mtime)
            except OSError:
                continue
            if entry.is_dir(follow_symlinks=False):
                stack.append(Path(entry.path))
    return newest


async def _sweep_orphan_workspaces(days: int) -> int:
    """Remove task folders no ``tasks`` row owns, past retention.

    Blocking file work runs in ``asyncio.to_thread``; the folder list
    and the known-id set are read once up front.
    """
    tasks_root = VIBE_SELLER_DIR / 'tasks'
    async with async_session() as db:
        known = set((await db.execute(select(Task.id))).scalars())
    try:
        folders = [
            d for d in tasks_root.iterdir() if d.is_dir() and not d.is_symlink()
        ]
    except OSError:
        return 0
    cutoff = time.time() - days * 86400
    removed = 0
    for folder in folders:
        if folder.name in known:
            continue
        if await asyncio.to_thread(_newest_mtime, folder) >= cutoff:
            continue
        try:
            await asyncio.to_thread(remove_task_workspace, folder)
            removed += 1
        except OSError:
            logger.warning(
                'task_cleanup: failed to remove orphan task folder %s',
                folder,
                exc_info=True,
            )
    return removed


async def cleanup_old_tasks() -> int:
    """Delete completed/failed tasks older than the retention window,
    then sweep orphan task folders the DB knows nothing about.

    Returns the number of tasks deleted (useful for tests). Either
    way the run is recorded, so the boot catch-up can tell a missed
    run from a recent one.
    """
    days = await _read_retention_days()
    # Run data and deleted tasks' transcripts are cleaned even with task
    # retention off: neither is a task the user chose to keep.
    await asyncio.to_thread(sweep_run_data, run_data_retention_days(days))
    async with async_session() as db:
        known = set((await db.execute(select(Task.id))).scalars())
    await asyncio.to_thread(
        sweep_orphan_transcripts, known, _ORPHAN_TRANSCRIPT_MIN_AGE_S
    )
    if days <= 0:
        logger.debug('task_cleanup skipped: retention disabled (days=%s)', days)
        await _record_last_run()
        return 0

    cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    deleted = 0
    async with async_session() as db:
        ids = await list_expired_task_ids(db, older_than_iso=cutoff)
    # Delete in fresh sessions to keep each rmtree + commit isolated.
    for tid in ids:
        async with async_session() as db:
            try:
                if await delete_task(db, tid):
                    deleted += 1
            except Exception:
                logger.exception('task_cleanup: failed to delete %s', tid)
    orphans = await _sweep_orphan_workspaces(days)
    await _record_last_run()
    if deleted or orphans:
        logger.info(
            'task_cleanup: deleted %d task(s) and %d orphan task '
            'folder(s) older than %d day(s)',
            deleted,
            orphans,
            days,
        )
    return deleted


async def catchup_if_stale() -> bool:
    """Run the cleanup once when the last run is over 24 h ago or
    missing. Returns whether a run happened."""
    async with async_session() as db:
        row = await db.get(AppSettings, LAST_RUN_KEY)
    last = None
    if row and row.value:
        try:
            last = datetime.fromisoformat(row.value)
        except ValueError:
            last = None
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    if last is not None and datetime.now(UTC) - last < _CATCHUP_INTERVAL:
        return False
    await cleanup_old_tasks()
    return True


async def boot_catchup(delay_s: float = BOOT_CATCHUP_DELAY_S) -> None:
    """A few minutes after boot, make up one missed cleanup run.

    Never raises and never blocks startup — it is spawned as a
    background task by ``main.py``.
    """
    await asyncio.sleep(delay_s)
    try:
        if await catchup_if_stale():
            logger.info('task_cleanup: caught up a missed run at boot')
    except Exception:
        logger.warning('task_cleanup: boot catch-up failed', exc_info=True)
