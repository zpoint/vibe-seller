"""Locate/kill browser-harness daemons by ``BU_NAME``.

browser-harness spawns each daemon as ``python -m browser_harness.daemon``
with the session name in the ``BU_NAME`` env var (not argv) and records it
as ``<BH_RUNTIME_DIR>/bu-<BU_NAME>.pid`` (+ ``.sock`` and the state
files of :func:`list_session_files`). Identity therefore
lives in the PID FILE, keyed on ``BU_NAME`` — the wrapper sets
``BU_NAME={slug}-{task_id[:8]}`` (or ``{slug}-aux`` / ``web-{id8}``).

These are the low-level primitives shared by the reaper
(:mod:`app.browser.daemon_reaper`), the per-task cleanup
(:class:`ClaudeCodeBackend`), and the aux/all-kill paths
(:mod:`app.browser.manager`). Killing is guarded against PID reuse by
cross-referencing each pid file against the set of live
``browser_harness.daemon`` processes. See
docs/browser-use-0.13-migration.md.
"""

from collections.abc import Callable, Iterator
import json
import logging
from pathlib import Path
import re

from app.browser.process_utils import kill_with_escalation
from app.config import BH_LEGACY_RUNTIME_DIR, BH_RUNTIME_DIR
from app.platform import find_processes_by_pattern, kill_process

logger = logging.getLogger(__name__)

# `python -m browser_harness.daemon` (0.13) and the legacy 0.12 daemon.
NEW_DAEMON_PATTERN = 'browser_harness.daemon'
LEGACY_DAEMON_PATTERN = 'browser_use.skill_cli.daemon'


def parse_pid_record(text: str) -> int | None:
    """PID from a ``bu-<BU_NAME>.pid`` record, or None if unparseable.

    Accepts both shapes browser_harness writes: a plain int, and the
    JSON ``{"pid": ..., "started": ...}`` record. Never guesses a pid:
    only a real ``int`` or a string of ASCII digits counts, so a
    ``bool``/``float`` payload can never parse as PID 0/1.
    """
    raw = text.strip()
    try:
        value = json.loads(raw)['pid']
    except (json.JSONDecodeError, TypeError, KeyError):
        try:
            value = raw.split()[0]
        except IndexError:
            return None
    # bool is an int subclass — exclude it, or ``{"pid": true}`` parses
    # as PID 1 (init).
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    return None


def _runtime_dirs() -> list[Path]:
    """The daemon runtime dirs that exist: this release's and the last's."""
    dirs = dict.fromkeys((BH_RUNTIME_DIR, BH_LEGACY_RUNTIME_DIR))
    return [d for d in dirs if d is not None and d.is_dir()]


def iter_pidfiles() -> Iterator[tuple[str, int | None, Path, Path]]:
    """Yield ``(bu_name, pid|None, pidfile, sockfile)`` per ``bu-*.pid``.

    ``pid`` is None when the file is unreadable/corrupt. Callers decide
    whether a pid is live before acting on it.
    """
    for runtime in _runtime_dirs():
        for pf in sorted(runtime.glob('bu-*.pid')):
            bu_name = pf.name[len('bu-') : -len('.pid')]
            sock = pf.with_suffix('.sock')
            try:
                pid = parse_pid_record(pf.read_text(encoding='utf-8'))
            except OSError:
                pid = None
            yield bu_name, pid, pf, sock


def unlink_quiet(*paths: Path) -> None:
    for p in paths:
        try:
            p.unlink()
        except (FileNotFoundError, OSError):
            pass


def list_session_files() -> list[tuple[str, Path]]:
    """``(bu_name, path)`` of every file a session keeps, daemon or not.

    The harness names them all ``bu-<BU_NAME>.<something>``: the pid file
    and socket it removes on exit, and state the session's NEXT daemon
    reads (``.owners.json``: which tabs are its own). State therefore
    belongs to the session, not to one daemon, and is removed only by
    whoever knows the session is over: the task-end reaper and the
    periodic one.
    """
    return [
        (path.name[len('bu-') :].split('.', 1)[0], path)
        for runtime in _runtime_dirs()
        for path in sorted(runtime.glob('bu-*.*'))
    ]


async def kill_bh_daemons(name_matches: Callable[[str], bool]) -> int:
    """Kill live 0.13 daemons whose ``BU_NAME`` satisfies ``name_matches``.

    A pid file is acted on only when its PID is a live
    ``browser_harness.daemon`` (guards PID reuse); the pid/sock files are
    cleaned up either way. The session's state stays: an agent stops
    while its task goes on. Returns the number of daemons killed.
    """
    live = await find_processes_by_pattern(NEW_DAEMON_PATTERN)
    live_pids = set(live)
    killed = 0
    for bu_name, pid, pf, sock in list(iter_pidfiles()):
        if not name_matches(bu_name):
            continue
        if pid is not None and pid in live_pids:
            await kill_with_escalation(pid)
            killed += 1
            unlink_quiet(pf, sock)
        elif pid is None or pid not in live_pids:
            # Stale file (daemon gone / PID reused) — just clean up.
            unlink_quiet(pf, sock)
    return killed


async def kill_aux_daemons() -> int:
    """Terminate every browser-harness daemon whose session ends in
    ``-aux``. Returns the count killed.

    0.13 daemons are found by their pid file (``BU_NAME`` ends in
    ``-aux``); legacy 0.12 daemons by ``--session …-aux`` in argv (kept
    for one upgrade cycle). Both paths are psutil-based, cross-platform.
    """
    killed = await kill_bh_daemons(lambda name: name.endswith('-aux'))
    # Legacy 0.12: --session ...-aux in argv.
    legacy: list[int] = []
    procs = await find_processes_by_pattern(LEGACY_DAEMON_PATTERN)
    for pid, cmdline in procs.items():
        if re.search(r'--session[= ][^ ]*-aux\b', cmdline):
            legacy.append(pid)
    for pid in legacy:
        await kill_process(pid)
    total = killed + len(legacy)
    if total:
        logger.info(
            'Killed %d aux browser-use daemon(s) on settings change',
            total,
        )
    return total
