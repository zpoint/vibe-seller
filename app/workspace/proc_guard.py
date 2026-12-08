"""A no-progress guard for network-installing subprocesses.

Replaces wall-clock timeouts for ``uv venv`` / ``uv pip install`` /
``pip install`` children: a wall-clock kill murders a legitimately
slow download (the ~90 MB OCR stack at 100 KB/s keeps working for
~15 min and MUST survive), while a blackholed connection (accepts
TCP, never sends a byte — the field failure this module exists for)
produces no progress at all. The guard kills a child only when
NOTHING has moved for ``_NO_PROGRESS_S``.

Progress signal, per platform (measured 2026-12-02, this repo's lane):

- **Linux + Windows (primary)**: ``psutil`` process I/O counters —
  the sum of ``read_chars + write_chars`` (Linux) or
  ``read_bytes + write_bytes`` (Windows) over the child AND every
  descendant. Counts socket reads, so a downloading wheel grows it
  continuously. Measured live: a child's counters read fine and grow
  during I/O; ``/proc/<pid>/io`` of a vanished child raises
  ``AccessDenied``/``NoSuchProcess``, which the sampler tolerates.
- **macOS (fallback)**: ``io_counters`` is unavailable there, and the
  directory-size walk is not an option either — walking this
  machine's uv cache (1.6 M files, 80 GB) takes **8.3 s**, far too
  slow to repeat every 30 s. The fallback walks only the SMALL trees
  whose growth means progress — the workspace venv (unpack target)
  and uv's managed-Python dir — bounded by a file-count cap, and uses
  a weaker, longer bound (``_NO_PROGRESS_FALLBACK_S``) because the
  wheels-staging phase of a download is invisible to it.

Everything blocking (counter reads, dir walks, kills) runs in a
worker thread — never on the event loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from pathlib import Path
import time

import psutil

from app.browser.process_utils import taskkill_tree
from app.config import VIBE_SELLER_DIR
from app.platform import IS_WINDOWS

logger = logging.getLogger(__name__)

# Monotonic timestamp of the last observed growth of ANY guarded
# child — the one progress signal waiters (the launch's venv wait,
# the Skill hook) read to bump their own task's liveness. Task-
# agnostic by design: EnvPrepare and the guard never touch task rows.
last_progress_at: float = 0.0

# Sampling cadence and the no-progress bounds. 30 s samples are far
# below any legitimate gap between wheel fetches (uv's own HTTP
# timeouts are shorter); 300 s of ZERO progress on the strong signal
# is a blackholed connection, not a slow one.
_SAMPLE_INTERVAL_S = 30
_NO_PROGRESS_S = 300
# The macOS dir-walk fallback sees only unpack activity, not the
# download phase — generous so a slow macOS download is never
# false-killed.
_NO_PROGRESS_FALLBACK_S = 900
# Bounded walk: past this many entries the walk stops (a pathological
# tree must not turn the fallback into the 8-second cache walk this
# design rejected).
_WALK_FILE_CAP = 20_000


def _io_progress(pids: set[int]) -> int | None:
    """Summed I/O counters over live pids; None when unavailable
    (macOS, or every process vanished — the caller falls back)."""
    total = 0
    seen = False
    for pid in pids:
        try:
            counters = psutil.Process(pid).io_counters()
        except (
            psutil.NoSuchProcess,
            psutil.AccessDenied,
            OSError,
            ValueError,
            AttributeError,
        ):
            # AttributeError is macOS: psutil has no io_counters there
            # — the caller falls back to the dir-size signal.
            continue
        seen = True
        total += (
            getattr(counters, 'read_chars', 0)
            + getattr(counters, 'write_chars', 0)
            + getattr(counters, 'read_bytes', 0)
            + getattr(counters, 'write_bytes', 0)
        )
    return total if seen else None


def _family_pids(proc) -> set[int]:
    """The child and every live descendant."""
    pid = getattr(proc, 'pid', None)
    if not isinstance(pid, int) or pid <= 0:
        return set()
    pids = {pid}
    try:
        for kid in psutil.Process(pid).children(recursive=True):
            pids.add(kid.pid)
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
        pass
    return pids


def _walk_size(path: Path) -> int:
    """(Bounded) total size of *path*; 0 when absent. Tolerates files
    vanishing mid-walk."""
    total = 0
    count = 0
    for dirpath, _dirnames, filenames in os.walk(path, onerror=lambda _e: None):
        for name in filenames:
            count += 1
            if count > _WALK_FILE_CAP:
                return total
            try:
                total += os.stat(
                    os.path.join(dirpath, name), follow_symlinks=False
                ).st_size
            except OSError:
                continue
    return total


def _fallback_dirs() -> list[Path]:
    """The small trees whose growth means progress (macOS fallback)."""
    python_install = os.environ.get('UV_PYTHON_INSTALL_DIR') or (
        Path.home() / '.local' / 'share' / 'uv' / 'python'
    )
    return [
        VIBE_SELLER_DIR / '.venv',
        Path(python_install),
    ]


def sample_progress(proc) -> int | None:
    """One progress reading: summed I/O counters (primary), else the
    bounded dir-walk size (fallback). None = no signal available."""
    io = _io_progress(_family_pids(proc))
    if io is not None:
        return io
    return sum(_walk_size(d) for d in _fallback_dirs())


async def kill_tree(proc) -> None:
    """Kill the child AND its descendants — an install child can spawn
    helpers (a fake uv spawning a grandchild in tests; real helpers on
    Windows), and killing only the leader orphans them holding the
    venv's file lock. On Windows the tree-kill goes through
    ``taskkill /F /T`` (the codebase's Windows path), then the psutil
    sweep runs EVERYWHERE as the backstop: taskkill is best-effort, a
    failed or partial taskkill must not leave the leader alive, and
    the leader kill is what a caller's own wait (``communicate()``)
    observes. Never raises."""
    try:
        if IS_WINDOWS:
            await taskkill_tree(proc.pid)
        kids: list[psutil.Process] = []
        with contextlib.suppress(
            psutil.NoSuchProcess, psutil.AccessDenied, ValueError
        ):
            kids = psutil.Process(proc.pid).children(recursive=True)
        for kid in kids:
            with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                kid.kill()
        proc.kill()
    except (ProcessLookupError, OSError, psutil.NoSuchProcess, ValueError):
        pass


async def run_guarded(
    proc,
    *,
    on_progress=None,
    what: str = 'install child',
) -> tuple[bool, tuple[bytes, bytes]]:
    """Await ``proc.communicate()`` under the no-progress guard.

    Returns ``(timed_out, (stdout, stderr))``. ``timed_out`` True means
    the child was killed for making no progress for the bound — the
    caller treats it as a failure (best-effort skip / typed error),
    never as a hang. ``on_progress`` (async callable) fires on every
    observed growth — waiters use it to bump task liveness, so a
    slow-but-moving install can never look stalled to the reaper.

    Cancellation (server shutdown) kills the tree too: an install
    child must not outlive the server holding the venv's file lock.
    """
    comm = asyncio.ensure_future(proc.communicate())
    try:
        use_io = _io_progress(_family_pids(proc)) is not None
        bound = _NO_PROGRESS_S if use_io else _NO_PROGRESS_FALLBACK_S
        last = await asyncio.to_thread(sample_progress, proc)
        last_growth = time.monotonic()
        while True:
            done, _pending = await asyncio.wait(
                {comm}, timeout=_SAMPLE_INTERVAL_S
            )
            if comm in done:
                return False, comm.result()
            current = await asyncio.to_thread(sample_progress, proc)
            if current != last:
                last = current
                last_growth = time.monotonic()
                global last_progress_at
                last_progress_at = last_growth
                if on_progress is not None:
                    with contextlib.suppress(Exception):
                        await on_progress()
            elif time.monotonic() - last_growth >= bound:
                logger.warning(
                    '%s (pid %s) made no progress for %ds — killing '
                    'the tree (network?)',
                    what,
                    proc.pid,
                    bound,
                )
                await kill_tree(proc)
                output = await comm
                return True, output
    except asyncio.CancelledError:
        await kill_tree(proc)
        with contextlib.suppress(Exception):
            await comm
        raise
