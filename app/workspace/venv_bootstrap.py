"""Agent-venv bootstrap helpers.

Extracted from ``WorkspaceManager`` so the venv-creation cluster (dir
creation + tool checks + pip/uv bootstrap) lives in its own focused
module rather than inflating ``manager.py``. Behaviour is unchanged —
these were ``@staticmethod``s / methods taking ``venv_dir`` and are
now plain module functions. Tests exercise them through
``WorkspaceManager._ensure_venv`` (see
``tests/unit/test_workspace/test_venv_bootstrap.py``).
"""

import asyncio
import contextlib
import logging
from pathlib import Path
import shutil
import time

from app import download_sources
from app.errors import LaunchError
from app.platform import agent_venv_python, venv_executable, venv_python
from app.workspace import proc_guard

logger = logging.getLogger(__name__)


async def venv_tools_ok(venv_dir: Path) -> bool:
    """Check python runs and pip/uv exist in the venv."""
    pip = venv_executable(venv_dir, 'pip')
    uv = venv_executable(venv_dir, 'uv')
    if not (pip.exists() and uv.exists()):
        return False
    return await python_runnable(venv_dir)


async def python_runnable(venv_dir: Path) -> bool:
    """Check if python in the venv is executable."""
    py = venv_python(venv_dir)
    if not py.exists():
        return False
    try:
        proc = await asyncio.create_subprocess_exec(
            str(py),
            '--version',
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await asyncio.wait_for(proc.communicate(), timeout=2)
        return proc.returncode == 0
    except TimeoutError:
        # Kill the hung process to avoid leaking it.
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
        return False
    except OSError:
        return False


async def bootstrap_venv_tools(venv_dir: Path) -> None:
    """Install pip and uv into the venv.

    Guarded by the no-progress watchdog (``proc_guard.run_guarded``):
    a bootstrap child that stops making progress is tree-killed and
    the failure logged — tolerated, like any other bootstrap failure,
    so a restricted-network install still gets an agent that answers
    (the venv dir exists; only skill scripts are degraded until the
    network allows the install)."""
    python = str(venv_python(venv_dir))

    async def install(env: dict[str, str]) -> bool:
        proc = await asyncio.create_subprocess_exec(
            'uv',
            'pip',
            'install',
            'pip',
            'uv',
            '--reinstall',
            '--python',
            python,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        timed_out, (_out, stderr_bytes) = await proc_guard.run_guarded(
            proc, what='pip/uv bootstrap'
        )
        if timed_out:
            logger.warning('Pip/uv bootstrap stalled — child killed (network?)')
            return False
        if proc.returncode != 0:
            stderr = stderr_bytes.decode() if stderr_bytes else ''
            logger.warning('Failed to bootstrap pip/uv in venv: %s', stderr)
            return False
        return True

    # The quickest index, then the next one (app/download_sources.py).
    if await download_sources.run_pypi_install_async(install):
        logger.info('Bootstrapped pip and uv into agent venv')


async def ensure_venv_dir_locked(venv_dir: Path, forget_deps=None) -> None:
    """Create the venv DIRECTORY if missing (caller holds the venv lock).

    ``forget_deps`` (a callable) fires whenever the recorded skill-dep
    hashes are invalidated — the venv was created fresh or the old,
    broken one removed — so the manager can clear the skills' records
    (its ownership; this module never touches skills_sync).
    """
    if venv_dir.exists():
        # Is python3 itself broken (not just missing tools)?
        if not await python_runnable(venv_dir):
            logger.warning('Venv python3 broken, recreating: %s', venv_dir)
            broken = venv_dir.with_name(f'.venv.broken.{time.time_ns()}')
            try:
                venv_dir.rename(broken)
            except (FileNotFoundError, FileExistsError):
                pass  # concurrent caller handled it
            try:
                await asyncio.to_thread(shutil.rmtree, broken)
            except Exception:
                logger.warning(
                    'Failed to remove broken venv: %s', broken, exc_info=True
                )
            if forget_deps is not None:
                forget_deps()
            # Fall through to create fresh venv
        else:
            # The directory exists and its python runs: the
            # directory need is SATISFIED. Re-running ``uv venv``
            # here would fail on the existing dir (and, tools
            # missing, rmtree it below!) — re-bootstrapping tools
            # is ``_ensure_venv``'s step, not this one's.
            return
    logger.info('Creating shared agent venv at %s', venv_dir)
    # ``uv venv`` may download a managed Python (astral-sh/
    # python-build-standalone, GitHub releases, or its mirror when
    # that is quicker) when no local interpreter matches — a
    # DOWNLOAD, so its source and proxy come from the shared layer
    # (app/download_sources.py) like every other download.
    proc = await asyncio.create_subprocess_exec(
        'uv',
        'venv',
        str(venv_dir),
        '--python',
        agent_venv_python(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=await asyncio.to_thread(download_sources.python_download_env),
    )
    timed_out, (_out, stderr_bytes) = await proc_guard.run_guarded(
        proc, what='uv venv'
    )
    if timed_out or proc.returncode != 0:
        # Kill/tree-kill and venv-dir cleanup already happened in
        # the guard; a partial venv dir must not survive (PATH
        # wiring would prepend a broken bin for the whole session)
        # — unless someone else finished a build concurrently.
        if venv_dir.exists() and await venv_tools_ok(venv_dir):
            return
        await asyncio.to_thread(shutil.rmtree, venv_dir, True)
        stderr = stderr_bytes.decode() if stderr_bytes else ''
        raise LaunchError(
            f'Failed to create agent venv at {venv_dir}: '
            + ('no progress (network?)' if timed_out else stderr)
        )
    if forget_deps is not None:
        forget_deps()
