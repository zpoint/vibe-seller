"""Stop must abort a launch parked in a pre-spawn wait.

The parked-launch slot leak: ``run()`` flips the task RUNNING at
``on_start``, then can wait (the venv-directory build on a cold
install) before any CLI process exists. A stop during that window
only added the task to ``_cancelled`` — which the parked coroutine
checks AFTER the wait returns (observed: never, on a machine whose
network hangs) — so every stopped attempt leaked one of the two
default agent slots until a server restart, and a follow-up
("继续" / Retry) then took the remaining slot and parked the same way.

Contract pinned here:
- a stop during a parked pre-spawn wait unwinds ``run()`` NOW: it
  returns False, releases its slot, and leaves no launch bookkeeping;
- a second run after the abort acquires a slot and proceeds normally;
- the abort boundary ends before the subprocess spawn — the spawn
  itself is never cancelled (see ``_await_abortable``'s docstring for
  the CREATE_SUSPENDED reason).
"""

import asyncio
import json

import pytest

from app import ads_routing
from app.ai import claude_backend_manager as mgr_mod

pytestmark = pytest.mark.unit


class _HeldSession:
    """An agent session that runs until the test lets it finish."""

    by_task: dict[str, '_HeldSession'] = {}

    def __init__(self, task_id, *_a, **_kw):
        self.task_id = task_id
        self.running = False
        self.session_id = None
        self.resume_session_id = None
        self._proc = None
        self._task = None
        self._catalog_read = False
        self._loaded_skills: set[str] = set()
        self._finish = asyncio.Event()
        _HeldSession.by_task[task_id] = self

    async def start(self):
        self.running = True
        self._task = asyncio.create_task(self._body())

    async def _body(self):
        await self._finish.wait()
        self.running = False

    async def stop(self):
        self._finish.set()


async def _none(*_a, **_kw):
    return None


async def _no_exclusions(*_a):
    return set()


async def _hang():
    await asyncio.Event().wait()


class _MissingPath:
    """A Path stand-in whose exists() is always False (cold install)."""

    def exists(self):
        return False


@pytest.fixture
def manager(monkeypatch, launch_db):
    _HeldSession.by_task = {}
    monkeypatch.setattr(mgr_mod, 'AgentSession', _HeldSession)
    monkeypatch.setattr(ads_routing, 'task_exclusions', _no_exclusions)
    monkeypatch.setattr(
        mgr_mod.workspace_manager, 'prepare_task_workspace', _none
    )
    monkeypatch.setattr(mgr_mod.workspace_manager, 'ensure_init', _none)
    # Pin the COLD-venv condition: run() parks in the (patched)
    # ensure_init only when the venv dir does not exist, and whether
    # the developer's real ~/.vibe-seller/.venv exists must never
    # decide that (observed: on a machine with a real install the
    # park point never armed and the abort assertions raced).
    monkeypatch.setattr(
        type(mgr_mod.workspace_manager),
        'venv_dir',
        property(lambda self: _MissingPath()),
    )
    # The launch's env-prep notice posts a real TaskMessage; this file
    # has its own notice test with a patched DB, the rest pins the
    # abort semantics only.
    monkeypatch.setattr(mgr_mod, '_post_task_notice', _none)
    return mgr_mod.ClaudeCodeBackend()


async def _parked(manager, task_id):
    """Start run() and wait until its abortable wait is armed.

    ``_launch_aborts`` is read via getattr so this also works as the
    negative control on pre-fix code (no abort registry there): the
    loop simply exhausts and the stop below fails to unwind run(),
    which is exactly the bug being pinned."""
    run = asyncio.create_task(manager.run(task_id, 'p', no_store=True))
    aborts = getattr(manager, '_launch_aborts', None)
    for _ in range(200):
        if aborts is not None and task_id in aborts:
            break
        await asyncio.sleep(0)
    # Let the parked coroutine actually reach its wait.
    for _ in range(10):
        await asyncio.sleep(0)
    return run


async def test_stop_releases_a_launch_parked_on_venv(manager, monkeypatch):
    """Stop during the venv wait (the cold-install door): run()
    returns False and the slot is free."""
    monkeypatch.setattr(mgr_mod.workspace_manager, 'ensure_init', _hang)
    run = await _parked(manager, 't2')

    assert await manager.stop('t2') is True
    assert await asyncio.wait_for(run, timeout=5) is False
    assert manager._slots.in_flight == 0
    assert 't2' not in manager._launching


async def test_second_run_after_abort_takes_its_slot_cleanly(manager):
    """The follow-up after a stopped parked launch must find a free
    slot and spawn — not queue behind a leaked one."""
    hung = asyncio.Event()

    async def _parked_venv():
        await asyncio.shield(hung.wait())

    original = mgr_mod.workspace_manager.ensure_init
    mgr_mod.workspace_manager.ensure_init = _parked_venv
    try:
        run = await _parked(manager, 't3')
        await manager.stop('t3')
        assert await asyncio.wait_for(run, timeout=5) is False
    finally:
        mgr_mod.workspace_manager.ensure_init = original
        hung.set()

    ok = await manager.run('t3', 'p', no_store=True)
    assert ok is True
    assert manager._slots.in_flight == 1
    assert _HeldSession.by_task['t3'].running is True

    await _HeldSession.by_task['t3'].stop()
    for _ in range(50):
        if manager._slots.in_flight == 0:
            break
        await asyncio.sleep(0)
    assert manager._slots.in_flight == 0


# ── launch notice (role `notice`, localized by the frontend) ──


class _NoticeDB:
    """In-memory stand-in for the manager's notice persistence."""

    def __init__(self, monkeypatch):
        self.rows: list = []
        self.events: list[dict] = []
        rows, events = self.rows, self.events

        class _Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def execute(self, _q):
                class _R:
                    def scalar(_s):
                        return None

                    def scalar_one_or_none(_s):
                        return None

                return _R()

            async def get(self, *_a):
                return None

            def add(self, row):
                rows.append(row)

            async def commit(self):
                pass

        class _Maker:
            def __call__(self):
                return _Session()

        monkeypatch.setattr(mgr_mod, 'async_session', _Maker())

        async def _emit(kind, payload):
            if kind == 'task_message':
                events.append(payload)

        monkeypatch.setattr(mgr_mod.event_bus, 'emit', _emit)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cold_venv_posts_downloading_notice(monkeypatch):
    """A cold install (venv dir missing) tells the user why nothing
    seems to happen — a 'running' task with zero output is what made
    users press Stop on healthy installs."""
    manager = mgr_mod.ClaudeCodeBackend()
    monkeypatch.setattr(mgr_mod, 'AgentSession', _HeldSession)
    monkeypatch.setattr(ads_routing, 'task_exclusions', _no_exclusions)
    monkeypatch.setattr(
        mgr_mod.workspace_manager, 'prepare_task_workspace', _none
    )
    monkeypatch.setattr(mgr_mod.workspace_manager, 'ensure_init', _none)
    # The venv dir "does not exist" for the launch's env_wait check.
    monkeypatch.setattr(
        type(mgr_mod.workspace_manager),
        'venv_dir',
        property(lambda self: _MissingPath()),
    )
    notices = _NoticeDB(monkeypatch)

    ok = await manager.run('notice-1', 'p', no_store=True)
    assert ok is True
    kinds = [
        json.loads(row.content)['kind']
        for row in notices.rows
        if row.role == 'notice'
    ]
    assert kinds == ['env_downloading']
    assert any(
        e.get('role') == 'notice'
        and json.loads(e['content'])['kind'] == 'env_downloading'
        for e in notices.events
    )
    await _HeldSession.by_task['notice-1'].stop()


async def test_stop_while_waiting_for_a_slot_unwinds_the_launch(manager):
    """A stop during the SLOT WAIT (before _launching on main) must
    unwind the queued launch — observed live: stopped slot-waiting
    tasks stayed PENDING and sprang to life when a slot freed."""
    manager.set_max_concurrent(1)
    # Occupy the one slot with a parked launch.
    hung = asyncio.Event()

    async def _parked_venv():
        await asyncio.shield(hung.wait())

    original = mgr_mod.workspace_manager.ensure_init
    mgr_mod.workspace_manager.ensure_init = _parked_venv
    try:
        first = await _parked(manager, 'slot-a')
        # Second launch queues for the slot.
        second = asyncio.create_task(manager.run('slot-b', 'p', no_store=True))
        for _ in range(100):
            if 'slot-b' in manager._launch_aborts:
                break
            await asyncio.sleep(0)
        assert manager._slots.in_flight == 1

        assert await manager.stop('slot-b') is True
        assert await asyncio.wait_for(second, timeout=5) is False
        assert manager._slots.in_flight == 1  # the parked one only
        assert 'slot-b' not in manager._launching
    finally:
        mgr_mod.workspace_manager.ensure_init = original
        hung.set()
        await manager.stop('slot-a')
        await asyncio.wait_for(first, timeout=5)
