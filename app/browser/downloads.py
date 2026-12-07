"""The store download dir, emptied at browser start so "newest" == "only".

``~/.vibe-seller/downloads/<slug>/`` used to accumulate every file the
store had ever downloaded, and the platform filenames carry no month:

    Aug 3 22:35  2026JulMonthlyTransaction.csv                 <- this run
    Jul 30 17:56 fbn_finance_monthlystoragechargereport.csv    <- LAST month
    Jul 30 17:56 fbn_finance_longtermstoragechargereport.csv   <- LAST month

A month-old report sits under *exactly* the name this run's download will
have. An agent that picks "the newest ``fbn_finance_*``" is fine; one
that globs by name is not, and nothing downstream can tell the
difference — the same silent-wrong-data class as the transaction CSV
that spent a month holding another marketplace's numbers. It also fools
humans: a ``grep -c`` over that directory reported "12 noon files
landed" during a run that had produced none.

**Why archive at BROWSER start rather than task start.** The obvious fix
— a per-task download dir — is not reachable from here.
``Browser.setDownloadBehavior`` is browser-WIDE and last-writer-wins
(see ``cdp_mux_proxy``), and per-store browsers deliberately serve
concurrent tasks, so two tasks setting different download paths would
mean one task's file landing in the other's directory. Sweeping at task
start has the same flaw from the other side: it would delete a
concurrent task's in-flight download.

Browser start has neither problem. It runs under ``BrowserManager``'s
global lock and only when the store has no session, so no CDP client
exists and nothing can be mid-download. And it is the right granularity
for the bug actually reported: the collisions that mattered were a month
apart, and no browser session lives that long. Within one session the
skills already require renaming each file immediately after download,
because names collide there too.

**Archived, never deleted.** These are a seller's financial reports, and
a retry that rmtree'd a task workspace once destroyed exactly this kind
of collected output. Prior contents move to ``_prev/<timestamp>/``; the
directory grows, which is the correct trade against silently discarding
someone's downloads.

**A live task's files stay.** A browser does not only start for a new
run. The idle sweeper stops a store's browser when no task holds it, and
a WAITING task deliberately does not (it can wait for hours); its next
``browser-use`` call — after the user answers, or a follow-up on a
finished task — starts the browser again. So does crash recovery in the
middle of a run. Archiving everything at those starts moved files the
task had just downloaded, or built in this directory for an upload (an
ads bulk sheet awaiting the user's approval), out from under it. A start
therefore archives only what predates every live task of the browser's
owner (:func:`live_tasks_since`): anything newer may belong to one of
them.
"""

from __future__ import annotations

from datetime import UTC, datetime
import logging
from pathlib import Path
import shutil

from sqlalchemy import select

from app.config import DOWNLOADS_DIR
from app.models.task import Task
from app.task_states import TaskStatus

logger = logging.getLogger(__name__)

# Where prior sessions' files go. Excluded from the sweep so archives
# never nest inside each other.
ARCHIVE_NAME = '_prev'

# browser_config key carrying :func:`live_tasks_since`'s cutoff from the
# code that starts a browser to the backend that prepares its directory.
KEEP_SINCE_KEY = 'downloads_keep_since'

# A task in any of these may still read or upload what it put in the
# download dir. COMPLETED / FAILED are excluded: a follow-up or retry
# moves the task back into one of these before its agent starts.
LIVE_STATUSES = frozenset(TaskStatus) - {
    TaskStatus.COMPLETED,
    TaskStatus.FAILED,
}


def _epoch(iso: str) -> float | None:
    try:
        dt = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:  # written as UTC
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


async def live_tasks_since(db, store_id: str | None) -> float | None:
    """Creation time (epoch) of the oldest live task of a browser's owner.

    ``store_id`` is the store, or None for the store-less ``web``
    browser, which serves tasks without a store. None means no task is
    live: the start archives everything, as for a brand-new run.
    """
    owner = (
        Task.store_id.is_(None)
        if store_id is None
        else Task.store_id == store_id
    )
    rows = await db.execute(
        select(Task.created_at).where(owner, Task.status.in_(LIVE_STATUSES))
    )
    stamps = [t for t in (_epoch(r) for r in rows.scalars()) if t]
    return min(stamps) if stamps else None


def prepare_download_dir(slug: str, keep_since: float | None = None) -> Path:
    """Return the store's download dir, with prior contents archived."""
    return archive_previous(DOWNLOADS_DIR / slug, keep_since)


def _newest_mtime(p: Path) -> float:
    """Latest modification under *p* (itself, or anything inside it)."""
    newest = p.lstat().st_mtime
    if p.is_dir() and not p.is_symlink():
        for f in p.rglob('*'):
            try:
                newest = max(newest, f.lstat().st_mtime)
            except OSError:
                continue
    return newest


def store_downloads_dir(slug: str) -> str:
    """The store's download dir as a string, RESOLVED for this server.

    The ONE expression every surface that names the dir to an agent
    must use — the agent's launch env (``VIBE_STORE_DOWNLOADS``), the
    store wrapper's export and the store context's spelled path — so
    the three cannot drift apart. Byte-equal to what a default-home
    install always used (``~/.vibe-seller/downloads/<slug>`` expanded);
    pinned by ``tests/unit/test_default_home_equality.py``.
    """
    return str(DOWNLOADS_DIR / slug)


def archive_previous(dl_dir: Path, keep_since: float | None = None) -> Path:
    """Empty *dl_dir* into ``_prev/<timestamp>/`` and return it.

    With *keep_since* (epoch seconds), an entry modified at or after it
    stays — it may belong to a task that is still live.

    Takes the directory rather than a slug because the winchrome backend
    keeps the real directory on the Windows side and only symlinks
    ``downloads/<slug>`` to it — archiving through the symlink would
    write the archive into a path the agent sees but Chrome does not.

    Best-effort: a directory that cannot be archived is still returned,
    because failing to start a browser over a housekeeping problem is
    strictly worse than the stale-file hazard this avoids.
    """
    dl_dir.mkdir(parents=True, exist_ok=True)
    try:
        stale = [
            p
            for p in dl_dir.iterdir()
            if p.name != ARCHIVE_NAME
            and (keep_since is None or _newest_mtime(p) < keep_since)
        ]
        if not stale:
            return dl_dir
        stamp = datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')
        dest = dl_dir / ARCHIVE_NAME / stamp
        dest.mkdir(parents=True, exist_ok=True)
        for p in stale:
            # str(): shutil.move's Path handling differs across versions
            # for the dir-into-dir case.
            shutil.move(str(p), str(dest / p.name))
        logger.info(
            'Archived %d file(s) from a previous session to %s',
            len(stale),
            dest,
        )
    except OSError:
        logger.warning(
            'Could not archive previous downloads in %s; a stale file may '
            'still shadow this run',
            dl_dir,
            exc_info=True,
        )
    return dl_dir
