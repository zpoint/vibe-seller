"""EnvPrepare — the ONE owner of venv → bootstrap → skill deps.

Pins:
- the boot-order bug's fix: a fresh install (no venv) no longer
  no-ops the dep installs — the chain builds the venv FIRST, then
  installs (negative control: on origin/main, boot's deferred install
  returned at once because the venv python did not exist yet, and
  nothing retried until a restart);
- lightest-first order (the OCR-heavy skill installs LAST);
- per-skill recording as each install lands;
- the dead-network backoff (5 → 10 → … capped) with a state-change
  Event, and the Skill-hook priority bypass;
- every download child's env comes from the system-proxy decision;
- the no-progress guard: a stalled child is tree-killed (descendants
  included); a progressing child survives.
"""

import asyncio
import contextlib
import hashlib
import itertools
import json
import logging
from pathlib import Path
import time
from unittest.mock import patch

import psutil
import pytest

from app import system_proxy
import app.ai.claude_backend_hooks as hooks_mod
from app.ai.skill_env_wait import await_skill_env
from app.workspace import env_prepare as ep_mod
from app.workspace.env_prepare import HEAVY_SKILLS
import app.workspace.proc_guard as proc_guard
from app.workspace.skills_sync import SkillsSyncManager

pytestmark = pytest.mark.unit


class _FakeProc:
    """Subprocess stand-in; communicate can hang or return."""

    def __init__(self, *, hang=False, returncode=0):
        self._hang = hang
        self.returncode = None
        self._rc = returncode
        self.killed = False
        self.pid = -1

    async def communicate(self):
        if self._hang:
            await asyncio.Event().wait()
        self.returncode = self._rc
        return (b'', b'')

    def kill(self):
        self.killed = True
        self.returncode = -9

    async def wait(self):
        return self.returncode

    def children(self, recursive=False):
        return []


@pytest.fixture
def sync_mgr(tmp_path):
    mgr = SkillsSyncManager()
    mgr._dest_dir = tmp_path / '.claude' / 'skills'
    mgr._dest_dir.mkdir(parents=True)
    return mgr


def _make_skill(mgr, name, req='# requirements\n'):
    skill = mgr._dest_dir / name
    skill.mkdir()
    (skill / 'requirements.txt').write_text(req, encoding='utf-8')
    (skill / 'SKILL.md').write_text(
        f'---\nname: {name}\n---\n', encoding='utf-8'
    )
    return skill / 'requirements.txt'


@pytest.fixture
def env(tmp_path, sync_mgr, monkeypatch):
    """An EnvPrepare wired to a fake workspace + the record manager."""
    mgr = ep_mod.EnvPrepare()
    monkeypatch.setattr(ep_mod, 'skills_sync', sync_mgr, raising=True)
    monkeypatch.setattr(
        ep_mod, 'workspace_manager', _FakeWorkspace(tmp_path), raising=True
    )
    return mgr


class _FakeWorkspace:
    def __init__(self, tmp_path):
        self.venv_dir = tmp_path / '.venv'
        self.venv_tools_ready = True

    async def ensure_shared_venv(self):
        pass


async def test_chain_installs_after_venv_exists(env, sync_mgr, monkeypatch):
    """The boot-order bug: on a fresh install (no venv python) main's
    deferred install no-op'd and nothing retried. The chain builds the
    venv first, then installs — recorded per skill as each lands."""
    _make_skill(sync_mgr, 'light-skill')
    calls = []

    async def _fake_exec(*args, **kw):
        calls.append(args)
        return _FakeProc(returncode=0)

    with patch('asyncio.create_subprocess_exec', side_effect=_fake_exec):
        outcome = await env.run_once()
    assert outcome['status'] == 'ok'
    assert outcome['installed'] == ['light-skill']
    assert sync_mgr.dep_recorded('light-skill')
    assert len(calls) == 1  # venv existed; one install child


async def test_lightest_first_heavy_ocr_last(env, sync_mgr):
    """The ~90 MB OCR skill never queues the ~0.3 MB ads skills behind
    it."""
    for name in ('zz-ads', 'aa-excel', 'amazon-listing', 'mm-other'):
        _make_skill(sync_mgr, name)
    order = []

    async def _fake_exec(*args, **kw):
        req = next(str(a) for a in args if str(a).endswith('.txt'))
        order.append(Path(req).parent.name)
        return _FakeProc(returncode=0)

    with patch('asyncio.create_subprocess_exec', side_effect=_fake_exec):
        await env.run_once()
    assert order[-1] == 'amazon-listing'
    assert set(order[:3]) == {'zz-ads', 'aa-excel', 'mm-other'}
    assert HEAVY_SKILLS == {'amazon-listing'}


async def test_priority_jumps_the_queue(env, sync_mgr):
    _make_skill(sync_mgr, 'a-late')
    _make_skill(sync_mgr, 'z-requested')
    order = []

    async def _fake_exec(*args, **kw):
        req = next(str(a) for a in args if str(a).endswith('.txt'))
        order.append(Path(req).parent.name)
        return _FakeProc(returncode=0)

    env._priority.add('z-requested')
    with patch('asyncio.create_subprocess_exec', side_effect=_fake_exec):
        await env.run_once()
    assert order[0] == 'z-requested'


async def test_backoff_after_failures_logs_state_change_only(
    env, sync_mgr, caplog
):
    """Consecutive failures back off 5 → 10 min; the failure is WARNED
    on the FIRST failure only (state change ok→failing) and recovery
    is logged once (failing→ok) — never per attempt."""
    _make_skill(sync_mgr, 'doomed')

    async def _fail(*args, **kw):
        return _FakeProc(returncode=1)

    async def _ok(*args, **kw):
        return _FakeProc(returncode=0)

    with caplog.at_level(logging.WARNING, logger='app.workspace.env_prepare'):
        with patch('asyncio.create_subprocess_exec', side_effect=_fail):
            first = await env.run_once()
            assert first['status'] == 'partial'
            again = await env.run_once()  # inside the 5-min window
            assert again['status'] == 'backing-off'
            # Simulate the window passing.
            env._last_failure_at -= 301
            third = await env.run_once()
            assert third['status'] == 'partial'
    warns = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert env._consecutive_failures == 2
    assert len(warns) == 1  # ok→failing only, not per attempt
    # Recovery: one info line, state reset.
    with patch('asyncio.create_subprocess_exec', side_effect=_ok):
        recovered = await env.run_once(priority=True)
    assert recovered['status'] == 'ok'
    assert env._consecutive_failures == 0
    assert env._failed_notified is False


async def test_priority_bypasses_backoff(env, sync_mgr):
    _make_skill(sync_mgr, 'requested')
    env._consecutive_failures = 3
    env._last_failure_at = time.monotonic()

    async def _ok(*args, **kw):
        return _FakeProc(returncode=0)

    with patch('asyncio.create_subprocess_exec', side_effect=_ok):
        out = await env.run_once(priority=True)
    assert out['status'] == 'ok'


async def test_every_download_child_uses_checked_proxy_env(
    env, sync_mgr, monkeypatch
):
    """No download child may inherit the server env: its env ALWAYS
    comes from the shared decision — the quickest index and the proxy
    decided for it (``download_sources.pypi_install_env`` →
    ``system_proxy.checked_download_env``), asking about the index and
    file host the install actually uses. Sources off = the official
    index alone, so
    the ranking probes nothing; the proxy probe is pinned below.
    Negative control: on origin/main the uv-venv spawn passed no env
    at all (see test_workspace/test_venv_bootstrap.py)."""
    _make_skill(sync_mgr, 'proxied')
    monkeypatch.setenv('VIBE_SELLER_MIRROR', 'off')
    monkeypatch.setattr(system_proxy.urllib.request, 'getproxies', dict)
    monkeypatch.setattr(system_proxy, '_platform_proxies', dict)
    asked = []

    def reaches(url, proxy):
        asked.append(url)
        return True

    monkeypatch.setattr(system_proxy, 'reaches', reaches)
    monkeypatch.setenv('HTTPS_PROXY', 'http://127.0.0.1:7890')
    seen = {}

    async def _fake_exec(*args, **kw):
        seen['env'] = kw.get('env')
        return _FakeProc(returncode=0)

    with patch('asyncio.create_subprocess_exec', side_effect=_fake_exec):
        await env.run_once()
    # The child got the decided env, not the server's: the exported
    # proxy it carries is the one the decision probed for the index.
    assert seen['env'] is not None
    assert seen['env'].get('HTTPS_PROXY') == 'http://127.0.0.1:7890'
    assert asked == [
        system_proxy.PYPI,
        'https://files.pythonhosted.org/',
    ], asked


# ── the no-progress guard ────────────────────────────────


async def _wait_gone(pids: list[int], timeout_s: float = 5) -> bool:
    deadline = asyncio.get_event_loop().time() + timeout_s
    while asyncio.get_event_loop().time() < deadline:
        if not any(psutil.pid_exists(p) for p in pids):
            return True
        await asyncio.sleep(0.1)
    return not any(psutil.pid_exists(p) for p in pids)


async def _child_pids(pid: int, timeout_s: float = 5) -> list[int]:
    """The process's children, waiting for them to be forked.

    ``create_subprocess_exec`` returns the instant the shell is
    spawned; the background helpers it forks appear a beat later, so
    an immediate ``children()`` races the shell (observed as an empty
    list on a cold macOS box)."""
    deadline = asyncio.get_event_loop().time() + timeout_s
    while asyncio.get_event_loop().time() < deadline:
        kids = psutil.Process(pid).children()
        if kids:
            return [k.pid for k in kids]
        await asyncio.sleep(0.05)
    return [k.pid for k in psutil.Process(pid).children()]


async def test_stalled_child_tree_killed(monkeypatch):
    """A child that makes no progress is killed WITH its descendants
    (a uv that spawned sleeping helpers leaves nothing behind), and
    run_guarded reports the timeout."""
    monkeypatch.setattr(proc_guard, '_SAMPLE_INTERVAL_S', 0.05)
    monkeypatch.setattr(proc_guard, '_NO_PROGRESS_S', 0.2)
    monkeypatch.setattr(proc_guard, '_NO_PROGRESS_FALLBACK_S', 0.2)
    # Force the io-counters signal off; the fallback dirs do not grow.
    monkeypatch.setattr(proc_guard, '_io_progress', lambda pids: None)
    monkeypatch.setattr(
        proc_guard, '_fallback_dirs', lambda: [Path('/nonexistent-dir')]
    )

    proc = await asyncio.create_subprocess_exec(
        'sh', '-c', 'sleep 30 & sleep 30'
    )
    try:
        kid_pids = await _child_pids(proc.pid)
        assert kid_pids, 'expected helper children'
        timed_out, _ = await proc_guard.run_guarded(proc, what='test child')
        assert timed_out is True
        assert await _wait_gone([proc.pid, *kid_pids]), (
            'descendants survived the tree kill'
        )
    finally:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()


async def test_progressing_child_survives(monkeypatch):
    """A slow-but-moving download is never killed: growth resets the
    no-progress clock."""
    monkeypatch.setattr(proc_guard, '_SAMPLE_INTERVAL_S', 0.05)
    monkeypatch.setattr(proc_guard, '_NO_PROGRESS_S', 0.25)
    counter = itertools.count(step=100)

    def _grow(_pids):
        return next(counter)

    monkeypatch.setattr(proc_guard, '_io_progress', _grow)
    proc = await asyncio.create_subprocess_exec('sleep', '3')
    timed_out, _ = await proc_guard.run_guarded(proc, what='moving')
    assert timed_out is False


async def test_macos_fallback_dir_growth_is_progress(monkeypatch, tmp_path):
    """macOS has no io_counters: the guard falls back to the SMALL
    dir trees (venv + managed-python dir). Growth there is progress
    (the unpack phase); a static fallback signal kills at the LONGER
    fallback bound (900 s — the wheels-download phase is invisible to
    the dir signal, so the bound must cover it)."""
    monkeypatch.setattr(proc_guard, '_SAMPLE_INTERVAL_S', 0.05)
    monkeypatch.setattr(proc_guard, '_NO_PROGRESS_FALLBACK_S', 0.25)
    # Simulate macOS: io_counters unavailable (None), dir signal grows.
    monkeypatch.setattr(proc_guard, '_io_progress', lambda pids: None)
    counter = itertools.count(start=1024, step=1024)
    monkeypatch.setattr(
        proc_guard, 'sample_progress', lambda _proc: next(counter)
    )
    proc = await asyncio.create_subprocess_exec('sleep', '1')
    timed_out, _ = await proc_guard.run_guarded(proc, what='macos-moving')
    assert timed_out is False


async def test_macos_fallback_static_signal_kills_at_fallback_bound(
    monkeypatch,
):
    monkeypatch.setattr(proc_guard, '_SAMPLE_INTERVAL_S', 0.05)
    monkeypatch.setattr(proc_guard, '_NO_PROGRESS_FALLBACK_S', 0.25)
    monkeypatch.setattr(proc_guard, '_io_progress', lambda pids: None)
    monkeypatch.setattr(proc_guard, 'sample_progress', lambda _proc: 0)
    proc = await asyncio.create_subprocess_exec('sleep', '30')
    timed_out, _ = await proc_guard.run_guarded(proc, what='macos-stalled')
    assert timed_out is True


async def test_env_partial_notice_posted_at_most_once(monkeypatch):
    """The hook's timeout notice fires once per task, even on a second
    unready Skill load."""

    class _Session(hooks_mod._HookMixin):
        task_id = 't-notice'

        def __init__(self):
            self.posted = []
            self._env_notice_posted = False
            self._env_partial_notice_due = False

        async def _emit_message(self, role, content):
            self.posted.append(json.loads(content)['kind'])

        async def _maybe_bump_updated_at(self):
            pass

    class _NeverReady:
        def skill_ready(self, name):
            return False

        async def ensure_skill_ready(self, name, timeout_s=0):
            return False

    monkeypatch.setattr(ep_mod, 'env_prepare', _NeverReady())
    session = _Session()
    # The hook's wait (extracted to skill_env_wait for the module
    # size gate) takes the session; the notices it posts land on it.
    await await_skill_env(session, 'some-skill')
    await await_skill_env(session, 'some-skill')
    # downloading notice once, partial notice ONCE across both waits.
    assert session.posted == ['env_downloading', 'env_partial']


# ── dep-hash recording semantics (moved from the old installer) ──


async def test_recorded_hash_skips_and_changed_hash_reinstalls(env, sync_mgr):
    """A recorded hash is not re-installed; a CHANGED requirements.txt
    is (the skip/trigger pair the old _install_skill_deps tests
    pinned)."""
    req = _make_skill(sync_mgr, 'changing')

    async def _ok(*args, **kw):
        return _FakeProc(returncode=0)

    with patch('asyncio.create_subprocess_exec', side_effect=_ok):
        first = await env.run_once()
    assert first['installed'] == ['changing']

    # Unchanged hash: nothing to install, no child spawned.
    with patch(
        'asyncio.create_subprocess_exec',
        side_effect=AssertionError('unchanged hash re-installed'),
    ):
        second = await env.run_once()
    assert second['status'] == 'ok'
    assert second['installed'] == []

    # A changed requirements.txt re-triggers the install.
    req.write_text('# different content\n', encoding='utf-8')
    with patch('asyncio.create_subprocess_exec', side_effect=_ok):
        third = await env.run_once()
    assert third['installed'] == ['changing']


async def test_dep_hash_write_never_clobbers_concurrent_meta_writes(
    env, sync_mgr
):
    """The #204 shape, re-pinned against the new recorder: while an
    install child runs, other writers touch .sync_meta.json — when
    the install lands, record_dep_installed MERGES the hash into a
    fresh read, so every concurrent write survives and no tmp strays
    are left."""
    req = _make_skill(sync_mgr, 'test-skill')
    content_hash = hashlib.md5(req.read_bytes()).hexdigest()
    meta_path = sync_mgr._dest_dir / '.sync_meta.json'
    meta_path.write_text(
        json.dumps({'last_sync_at': '2026-11-01T00:00:00+00:00'}),
        encoding='utf-8',
    )
    started, gate = asyncio.Event(), asyncio.Event()

    class _GatedProc:
        returncode = 0

        async def communicate(self):
            await gate.wait()
            return (b'', b'')

    async def _gated_exec(*args, **kw):
        started.set()
        return _GatedProc()

    async def _guard(proc, **kw):
        await gate.wait()
        return False, (b'', b'')

    with (
        patch('asyncio.create_subprocess_exec', _gated_exec),
        patch('app.workspace.proc_guard.run_guarded', _guard),
    ):
        chain = asyncio.create_task(env.run_once())
        await asyncio.wait_for(started.wait(), timeout=5)

        # Concurrent writers, exactly as at boot: a sync records a
        # newly synced skill, and the legacy trim drops the schedule
        # key from the file.
        sync_mgr._update_synced_skills(['concurrent-skill'])
        blob = json.loads(meta_path.read_text(encoding='utf-8'))
        blob.pop('last_sync_at', None)
        meta_path.write_text(json.dumps(blob), encoding='utf-8')

        # A sibling skill's dep hash recorded while ours 'ran'.
        sync_mgr._update_sync_meta(
            lambda m: m.setdefault('installed_deps', {}).__setitem__(
                'skill-b', 'h2'
            )
        )

        gate.set()
        await asyncio.wait_for(chain, timeout=5)

    meta = json.loads(meta_path.read_text(encoding='utf-8'))
    assert 'last_sync_at' not in meta, 'trim was clobbered by the recording'
    assert 'concurrent-skill' in meta['synced_skills'], (
        'concurrent inventory write was clobbered'
    )
    # OUR hash merged into the fresh read — the sibling's survives.
    assert meta['installed_deps']['test-skill'] == content_hash
    assert meta['installed_deps']['skill-b'] == 'h2'
    assert not list(sync_mgr._dest_dir.glob('*.tmp'))
