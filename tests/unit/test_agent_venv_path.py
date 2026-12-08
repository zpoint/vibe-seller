"""Unit test: the task agent's python/pip must be the shared agent venv.

Guards against the infra bug where ``claude_backend`` pointed the agent's
``PATH`` / ``VIRTUAL_ENV`` at the server/install venv. On a packaged
install that venv is built by ``uv pip install`` with no pip seeded, so
an agent ``pip install X`` fails and the agent falls back to a stray
system Python — installing into a different interpreter than it runs
(the Windows symptom: landing on ``...\\Programs\\Python\\Python313``).
The fix points python/pip at the shared, pip-bootstrapped, reused agent
venv ``~/.vibe-seller/.venv`` (mirroring the workspace assistant).
"""

import os
from pathlib import Path
import shutil
import subprocess

import pytest

from app.ai.claude_backend import apply_agent_venv_path
from app.platform import venv_bin_dir

pytestmark = pytest.mark.unit


def _mkvenv(root: Path) -> Path:
    """Create a fake venv (its bin/Scripts dir) and return the bin dir."""
    bin_dir = venv_bin_dir(root)
    bin_dir.mkdir(parents=True, exist_ok=True)
    return bin_dir


class TestAgentVenvPath:
    def test_python_pip_resolve_to_shared_venv_not_server(self, tmp_path):
        """python/pip resolve to ~/.vibe-seller/.venv, ahead of the
        server venv, and VIRTUAL_ENV points at the shared venv."""
        vibe_home = tmp_path / 'vibe'
        shared_bin = _mkvenv(vibe_home / '.venv')
        server_bin = _mkvenv(tmp_path / 'server' / '.venv')

        env = {'PATH': '/usr/bin'}
        apply_agent_venv_path(
            env, store_slug=None, vibe_home=vibe_home, server_bin=server_bin
        )

        assert env['VIRTUAL_ENV'] == str(vibe_home / '.venv')
        parts = env['PATH'].split(os.pathsep)
        assert str(shared_bin) in parts, 'shared venv bin missing from PATH'
        assert str(server_bin) in parts
        # Shared venv must win python/pip resolution over the server venv.
        assert parts.index(str(shared_bin)) < parts.index(str(server_bin))

    def test_store_wrapper_sits_ahead_of_both_venvs(self, tmp_path):
        """The per-store browser-use wrapper must be first on PATH so
        every `browser-use` call goes through session/CDP injection."""
        vibe_home = tmp_path / 'vibe'
        shared_bin = _mkvenv(vibe_home / '.venv')
        server_bin = _mkvenv(tmp_path / 'server' / '.venv')
        store_bin = vibe_home / 'bin' / 'mystore'
        store_bin.mkdir(parents=True)

        env = {'PATH': '/usr/bin'}
        apply_agent_venv_path(
            env,
            store_slug='mystore',
            vibe_home=vibe_home,
            server_bin=server_bin,
        )

        parts = env['PATH'].split(os.pathsep)
        assert (
            parts.index(str(store_bin))
            < parts.index(str(shared_bin))
            < parts.index(str(server_bin))
        )

    def test_no_store_task_gets_web_wrapper(self, tmp_path):
        """A no-store (orchestrator) task falls back to the shared
        ``bin/_web`` wrapper so its `browser-use` calls go through
        session/CDP injection for the store-less web browser."""
        vibe_home = tmp_path / 'vibe'
        shared_bin = _mkvenv(vibe_home / '.venv')
        server_bin = _mkvenv(tmp_path / 'server' / '.venv')
        web_bin = vibe_home / 'bin' / '_web'
        web_bin.mkdir(parents=True)

        env = {'PATH': '/usr/bin'}
        apply_agent_venv_path(
            env,
            store_slug=None,
            vibe_home=vibe_home,
            server_bin=server_bin,
        )

        parts = env['PATH'].split(os.pathsep)
        assert (
            parts.index(str(web_bin))
            < parts.index(str(shared_bin))
            < parts.index(str(server_bin))
        )

    def test_no_store_task_without_web_wrapper_is_safe(self, tmp_path):
        """No-store task with no `bin/_web` dir yet: PATH is untouched by
        the wrapper step (no crash, nothing prepended)."""
        vibe_home = tmp_path / 'vibe'
        _mkvenv(vibe_home / '.venv')
        server_bin = _mkvenv(tmp_path / 'server' / '.venv')

        env = {'PATH': '/usr/bin'}
        apply_agent_venv_path(
            env,
            store_slug=None,
            vibe_home=vibe_home,
            server_bin=server_bin,
        )
        assert str(vibe_home / 'bin' / '_web') not in env['PATH']

    def test_regression_agent_not_pinned_to_server_venv(self, tmp_path):
        """The exact bug: the active env must NOT be the server venv.

        Reverting claude_backend to prepend only the server venv
        (``sys.executable``) and set ``VIRTUAL_ENV`` to it would make
        this fail.
        """
        vibe_home = tmp_path / 'vibe'
        _mkvenv(vibe_home / '.venv')
        server_venv = tmp_path / 'server' / '.venv'
        server_bin = _mkvenv(server_venv)

        env = {'PATH': '/usr/bin'}
        apply_agent_venv_path(
            env, store_slug=None, vibe_home=vibe_home, server_bin=server_bin
        )
        assert env['VIRTUAL_ENV'] != str(server_venv)


class TestBrowserUseGuardNeverFallsBackToLocalChrome:
    """Failure point 2: if the store wrapper is missing, bare `browser-use`
    must hit a guard that ERRORS — never fall through PATH to the real
    binary and attach to the user's local Chrome."""

    def test_guard_ahead_of_venvs_when_wrapper_absent(self, tmp_path):
        vibe_home = tmp_path / 'vibe'
        shared_bin = _mkvenv(vibe_home / '.venv')
        server_bin = _mkvenv(tmp_path / 'server' / '.venv')
        # No store wrapper dir created (the failure condition).

        env = {'PATH': '/usr/bin'}
        apply_agent_venv_path(
            env, store_slug='ghost', vibe_home=vibe_home, server_bin=server_bin
        )

        parts = env['PATH'].split(os.pathsep)
        guard_bin = str(vibe_home / 'bin' / '_guard')
        assert guard_bin in parts, 'guard dir must be on PATH'
        # Guard must resolve `browser-use` BEFORE either venv (real binary).
        assert parts.index(guard_bin) < parts.index(str(shared_bin))
        assert parts.index(guard_bin) < parts.index(str(server_bin))

    def test_guard_script_errors_not_silent(self, tmp_path):
        vibe_home = tmp_path / 'vibe'
        _mkvenv(vibe_home / '.venv')
        apply_agent_venv_path(
            env={'PATH': '/usr/bin'},
            store_slug='ghost',
            vibe_home=vibe_home,
            server_bin=_mkvenv(tmp_path / 'srv' / '.venv'),
        )
        guard = vibe_home / 'bin' / '_guard' / 'browser-use'
        assert guard.is_file(), 'guard browser-use must be written'
        r = subprocess.run(
            ['bash', str(guard)],
            capture_output=True,
            text=True,
            encoding='utf-8',
        )
        assert r.returncode != 0, (
            'guard must EXIT NON-ZERO (error, not fallback)'
        )
        assert 'local Chrome' in r.stderr

    def test_real_wrapper_wins_over_guard(self, tmp_path):
        vibe_home = tmp_path / 'vibe'
        _mkvenv(vibe_home / '.venv')
        server_bin = _mkvenv(tmp_path / 'server' / '.venv')
        store_bin = vibe_home / 'bin' / 'mystore'
        store_bin.mkdir(parents=True)

        env = {'PATH': '/usr/bin'}
        apply_agent_venv_path(
            env,
            store_slug='mystore',
            vibe_home=vibe_home,
            server_bin=server_bin,
        )

        parts = env['PATH'].split(os.pathsep)
        guard_bin = str(vibe_home / 'bin' / '_guard')
        # Wrapper must sit AHEAD of the guard (real wrapper wins).
        assert parts.index(str(store_bin)) < parts.index(guard_bin)

    # The raw console scripts the browser-use / browser-harness packages
    # drop into the venv bins. Each reaches the real binary, so `bu
    # <<'PY'` would skip the wrapper AND the guard and attach to the
    # user's own Chrome — the exact hole the guard exists for.
    _ALIASES = (
        'bu',
        'browser',
        'browseruse',
        'browser-use-tui',
        'browser-harness',
        'browser-harness-mcp',
    )

    def test_alias_shims_resolve_to_guard_not_venv(self, tmp_path):
        """Every alias name must resolve to the guard shim under the PATH
        `apply_agent_venv_path` builds — never to the venv's real copy."""
        vibe_home = tmp_path / 'vibe'
        server_bin = _mkvenv(tmp_path / 'server' / '.venv')
        for name in self._ALIASES + ('browser-use',):
            script = server_bin / name
            script.write_text('#!/usr/bin/env bash\nexit 0\n', encoding='utf-8')
            script.chmod(0o755)

        env = {'PATH': str(server_bin)}
        apply_agent_venv_path(
            env, store_slug='ghost', vibe_home=vibe_home, server_bin=server_bin
        )
        guard_dir = vibe_home / 'bin' / '_guard'
        for name in self._ALIASES:
            resolved = shutil.which(name, path=env['PATH'])
            assert resolved == str(guard_dir / name), name

    def test_alias_shims_error_loudly(self, tmp_path):
        vibe_home = tmp_path / 'vibe'
        server_bin = _mkvenv(tmp_path / 'server' / '.venv')
        env = {'PATH': str(server_bin)}
        apply_agent_venv_path(
            env, store_slug='ghost', vibe_home=vibe_home, server_bin=server_bin
        )
        for name in self._ALIASES:
            shim = vibe_home / 'bin' / '_guard' / name
            assert shim.is_file(), name
            r = subprocess.run(
                ['bash', str(shim)],
                capture_output=True,
                text=True,
                encoding='utf-8',
            )
            assert r.returncode != 0, name
            assert 'browser-use' in r.stderr, name

    def test_alias_shims_suffice_below_a_real_wrapper(self, tmp_path):
        """The wrapper dir carries only `browser-use`: with it present,
        aliases must fall through to the guard shims while `browser-use`
        still resolves to the wrapper. No per-wrapper alias copies needed."""
        vibe_home = tmp_path / 'vibe'
        server_bin = _mkvenv(tmp_path / 'server' / '.venv')
        for name in self._ALIASES + ('browser-use',):
            script = server_bin / name
            script.write_text('#!/usr/bin/env bash\nexit 0\n', encoding='utf-8')
            script.chmod(0o755)
        store_bin = vibe_home / 'bin' / 'mystore'
        store_bin.mkdir(parents=True)
        wrapper = store_bin / 'browser-use'
        wrapper.write_text('#!/usr/bin/env bash\nexit 0\n', encoding='utf-8')
        wrapper.chmod(0o755)

        env = {'PATH': str(server_bin)}
        apply_agent_venv_path(
            env,
            store_slug='mystore',
            vibe_home=vibe_home,
            server_bin=server_bin,
        )
        guard_dir = vibe_home / 'bin' / '_guard'
        for name in self._ALIASES:
            resolved = shutil.which(name, path=env['PATH'])
            assert resolved == str(guard_dir / name), name
        assert shutil.which('browser-use', path=env['PATH']) == str(wrapper)

    def test_preexisting_guard_dir_gains_alias_shims(self, tmp_path):
        """Header-checked idempotence: a guard dir written before the
        alias shims existed (only `browser-use`) must pick them up."""
        vibe_home = tmp_path / 'vibe'
        guard_dir = vibe_home / 'bin' / '_guard'
        guard_dir.mkdir(parents=True)
        old = guard_dir / 'browser-use'
        old.write_text('#!/usr/bin/env bash\nexit 0\n', encoding='utf-8')
        old.chmod(0o755)

        apply_agent_venv_path(
            {'PATH': '/usr/bin'},
            store_slug='ghost',
            vibe_home=vibe_home,
            server_bin=_mkvenv(tmp_path / 'server' / '.venv'),
        )
        for name in self._ALIASES:
            assert (guard_dir / name).is_file(), name
