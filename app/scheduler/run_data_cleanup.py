"""Delete run data nobody has touched for a while.

Run data is what tasks keep for later runs (``store-data/<slug>/``) and
the browser's archived downloads (``downloads/<slug>/_prev/``). It is not
task data, so it does not live and die with a task — but it is not
knowledge either, and kept forever it only grows.

The agent decides what stays: a file is kept while its modification time
is inside the window, and a task that relies on a file it did not
rewrite touches it (``design_system.md``). Each file is judged on its own
time, at any depth; a folder goes once it is empty and itself old. The
store folders themselves stay. Symlinks are judged as links and never
followed.

The window is the task retention setting, capped at
:data:`RUN_DATA_MAX_DAYS`: a long task retention, or none at all, must
not keep run data growing without bound.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import time

from app.browser.downloads import ARCHIVE_NAME
from app.config import DOWNLOADS_DIR, VIBE_SELLER_DIR

logger = logging.getLogger(__name__)

RUN_DATA_MAX_DAYS = 180


def run_data_retention_days(task_days: int) -> int:
    """The run-data window for a task retention of *task_days*.

    The task setting when it is between 1 and the cap; the cap when it is
    longer, or off (``0``).
    """
    if 0 < task_days <= RUN_DATA_MAX_DAYS:
        return task_days
    return RUN_DATA_MAX_DAYS


def _old(path: str, cutoff: float) -> bool:
    try:
        return os.lstat(path).st_mtime < cutoff
    except OSError:
        return False


def sweep_stale(root: Path, cutoff: float) -> int:
    """Delete files under *root* last modified before *cutoff*.

    Then remove the folders that are left empty and are old themselves
    (a folder a task just made is young). *root* itself stays. Returns the
    number of files removed. Blocking.
    """
    removed = 0
    if not root.is_dir() or root.is_symlink():
        return 0
    # Deleting inside a folder makes the folder itself new again, so one
    # this sweep emptied is removed whatever its time says.
    emptied: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        # os.walk lists a symlink to a folder under dirnames and does not
        # descend it: it is removed as a link, like a file.
        links = [
            d for d in dirnames if os.path.islink(os.path.join(dirpath, d))
        ]
        for name in filenames + links:
            path = os.path.join(dirpath, name)
            if _old(path, cutoff):
                try:
                    os.unlink(path)
                    removed += 1
                    emptied.add(dirpath)
                except OSError:
                    logger.warning('Could not delete %s', path, exc_info=True)
        if Path(dirpath) == root:
            continue
        try:
            if not os.listdir(dirpath) and (
                dirpath in emptied or _old(dirpath, cutoff)
            ):
                os.rmdir(dirpath)
                emptied.add(os.path.dirname(dirpath))
        except OSError:
            continue
    return removed


def run_data_roots(
    home: Path | None = None, downloads: Path | None = None
) -> list[Path]:
    """Every folder the run-data sweep covers."""
    home = home or VIBE_SELLER_DIR
    downloads = downloads or DOWNLOADS_DIR
    roots = []
    for base in (home / 'store-data', downloads):
        try:
            stores = [d for d in base.iterdir() if d.is_dir()]
        except OSError:
            continue
        for store in stores:
            if store.is_symlink():
                continue
            roots.append(store if base != downloads else store / ARCHIVE_NAME)
    return roots


def sweep_run_data(days: int, now: float | None = None) -> int:
    """Delete run data untouched for *days* days. Blocking."""
    cutoff = (now if now is not None else time.time()) - days * 86400
    removed = 0
    for root in run_data_roots():
        removed += sweep_stale(root, cutoff)
    if removed:
        logger.info(
            'run_data_cleanup: deleted %d file(s) untouched for %d day(s)',
            removed,
            days,
        )
    return removed
