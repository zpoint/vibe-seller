"""Filesystem walks that survive concurrent writers.

The skills/knowledge trees are mutated from worker threads while UI
views walk them. A path that vanishes mid-walk is skipped — treated as
"not there" — instead of failing the whole listing: a walk is a
snapshot, and blocking every workspace view behind the tree lock would
be worse than dropping an entry that no longer exists.

(Writes are serialised against each other and against the
task-workspace copy by :mod:`app.workspace.skills_tree`; these helpers
are what the lock-free readers use.)
"""

from collections.abc import Callable, Iterator
import os
from pathlib import Path
from typing import Any


def tolerant_rglob(root: Path, pattern: str = '*') -> Iterator[Path]:
    """``root.rglob(pattern)``, ending early if a dir vanishes."""
    try:
        yield from root.rglob(pattern)
    except OSError:
        return


def walk_files(
    root: Path,
    on_unreadable: Callable[[OSError], None] | None = None,
) -> list[Path]:
    """Every FILE under ``root``, sorted, naming unreadable dirs.

    ``os.walk`` with ``onerror``, unlike ``Path.rglob``: a directory
    that exists but cannot be LISTED (locked, permissions) is reported
    through ``on_unreadable`` instead of being dropped silently — a
    listing that quietly omits a subtree is indistinguishable from the
    subtree being empty. A path that vanished mid-walk
    (``FileNotFoundError``) is still skipped without a report, the
    same contract as :func:`tolerant_rglob`. Only files are returned;
    the order matches ``sorted(root.rglob('*'))`` so listings keep
    their display order.
    """
    files: list[Path] = []
    for dirpath, filenames in walk_dirs(root, on_unreadable):
        files.extend(dirpath / name for name in filenames)
    files.sort()
    return files


def walk_dirs(
    root: Path,
    on_unreadable: Callable[[OSError], None] | None = None,
) -> Iterator[tuple[Path, list[str]]]:
    """Every directory under ``root`` (root first) with its entries.

    The directories-only walk the lazy run-data listing is built on:
    cost grows with the number of DIRECTORIES, not files — the file
    names each directory holds come along for free (``os.walk``
    enumerates them anyway), which is how folder counts are counted
    without a per-file ``stat``. Unreadable/vanished dirs follow the
    :func:`walk_files` contract.
    """

    def _on_error(exc: OSError) -> None:
        # A dir that no longer exists never existed for this snapshot.
        if isinstance(exc, FileNotFoundError):
            return
        if on_unreadable is not None:
            on_unreadable(exc)

    for dirpath, dirnames, filenames in os.walk(root, onerror=_on_error):
        dirnames.sort()  # deterministic traversal order
        yield Path(dirpath), filenames


def safe_stat(path: Path) -> Any | None:
    """``path.stat()``, or ``None`` when it vanished before we looked."""
    try:
        return path.stat()
    except OSError:
        return None
