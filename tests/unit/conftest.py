"""Shared fixtures for the unit tier."""

from __future__ import annotations

import pytest
import pytest_asyncio

from app import bundle, system_proxy
from app.ai import claude_backend_manager as mgr_mod
import app.pip_update as pu
from app.workspace import env_prepare
from tests.unit.engine_disposal import disposing_engines


@pytest.fixture(name='bundle_home')
def _bundle_home(tmp_path, monkeypatch):
    """A Windows-shaped installer bundle: {app} with .venv, python, uv."""
    app = tmp_path / 'app'
    venv = app / '.venv'
    (venv / 'Scripts').mkdir(parents=True)
    (app / 'python').mkdir()
    (app / 'python' / 'python.exe').write_text('', encoding='utf-8')
    # The wheel set the installer laid down: a second LOCAL source both
    # the apply and its rollback may resolve from.
    (app / 'wheels').mkdir()
    (app / 'uv.exe').write_text('', encoding='utf-8')
    (app / 'unins000.exe').write_text('', encoding='utf-8')
    monkeypatch.setattr(pu.sys, 'platform', 'win32')
    monkeypatch.setattr(pu.sys, 'prefix', str(venv))
    monkeypatch.setattr(
        pu.sys, 'executable', str(venv / 'Scripts' / 'python.exe')
    )
    monkeypatch.setattr(
        pu.sys, '_base_executable', str(app / 'python' / 'python.exe')
    )
    monkeypatch.setattr(bundle, 'app_root', lambda: app)
    return app


@pytest_asyncio.fixture(autouse=True)
async def _no_leaked_engines(monkeypatch):
    """See ``engine_disposal``: every test's engines die with its loop."""
    async with disposing_engines(monkeypatch):
        yield


@pytest.fixture(autouse=True)
def _hermetic_proxy(monkeypatch):
    """No ambient proxy, from the env or the OS, reaches a unit test.

    A developer machine with Clash on would otherwise send real probe
    requests from any test that reaches a download, and change what
    that test sees. A test that needs a proxy sets its own.
    """
    for var in system_proxy.PROXY_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(system_proxy.urllib.request, 'getproxies', lambda: {})
    # The OS settings read directly (when a proxy var is exported).
    monkeypatch.setattr(system_proxy, '_platform_proxies', dict)
    system_proxy._reach_cache.clear()


@pytest.fixture(autouse=True)
def _inert_env_prepare(monkeypatch):
    """The env-prepare singleton never does real work in a unit test.

    Product code fires it in the background — the Skill-tool hook
    waits on a skill's readiness and a remote skills sync kicks the
    chain — which means real ``uv venv`` / ``uv pip install`` children
    on the network, and an ``asyncio.Lock`` bound to the firing
    test's event loop. A unit test that reaches those paths
    incidentally must spawn nothing and leak no loop-bound state
    across pytest-asyncio's per-test loops (observed as full-suite
    deadlocks once the Skill hook began awaiting the environment).
    Every test gets a FRESH, inert singleton: nothing is ready to
    install and everything reads as ready. A test that drives the
    real chain builds its own ``EnvPrepare`` (test_env_prepare) or
    swaps its own singleton in — a test-level patch applies after
    this fixture and wins.
    """
    inert = env_prepare.EnvPrepare()

    async def _no_run_once(*_a, **_kw):
        return {'status': 'inert'}

    monkeypatch.setattr(inert, 'run_once', _no_run_once)
    monkeypatch.setattr(inert, 'skill_ready', lambda *_a, **_kw: True)

    async def _ready_now(*_a, **_kw):
        return True

    monkeypatch.setattr(inert, 'ensure_skill_ready', _ready_now)
    monkeypatch.setattr(env_prepare, 'env_prepare', inert)
    return inert


class _NoRowSession:
    """The session the launch guard opens in the launch-machinery
    tests: every get misses, synchronously — a real aiosqlite engine
    would add a worker-thread round-trip to every launch, and those
    tests' settle loops (pure ``sleep(0)``) are calibrated to an
    all-in-loop launch path. The guard's real DB behaviour is pinned
    in the workflow tier (test_wf_stop_queued.py)."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def get(self, _model, _pk):
        return None


@pytest.fixture
def launch_db(monkeypatch):
    """``_launch`` re-reads the task row before spawning (a stop that
    landed while the spawn waited has already written FAILED); the
    launch-machinery tests have no task rows, so the read is answered
    with "no such task"."""
    monkeypatch.setattr(mgr_mod, 'async_session', _NoRowSession)
    return _NoRowSession
