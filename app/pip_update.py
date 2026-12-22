"""The pip path: install a release with uv, over the venv already there.

Most releases change nothing but the Python package. When that is true
— and ``app/bundle.py``'s fingerprint is what makes it knowable — the
update is a few MB of wheels into the venv the app is running in,
instead of the ~700 MB Windows installer. macOS/Linux always take this
path (there is no installer there); Windows takes it only when its
installed bundle matches the release's.

Two rules shape the module:

**Prove it before promising it.** The update reaches ``ready`` only
after the target's wheels are in the uv cache AND an offline dry run of
the exact apply command succeeds against the real venv. ``ready`` then
means "applying this needs no network", which is what makes an
unattended restart at 03:00 safe. An install that cannot be completed
offline is not an error — it means the release changed something the
cache does not hold, and it goes to the installer instead.

**Warm the cache from outside the install.** The prefetch resolves the
target with ``uv tool run`` using an interpreter that is NOT the venv
being updated (see :func:`prefetch_python`) — handing ``uv tool run``
the tool venv's own python installs into it, which was observed moving
a running server onto a new version with nobody asking. The version on
disk is asserted unchanged afterwards, so the prefetch is structurally
unable to apply an update early.

The LAUNCH of an approved update — the argument document the detached
helper reads, and the spawn that survives the server that asked for it
— is ``app/apply_launch.py``. What stays here is the part that decides
and proves: where things live, the commands, the warm-up, the offline
gate, and the record an apply leaves behind.

Everything here blocks (subprocess, uv, the file system), so every entry
point is called through ``asyncio.to_thread`` by ``app/auto_update.py``.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys

from app import bundle, claude_cli_install, download_sources, upgrade_restart
from app.version import get_version

logger = logging.getLogger(__name__)

#: The two update paths, as recorded and reported.
PATH_PIP = 'pip'
PATH_INSTALLER = 'installer'

#: Triggers, so the record says who asked.
TRIGGER_AUTO_IDLE = 'auto_idle'
TRIGGER_MANUAL = 'manual'
TRIGGER_MANUAL_AFTER_24H = 'manual_after_24h'

PREFETCH_TIMEOUT_SECONDS = 900.0
DRY_RUN_TIMEOUT_SECONDS = 300.0

#: How long the Unix apply watcher waits for the detached
#: ``vibe-seller upgrade`` to change the installed version.
APPLY_TIMEOUT_SECONDS = 15 * 60

RECORD_NAME = 'last.json'
#: One apply at a time, machine-wide (review 2 SHOULD 3).
APPLY_LOCK_NAME = 'apply.lock'


#: Outcome values in ``last.json``, as written by
#: ``app/pip_apply_helper.py``. Repeated there as literals because that
#: script must not import anything from the package it replaces, and the
#: repetition is pinned by
#: ``tests/unit/test_pip_apply_helper.py``.
ROLLED_BACK = 'rolled_back'
STATUS_OK = 'ok'
STATUS_FAILED = 'failed'


class ApplyInProgress(RuntimeError):
    """Another apply holds the single-flight lock.

    A distinct type because it is not a failure worth reporting as a
    500: the router turns it into a 409, and the UI says "wait for the
    one already running" rather than "the updater is broken"."""


class PrefetchError(RuntimeError):
    """The target could not be fetched into the cache (yet)."""


# ── where things live ────────────────────────────────────────────────


def vibe_home() -> Path:
    """The app's data root, as this process was told to see it.

    Late import: ``app.config`` creates the data directory at import
    time, a side effect that belongs to server boot, not to every
    importer.
    """
    from app.config import VIBE_SELLER_DIR  # noqa: PLC0415

    return VIBE_SELLER_DIR


def updates_dir() -> Path:
    """``<VIBE_HOME>/updates``."""
    return vibe_home() / 'updates'


def record_path() -> Path:
    return updates_dir() / RECORD_NAME


def is_windows_bundle() -> bool:
    """The installer-bundle layout the pip path exists for.

    THE question for every branch in this module, asked once: ``app/bundle.py``
    answers it from the install layout (a Windows install made by the
    installer has a bundle dir above the venv; nothing else does). Scattered
    ``sys.platform`` checks instead would let one branch disagree with
    another — a venv on Linux that happens to be laid out like a bundle
    would get Windows commands, and vice versa.
    """
    return bundle.app_root() is not None


def venv_python() -> str:
    """The interpreter of the venv being updated."""
    return sys.executable


def uv_binary() -> str:
    """The uv that will do the install.

    Windows uses the bundle's own ``{app}\\uv.exe`` — the one that built
    this venv, whose version the bundle fingerprint pins. Any uv found
    on PATH could be a different one that resolves differently.
    """
    if is_windows_bundle():
        app = bundle.app_root()
        assert app is not None  # is_windows_bundle just said so
        return str(app / 'uv.exe')
    found = shutil.which('uv')
    if not found:
        raise PrefetchError('uv is not on PATH')
    return found


def prefetch_python() -> str:
    """An interpreter to resolve the target with, outside the install.

    On Windows that is the bundle's own base Python (``{app}\\python\\
    python.exe``): same version and platform as the venv it built, so
    the wheels it resolves are the ones the venv will install, and it is
    not an install target.

    Elsewhere: ``sys._base_executable`` (what venvs record; only when it
    lives outside this venv), then the usual names under
    ``<base_prefix>/bin`` — Homebrew/Debian/python.org bases often ship
    ``python3`` or ``python3.X`` and no bare ``python``. Finding none
    fails CLOSED: with no interpreter outside the venv there is no safe
    prefetch, and falling back to the dangerous one is the bug this
    function exists to prevent.
    """
    if is_windows_bundle():
        app = bundle.app_root()
        assert app is not None
        base = app / 'python' / 'python.exe'
        if not base.is_file():
            raise PrefetchError(f'the bundled base python is missing: {base}')
        return str(base)
    prefix = Path(sys.prefix).resolve()
    candidates: list[str] = []
    base_exe = getattr(sys, '_base_executable', '') or ''
    if base_exe:
        candidates.append(base_exe)
    bin_dir = Path(sys.base_prefix) / 'bin'
    ver = f'python{sys.version_info[0]}.{sys.version_info[1]}'
    candidates += [str(bin_dir / n) for n in (ver, 'python3', 'python')]
    for cand in candidates:
        try:
            resolved = Path(cand).resolve()
        except OSError:
            continue
        if not resolved.exists():
            continue
        if resolved.is_relative_to(prefix):
            # Inside the tool venv — exactly the interpreter that must
            # never be handed to `uv tool run`.
            continue
        return str(resolved)
    raise PrefetchError(
        'no base interpreter found for the prefetch (refusing to use the '
        'installed tool venv python)'
    )


# ── the commands ─────────────────────────────────────────────────────


def warm_cache_argv(version: str, *args: str) -> list[str]:
    """``uv tool run`` the target's CLI in an ephemeral env.

    Resolves and downloads the pinned version and its dependencies into
    the shared uv cache, then runs the fresh CLI — which proves the
    wheels are usable, not merely fetched. The pin mirrors
    ``app/cli.py``'s nightly rule (an exact ``==`` of a pre-release is
    allowed without enabling pre-releases globally).
    """
    return [
        uv_binary(),
        'tool',
        'run',
        '--from',
        f'vibe-seller=={version}',
        '--python',
        prefetch_python(),
        'vibe-seller',
        *args,
    ]


def bundle_wheels_dir() -> Path | None:
    """``{app}\\wheels`` — the wheel set the last installer laid down."""
    app = bundle.app_root()
    if app is None:
        return None
    wheels = app / 'wheels'
    return wheels if wheels.is_dir() else None


def bundle_covers(version: str) -> bool:
    """Whether the bundle's own wheel set still carries *version*.

    True only for the version the installer shipped with. After one pip
    update the installed version exists nowhere in ``{app}\\wheels`` —
    which is exactly why a rollback cannot be ``--no-index`` alone
    (review 2 MUST 1), and why the cache has to hold it too.
    """
    wheels = bundle_wheels_dir()
    if wheels is None:
        return False
    stem = f'vibe_seller-{version}-'
    try:
        return any(path.name.startswith(stem) for path in wheels.iterdir())
    except OSError:
        return False


def find_links() -> list[str]:
    """Every local wheel source the apply may resolve from, in order.

    The environment first, because the prefetch reads it and the apply
    must not see a narrower world than the check that approved it; then
    ``{app}\\wheels``, the set the installer laid down, which a second
    local source the apply may also fall back to.

    They cannot be passed as one flag each way round: ``--find-links``
    on the command line REPLACES ``UV_FIND_LINKS`` in the environment
    (uv 0.5.18, measured on the Windows host — the env alone resolves
    the wheel, env-plus-flag does not). Naming only the bundle's wheels
    therefore drops whatever the environment configured: a corporate or
    CN mirror, and the fixture directories the end-to-end legs use. The
    consequence is silent and total — the offline dry run refuses, the
    pip path is abandoned, and every install quietly takes the ~700 MB
    installer path for every release.
    """
    sources: list[str] = []
    env = (os.environ.get('UV_FIND_LINKS') or '').strip()
    if env:
        sources += [part.strip() for part in env.split(',') if part.strip()]
    wheels = bundle_wheels_dir()
    if wheels is not None:
        sources.append(str(wheels))
    return sources


def apply_command(version: str, *, dry_run: bool = False) -> list[str]:
    """The Windows pip apply, as one argv.

    The dry-run gate and the real apply are built HERE and nowhere else,
    differing by one flag: what was proven complete is what runs.

    ``--offline`` is the point. uv may only use what the cache already
    holds, so a success means an unattended restart will not stall on a
    network fetch, and a failure means the release changed dependency
    bytes the bundle has no copy of — which is the installer's job.
    """
    argv = [
        uv_binary(),
        'pip',
        'install',
        '--python',
        venv_python(),
    ]
    if dry_run:
        argv.append('--dry-run')
    argv += ['--offline']
    for source in find_links():
        argv += ['--find-links', source]
    argv += [
        # Replace the app's own files even when the version looks
        # unchanged, as BuildRuntimeEnv does.
        '--reinstall-package',
        'vibe-seller',
        f'vibe-seller=={version}',
    ]
    return argv


# ── prefetch ─────────────────────────────────────────────────────────


def _run(
    argv: list[str], timeout: float, *, stream: bool = False
) -> subprocess.CompletedProcess:
    """Run a uv command against the quickest package index, with the
    proxy decided for it, and once more against the next index if it
    fails (``app/download_sources.py``).

    uv reads only the ``*_proxy`` env vars — never the OS proxy a CN
    user switches on — and does not ask whether an exported one still
    works, so the fetch would sit on a dead network until the timeout
    (15 minutes). An ``--offline`` command reads nothing from the
    network and is run as is.

    *stream* leaves the output on this process's terminal instead of
    capturing it: ``vibe-seller upgrade`` shows a person every
    dependency as it is prepared.
    """
    logger.info('pip update: %s', ' '.join(argv))

    def run(env: dict[str, str] | None) -> subprocess.CompletedProcess:
        if stream:
            return subprocess.run(argv, timeout=timeout, env=env)
        return subprocess.run(  # noqa: S603
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            encoding='utf-8',
        )

    if '--offline' in argv:
        return run(None)
    # The quickest index, then the next (app/download_sources.py). When
    # every try fails, the FIRST failure is the one reported: a retry
    # against another index only adds its own follow-on error (a missing
    # find-links directory, a lagging mirror), and that must never
    # replace the cause — an npm registry that could not be reached.
    tried: list[subprocess.CompletedProcess] = []

    def run_once(env: dict[str, str] | None) -> subprocess.CompletedProcess:
        done = run(env)
        tried.append(done)
        return done

    last = download_sources.run_pypi_install(run_once)
    if last.returncode != 0 and tried:
        return tried[0]
    return last


def _prepare_run(
    argv: list[str], what: str, *, stream: bool
) -> subprocess.CompletedProcess:
    """:func:`_run` for one prepare step: a step that runs past the
    prefetch bound is a step that failed, said as such."""
    try:
        if stream:
            return _run(argv, PREFETCH_TIMEOUT_SECONDS, stream=True)
        return _run(argv, PREFETCH_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise PrefetchError(
            f'{what}: no answer within {PREFETCH_TIMEOUT_SECONDS:.0f}s'
        ) from None


def _tail(done: subprocess.CompletedProcess) -> str:
    """The end of what a failed command said, its ERRORS first: a step
    that logs progress on stdout (npm's ``==>`` lines, uv's resolution)
    would otherwise push the error itself out of the tail."""
    err = (done.stderr or '').strip()
    return err[-400:] if err else (done.stdout or '').strip()[-400:]


def _assert_install_untouched() -> None:
    """A prefetch that moved the installed version applied an update
    nobody asked for. Refuse to continue rather than explain it later."""
    on_disk = upgrade_restart.installed_version()
    if on_disk != get_version():
        raise PrefetchError(
            f'the prefetch moved the installed tool to {on_disk} — '
            'refusing to continue (an update must never apply itself)'
        )


def warm(version: str, *, stream: bool = False) -> None:
    """Fetch the target and its dependencies into the uv cache."""
    done = _prepare_run(
        warm_cache_argv(version, '--version'),
        f'fetching vibe-seller=={version}',
        stream=stream,
    )
    if done.returncode != 0:
        raise PrefetchError(
            f'uv could not fetch vibe-seller=={version} '
            f'({done.returncode}): {_tail(done)}'
        )
    _assert_install_untouched()


def pre_install_browser(version: str, *, stream: bool = False) -> None:
    """Fetch the Chromium the TARGET's Playwright pins (macOS/Linux).

    Run from the target's ephemeral env, so it is the new version's code
    and the new Playwright choosing the revision — and it uses the same
    npmmirror/CDN fallback ``vibe-seller install-browser`` has. Chromium
    installs into Playwright's own per-revision directory, beside the
    one the running version uses, so this step already puts it in
    place without touching the running install.

    Required: the update is ready only once the browser it needs is
    there. A restart that would have to download ~150 MB is an update
    that may never finish.
    """
    if is_windows_bundle():
        # The browser is part of the bundle: a pip update cannot change
        # which revision is installed, and the fingerprint already said
        # it did not.
        return
    done = _prepare_run(
        warm_cache_argv(version, 'install-browser'),
        f'installing the browser of {version}',
        stream=stream,
    )
    if done.returncode != 0:
        raise PrefetchError(
            f'could not install the browser vibe-seller {version} needs '
            f'({done.returncode}): {_tail(done)}'
        )
    _assert_install_untouched()


def prepare_claude_cli(
    version: str, home: Path, *, stream: bool = False
) -> None:
    """Prepare the TARGET's Claude Code CLI, beside the running one.

    The target's own ``vibe-seller prepare-claude-cli`` runs (so the pin
    is the target's ``app/bundle_pins.json``) and installs the CLI into
    ``<home>/updates/claude-cli/<version>/``, proving it runs there
    (``app/claude_cli_install.py``). The switch then only moves that
    directory into place — no npm at switch time.
    """
    if is_windows_bundle():
        # The bundle ships claude.exe; a pip update on Windows exists
        # only when the fingerprint says the bundled CLI did not change.
        return
    stage = claude_cli_install.stage_dir(home, version)
    done = _prepare_run(
        warm_cache_argv(version, 'prepare-claude-cli', '--into', str(stage)),
        f'preparing the Claude Code CLI of {version}',
        stream=stream,
    )
    if done.returncode != 0:
        raise PrefetchError(
            f'could not prepare the Claude Code CLI vibe-seller {version} '
            f'needs ({done.returncode}): {_tail(done)}'
        )
    _assert_install_untouched()


def latest_on_index() -> str:
    """The newest stable vibe-seller the package index offers.

    Asked of uv (``vibe-seller@latest``), so the answer comes from the
    same sources an install reads — a configured mirror, a find-links
    directory — and, like ``uv tool upgrade``, never names a
    pre-release. It also warms the cache for that version.
    """
    argv = [
        uv_binary(),
        'tool',
        'run',
        '--from',
        'vibe-seller@latest',
        '--python',
        prefetch_python(),
        'vibe-seller',
        '--version',
    ]
    done = _prepare_run(
        argv, 'asking the index for the newest release', stream=False
    )
    words = (done.stdout or '').split()
    if done.returncode != 0 or not words:
        raise PrefetchError(
            f'could not ask the index for the newest vibe-seller '
            f'({done.returncode}): {_tail(done)}'
        )
    return words[-1]


def prepare_steps(
    version: str, home: Path, *, stream: bool = False
) -> list[tuple[str, Callable[[], None]]]:
    """Everything *version* needs, fetched while the running version is
    left alone — THE list of steps, for the in-app update and for
    ``vibe-seller upgrade`` alike.

    Each step raises :class:`PrefetchError` when it cannot finish; the
    update is ready only when all of them did. The switch that follows
    (``vibe-seller upgrade --version X --prepared``) reads only what
    these left on disk.
    """
    kw = {'stream': True} if stream else {}
    return [
        ('fetch the release', lambda: warm(version, **kw)),
        (
            'pre-install its browser',
            lambda: pre_install_browser(version, **kw),
        ),
        (
            'prepare its Claude Code CLI',
            lambda: prepare_claude_cli(version, home, **kw),
        ),
    ]


def keep_rollback_warm() -> None:
    """Hold the RUNNING version's wheels in the cache (macOS/Linux).

    The apply helper's recovery path is `uv tool install --force
    vibe-seller==<old>`; that is offline only while the old wheels are
    still in the cache, and nothing guarantees they survived months of
    other installs. Warming it here costs one resolution per update
    check; the alternative is a rollback that needs a network the failed
    update may not have.

    Best effort — a machine that cannot re-fetch what it already has
    installed is not a reason to skip the update."""
    current = get_version()
    if is_windows_bundle() and bundle_covers(current):
        # The installer's own wheel set still holds this version, so a
        # rollback can already be offline without the cache. From the
        # first pip update on it does NOT, and the cache is what has to
        # carry it (review 2 MUST 1).
        return
    try:
        done = _run(
            warm_cache_argv(current, '--version'), PREFETCH_TIMEOUT_SECONDS
        )
        if done.returncode != 0:
            logger.info(
                'could not warm the rollback copy of %s: %s',
                current,
                _tail(done),
            )
    except Exception as exc:  # noqa: BLE001 — insurance, not a gate
        logger.info('rollback warm-up failed for %s: %s', current, exc)
    else:
        _assert_install_untouched()


def offline_apply_proven(version: str) -> str | None:
    """None when the offline apply is complete, else why it is not.

    The dry run is the only check that says "applying this will need
    nothing from the network", because it resolves the exact command
    against the exact venv it will be installed into.
    """
    try:
        done = _run(
            apply_command(version, dry_run=True), DRY_RUN_TIMEOUT_SECONDS
        )
    except OSError as exc:
        return f'could not run the offline check: {exc}'
    if done.returncode != 0:
        return (
            f'the offline install would not be complete '
            f'({done.returncode}): {_tail(done)}'
        )
    return None


def available() -> bool:
    """Whether the pip path can run here at all, shape-of-install aside.

    Checked per cycle, because a bundle missing its uv.exe or base
    python is a bundle that can only be replaced by an installer.
    """
    if is_windows_bundle():
        app = bundle.app_root()
        if app is None:
            return False
        return (app / 'uv.exe').is_file() and (
            app / 'python' / 'python.exe'
        ).is_file()
    return shutil.which('uv') is not None


# ── the record ───────────────────────────────────────────────────────


def apply_in_progress() -> str | None:
    """A message when another apply holds the lock, else None.

    The lock is advisory but OS-owned (``flock`` / ``msvcrt.locking``),
    so a helper that died releases it with its process table — no
    stale-lock timer, and no machine that can never update again. This is
    the server-side probe, which turns a second "update now" click into
    a 409; the helper takes the same lock for its whole run, which is
    what serialises two servers sharing one ``VIBE_HOME``.
    """
    path = updates_dir() / APPLY_LOCK_NAME
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            _lock(fd, non_blocking=True)
        except OSError:
            try:
                pid = os.read(fd, 32).decode('ascii', 'replace').strip()
            except OSError:
                pid = '?'
            return (
                f'another update is being applied (pid {pid}) — try '
                'again once it finishes'
            )
        return None
    finally:
        os.close(fd)


def _lock(fd: int, non_blocking: bool) -> None:
    """Take byte 0 of *fd* exclusively, for the lifetime of the process."""
    if is_windows_bundle():
        import msvcrt  # noqa: PLC0415 — Windows-only module

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(
            fd,
            msvcrt.LK_NBLCK if non_blocking else msvcrt.LK_LOCK,
            1,
        )
        return
    import fcntl  # noqa: PLC0415 — POSIX-only module

    mode = fcntl.LOCK_EX
    if non_blocking:
        mode |= fcntl.LOCK_NB
    fcntl.flock(fd, mode)


def read_record() -> dict | None:
    """``<VIBE_HOME>/updates/last.json``, or None."""
    try:
        doc = json.loads(record_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def record_mtime() -> float:
    """The record's mtime, or 0 when there is none.

    How an apply watcher notices a NEW record: mtime is a number that
    cannot tie, where a second-resolution timestamp in the document
    could."""
    try:
        return record_path().stat().st_mtime
    except OSError:
        return 0.0


def write_record(doc: dict) -> None:
    where = updates_dir()
    where.mkdir(parents=True, exist_ok=True)
    record_path().write_text(
        json.dumps(doc, indent=2, sort_keys=True), encoding='utf-8'
    )


def mark_record_reported() -> None:
    doc = read_record()
    if not doc or doc.get('reported'):
        return
    doc['reported'] = True
    write_record(doc)
