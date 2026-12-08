"""Tests for WorkspaceManager._ensure_venv bootstrapping.

Verifies that after venv creation, pip and uv are actually
usable inside the venv (not just that binaries exist).
"""

import asyncio
import os
import pathlib
import shutil
from unittest.mock import AsyncMock, patch

import pytest

from app.errors import LaunchError
from app.platform import venv_bin_dir, venv_executable, venv_python
from app.workspace.manager import WorkspaceManager
import app.workspace.proc_guard as proc_guard


@pytest.fixture
def ws(tmp_path):
    """WorkspaceManager rooted at a temp directory."""
    return WorkspaceManager(root=tmp_path)


@pytest.mark.unit
class TestEnsureVenv:
    async def test_venv_has_working_pip(self, ws, tmp_path):
        """pip must be importable and pip3 must run."""
        if not shutil.which('uv'):
            pytest.skip('uv not installed')
        await ws._ensure_venv()

        pip = venv_executable(tmp_path / '.venv', 'pip')
        assert pip.exists(), f'pip binary missing at {pip}'

        proc = await asyncio.create_subprocess_exec(
            str(pip),
            '--version',
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc.wait()
        assert proc.returncode == 0, 'pip --version failed'

    async def test_venv_has_working_uv(self, ws, tmp_path):
        """uv must be installed and runnable in the venv."""
        if not shutil.which('uv'):
            pytest.skip('uv not installed')
        await ws._ensure_venv()

        uv = venv_executable(tmp_path / '.venv', 'uv')
        assert uv.exists(), f'uv binary missing at {uv}'

        proc = await asyncio.create_subprocess_exec(
            str(uv),
            '--version',
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc.wait()
        assert proc.returncode == 0, 'uv --version failed'

    async def test_venv_idempotent(self, ws, tmp_path):
        """Calling _ensure_venv twice must not error."""
        if not shutil.which('uv'):
            pytest.skip('uv not installed')
        await ws._ensure_venv()
        await ws._ensure_venv()  # second call is a no-op

        pip = venv_executable(tmp_path / '.venv', 'pip')
        assert pip.exists()

    async def test_rebootstraps_existing_venv_missing_tools(self, ws, tmp_path):
        """If venv exists but pip/uv are missing, re-bootstrap."""
        if not shutil.which('uv'):
            pytest.skip('uv not installed')
        await ws._ensure_venv()

        # Simulate a pre-existing broken venv by removing tools
        pip = venv_executable(tmp_path / '.venv', 'pip')
        uv = venv_executable(tmp_path / '.venv', 'uv')
        pip.unlink()
        uv.unlink()

        # Should detect missing tools and re-bootstrap
        await ws._ensure_venv()

        assert pip.exists()
        assert uv.exists()

    async def test_venv_has_working_python(self, ws, tmp_path):
        """python must be runnable in the venv."""
        if not shutil.which('uv'):
            pytest.skip('uv not installed')
        await ws._ensure_venv()

        py = venv_python(tmp_path / '.venv')
        assert py.exists(), f'python binary missing at {py}'

        proc = await asyncio.create_subprocess_exec(
            str(py),
            '--version',
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=10)
        assert proc.returncode == 0, (
            f'python --version failed: {stderr.decode()}'
        )

    async def test_broken_venv_python_recreated(self, ws, tmp_path):
        """Broken python binary triggers venv recreation."""
        if not shutil.which('uv'):
            pytest.skip('uv not installed')
        await ws._ensure_venv()

        # Corrupt python: replace with a 0-byte file
        py = venv_python(tmp_path / '.venv')
        venv_bin = venv_bin_dir(tmp_path / '.venv')
        python_link = venv_bin / 'python'
        for p in (py, python_link):
            if p.is_symlink() or p.exists():
                p.unlink()
            p.write_bytes(b'')
            p.chmod(0o755)

        # _ensure_venv should detect broken python and recreate
        await ws._ensure_venv()

        # python must now work
        proc = await asyncio.create_subprocess_exec(
            str(py),
            '--version',
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=10)
        assert proc.returncode == 0, (
            f'python still broken after recreation: {stderr.decode()}'
        )

    async def test_recreated_venv_uses_symlinks(self, ws, tmp_path):
        """Recreated venv should use symlinks, not copies."""
        if not shutil.which('uv'):
            pytest.skip('uv not installed')
        if os.name == 'nt':
            pytest.skip('Windows venvs use copies, not symlinks')
        await ws._ensure_venv()

        # Corrupt python
        venv_bin = venv_bin_dir(tmp_path / '.venv')
        py = venv_python(tmp_path / '.venv')
        python_link = venv_bin / 'python'
        for p in (py, python_link):
            if p.is_symlink() or p.exists():
                p.unlink()
            p.write_bytes(b'')
            p.chmod(0o755)

        # Recreate
        await ws._ensure_venv()

        # python and python3 should be symlinks (uv venv default)
        python_bin = venv_bin / 'python'
        python3_bin = venv_bin / 'python3'
        assert await asyncio.to_thread(os.path.islink, str(python_bin)), (
            f'python is not a symlink: {python_bin}'
        )
        assert await asyncio.to_thread(os.path.islink, str(python3_bin)), (
            f'python3 is not a symlink: {python3_bin}'
        )


class _HangProc:
    """A subprocess stand-in whose communicate() can hang forever."""

    def __init__(self, *, hang: bool = True, returncode: int = 0):
        self.pid = -1
        self._hang = hang
        self.returncode = None
        self._rc = returncode
        self.killed = False
        self._dead = asyncio.Event()

    async def communicate(self):
        if self._hang:
            # A real child's pipes close when it is killed.
            await self._dead.wait()
        self.returncode = self._rc if not self.killed else -9
        return (b'', b'')

    def kill(self):
        self.killed = True
        self.returncode = -9
        self._dead.set()

    async def wait(self):
        return self.returncode


@pytest.mark.unit
class TestVenvHangGuard:
    async def test_hung_uv_venv_killed_lock_freed_launch_error(
        self, ws, tmp_path, monkeypatch
    ):
        """A ``uv venv`` that never answers is killed INSIDE the lock,
        the partial venv dir is removed, and the caller gets a typed
        LaunchError — never an infinite wait that parks the task
        launch (and, via the held lock, the knowledge page's venv
        wait) behind a hung child. The wait_for makes a kill-path
        regression a fast FAILURE here instead of a wedged tier (the
        Windows round-1 unit run hung on this test forever)."""
        monkeypatch.setattr(proc_guard, '_SAMPLE_INTERVAL_S', 0.05)
        monkeypatch.setattr(proc_guard, '_NO_PROGRESS_S', 0.2)
        monkeypatch.setattr(proc_guard, '_NO_PROGRESS_FALLBACK_S', 0.2)
        monkeypatch.setattr(proc_guard, '_io_progress', lambda pids: None)
        monkeypatch.setattr(
            proc_guard, '_fallback_dirs', lambda: [pathlib.Path('/nonexistent')]
        )
        proc = _HangProc()
        with patch(
            'asyncio.create_subprocess_exec', new_callable=AsyncMock
        ) as mock_exec:
            mock_exec.return_value = proc
            with pytest.raises(LaunchError) as exc:
                await asyncio.wait_for(ws._ensure_venv(), timeout=15)
        # The child is dead, the lock is free, the partial dir is gone.
        assert proc.killed is True
        assert ws._venv_lock.locked() is False
        assert not await asyncio.to_thread((tmp_path / '.venv').exists)
        assert exc.value.category == 'env_prepare_failed'

    async def test_the_windows_kill_path_still_kills_the_leader(
        self, ws, tmp_path, monkeypatch
    ):
        """THE WINDOWS ROUND-1 HANG, simulated on any OS. kill_tree on
        Windows delegates to taskkill and (before the fix) RETURNED
        right after it — taskkill is best-effort, and for a process it
        does not reach it does nothing, so the leader stayed alive,
        communicate() never returned, and the whole unit tier wedged
        on this test forever. taskkill is stubbed to the no-op it is
        for a pid that is not a real Windows process; the psutil
        sweep must still end the leader on every platform."""
        monkeypatch.setattr(proc_guard, '_SAMPLE_INTERVAL_S', 0.05)
        monkeypatch.setattr(proc_guard, '_NO_PROGRESS_S', 0.2)
        monkeypatch.setattr(proc_guard, '_NO_PROGRESS_FALLBACK_S', 0.2)
        monkeypatch.setattr(proc_guard, '_io_progress', lambda pids: None)
        monkeypatch.setattr(
            proc_guard, '_fallback_dirs', lambda: [pathlib.Path('/nonexistent')]
        )
        monkeypatch.setattr(proc_guard, 'IS_WINDOWS', True)

        async def _noop_taskkill(pid, timeout=3.0):
            pass

        monkeypatch.setattr(proc_guard, 'taskkill_tree', _noop_taskkill)
        proc = _HangProc()
        with patch(
            'asyncio.create_subprocess_exec', new_callable=AsyncMock
        ) as mock_exec:
            mock_exec.return_value = proc
            with pytest.raises(LaunchError):
                await asyncio.wait_for(ws._ensure_venv(), timeout=15)
        assert proc.killed is True
        assert ws._venv_lock.locked() is False

    async def test_fast_failing_uv_venv_is_typed_launch_error(
        self, ws, tmp_path, monkeypatch
    ):
        """A uv venv that fails outright (no hang, no dir) raises the
        same typed LaunchError the pipeline maps to
        ``error_category='env_prepare_failed'``."""

        async def _fail_exec(*_a, **_kw):
            return _HangProc(hang=False, returncode=2)

        with patch('asyncio.create_subprocess_exec', side_effect=_fail_exec):
            with pytest.raises(LaunchError):
                await ws._ensure_venv()
        assert ws._venv_lock.locked() is False
