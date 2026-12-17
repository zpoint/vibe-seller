"""Unit: a retry must not inherit the previous run's stop, and must
not wipe a workspace under a still-dying agent.

Observed on the stop_retry e2e (run 49662451268, attempt 2): a stop
posted while the launch was still spawning marked the task FAILED at
once (the process dies asynchronously) and left a ``_cancelled``
marker behind — the previous launch's post-spawn check had already
passed. The test's immediate retry then (a) rmtree'd the task dir
under the still-booting CLI, which died with ``Settings file not
found``, and (b) had its own launch aborted by the stale marker,
which also rmtree'd the freshly prepared workspace.
"""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app import ads_routing
from app.ai import (
    claude_backend as cb_mod,
    claude_backend_manager as mgr_mod,
    claude_backend_persist as persist_mod,
)
from app.ai.claude_backend_manager import ClaudeCodeBackend
from app.models.base import Base
from app.models.task import Task

pytestmark = [pytest.mark.unit]


class TestStaleStopMarker:
    def test_run_discards_a_marker_older_than_the_launch(self):
        """A stop marker that predates a launch refers to a dead run;
        the new launch must not be aborted by it (the per-task lock
        serialises launches, so the marker cannot be for THIS run)."""
        backend = ClaudeCodeBackend()
        backend._cancelled.add('t1')
        seen = {}

        async def fake_launch(task_id, *args, **kwargs):
            seen['cancelled_at_launch'] = task_id in backend._cancelled
            return True

        backend._launch = fake_launch
        assert asyncio.run(backend.run('t1')) is True
        assert seen['cancelled_at_launch'] is False
        assert 't1' not in backend._cancelled

    def test_a_stop_during_a_launch_still_marks_it(self):
        """The discard is at ENTRY only: a stop that arrives while this
        launch is preparing still aborts it (that marker is ours)."""
        backend = ClaudeCodeBackend()
        seen = {}

        async def fake_launch(task_id, *args, **kwargs):
            # A stop lands mid-launch, the way stop() does for a
            # session that exists but is not running yet.
            backend._cancelled.add(task_id)
            seen['cancelled_at_launch'] = task_id in backend._cancelled
            return True

        backend._launch = fake_launch
        asyncio.run(backend.run('t2'))
        assert seen['cancelled_at_launch'] is True


class TestWaitUntilGone:
    def _backend_with_session(self, running, proc_alive):
        backend = ClaudeCodeBackend()
        backend._sessions['t1'] = SimpleNamespace(
            running=running,
            _proc=(SimpleNamespace(returncode=None) if proc_alive else None),
        )
        return backend

    def test_idle_returns_immediately(self):
        backend = ClaudeCodeBackend()
        assert asyncio.run(backend.wait_until_gone('t-nothing')) is True

    def test_a_live_session_is_waited_out(self):
        """The wait ends only when the dying session's process is gone
        — the precondition for wiping its workspace."""
        backend = self._backend_with_session(running=False, proc_alive=True)
        backend._sessions['t1']._proc.returncode = None

        async def kill_it_soon():
            await asyncio.sleep(0.15)
            backend._sessions['t1']._proc.returncode = 1

        async def scenario():
            done, _pending = await asyncio.gather(
                backend.wait_until_gone('t1', timeout_s=5),
                kill_it_soon(),
            )
            return done

        assert asyncio.run(scenario()) is True

    def test_a_launch_in_progress_is_waited_out(self):
        backend = ClaudeCodeBackend()
        backend._launching.add('t1')

        async def finish_launch_soon():
            await asyncio.sleep(0.15)
            backend._launching.discard('t1')

        async def scenario():
            done, _ = await asyncio.gather(
                backend.wait_until_gone('t1', timeout_s=5),
                finish_launch_soon(),
            )
            return done

        assert asyncio.run(scenario()) is True

    def test_a_wedged_process_times_out_false(self):
        """On timeout the caller proceeds (best-effort), so a wedged
        process cannot make a retry hang forever."""
        backend = self._backend_with_session(running=False, proc_alive=True)
        assert (
            asyncio.run(backend.wait_until_gone('t1', timeout_s=0.2)) is False
        )


class TestWaitIncludesBookkeeping:
    def test_a_straggler_persist_is_waited_out(self):
        """The run's release task (slot release, the final session_id
        persist) must finish too: a persist landing after the retry's
        cleanup re-writes what it cleared (observed locally: a cleared
        session_id reappearing between the retry POST and the test's
        first GET)."""
        backend = ClaudeCodeBackend()

        async def straggler_persist():
            await asyncio.sleep(0.2)

        async def scenario():
            # asyncio.Task must be created inside a running loop.
            backend._settling['t3'] = asyncio.create_task(straggler_persist())
            return await backend.wait_until_gone('t3', timeout_s=5)

        assert asyncio.run(scenario()) is True
        assert 't3' not in backend._settling

    def test_a_finished_settle_is_cleaned_up_without_waiting(self):
        backend = ClaudeCodeBackend()

        async def scenario():
            backend._settling['t4'] = asyncio.create_task(_noop())
            await backend._settling['t4']
            return await backend.wait_until_gone('t4', timeout_s=5)

        assert asyncio.run(scenario()) is True


async def _noop():
    return None


# ── the remaining races: cancelled-during-launch, stale writes ──────
#
# Observed on run 49967064364 (stop_retry e2e): a stop during start()'s
# pre-spawn waits let the launch spawn anyway; then retry's
# wait_until_gone saw nothing live (``_launching`` already discarded,
# ``_settling`` not yet registered) and cleared session_id while the
# cancelled launch was still stopping. Its ``_release_on_done`` /
# early-init persist then wrote the old session_id back over the
# retry's clear, and the retry run resumed the aborted session.


def _light_launch_patches(monkeypatch):
    """Keep ``_launch`` off the real disk / ads routing, as in
    tests/unit/test_launch_abort.py."""

    async def _none(*_a, **_kw):
        return None

    async def _no_exclusions(*_a):
        return set()

    monkeypatch.setattr(ads_routing, 'task_exclusions', _no_exclusions)
    monkeypatch.setattr(
        mgr_mod.workspace_manager, 'prepare_task_workspace', _none
    )
    monkeypatch.setattr(mgr_mod.workspace_manager, 'ensure_init', _none)
    monkeypatch.setattr(mgr_mod, '_post_task_notice', _none)
    return mgr_mod


class TestCancelledLaunch:
    async def test_wait_until_gone_waits_for_a_cancelled_launch_to_stop(
        self, monkeypatch, launch_db
    ):
        """A stop that lands while start() is still running leaves the
        launch owned until stop() AND the settling task are registered:
        a retry's wait_until_gone must not see the task as gone while
        the dying launch's bookkeeping is still in flight."""
        mgr_mod = _light_launch_patches(monkeypatch)
        manager = mgr_mod.ClaudeCodeBackend()

        class _StoppingSession:
            instance = None

            def __init__(self, task_id, *_a, **_kw):
                self.task_id = task_id
                self.running = False
                self.session_id = None
                self.resume_session_id = None
                self._proc = None
                self._task = None
                self._catalog_read = False
                self._loaded_skills: set[str] = set()
                self._allow_stop = asyncio.Event()
                self.stop_entered = asyncio.Event()
                _StoppingSession.instance = self

            async def start(self):
                # The stop lands during start() (after _launch's
                # pre-spawn check, before the spawn would happen).
                assert await manager.stop(self.task_id) is True
                self._task = asyncio.create_task(self._allow_stop.wait())

            async def stop(self):
                self.stop_entered.set()
                await self._allow_stop.wait()

        monkeypatch.setattr(mgr_mod, 'AgentSession', _StoppingSession)
        run = asyncio.create_task(manager.run('t-stopping', 'p', no_store=True))
        for _ in range(200):
            if _StoppingSession.instance is not None:
                break
            await asyncio.sleep(0)
        assert _StoppingSession.instance is not None
        await asyncio.wait_for(
            _StoppingSession.instance.stop_entered.wait(), timeout=2
        )

        # The launch is mid-stop: nothing may report it gone yet.
        gone = await manager.wait_until_gone('t-stopping', timeout_s=0.25)
        assert gone is False, (
            'wait_until_gone returned while the cancelled launch was '
            'still stopping — a retry could clear session_id before '
            'the launch persisted it'
        )

        _StoppingSession.instance._allow_stop.set()
        assert await asyncio.wait_for(run, timeout=2) is True
        for _ in range(100):
            if await manager.wait_until_gone('t-stopping') and (
                manager._slots.in_flight == 0
            ):
                break
            await asyncio.sleep(0.01)
        assert manager._slots.in_flight == 0
        assert 't-stopping' not in manager._launching
        assert 't-stopping' not in manager._settling

    async def test_a_stop_before_the_spawn_aborts_start(
        self, monkeypatch, launch_db
    ):
        """start() checks the launch-cancel signal: a stop that arrived
        before the CLI spawn means no process is ever created."""

        async def _reached(*_a, **_kw):
            raise AssertionError('start() proceeded after a stop')

        monkeypatch.setattr(cb_mod.workspace_manager, 'ensure_init', _reached)
        session = cb_mod.AgentSession(
            task_id='t-pre-spawn', prompt='p', mode='auto'
        )
        cancel = asyncio.Event()
        cancel.set()
        session.launch_cancel = cancel
        cancelled = getattr(cb_mod, 'SessionLaunchCancelled', None)
        with pytest.raises(Exception) as exc:
            await session.start()
        assert cancelled is not None and isinstance(exc.value, cancelled), (
            f'expected SessionLaunchCancelled, got {exc.value!r}'
        )

    async def test_stopped_during_start_unwinds_the_launch(
        self, monkeypatch, launch_db
    ):
        """The manager handles SessionLaunchCancelled as a stopped
        launch: run() returns False, the slot is free, no session or
        launch bookkeeping is left behind."""
        mgr_mod = _light_launch_patches(monkeypatch)

        async def _no_spawn(*_a, **_kw):
            raise AssertionError('spawned an agent after the stop')

        monkeypatch.setattr(cb_mod.asyncio, 'create_subprocess_exec', _no_spawn)
        manager = mgr_mod.ClaudeCodeBackend()

        class _StopsOwnStart(cb_mod.AgentSession):
            async def start(self):
                assert await manager.stop(self.task_id) is True
                await super().start()

        monkeypatch.setattr(mgr_mod, 'AgentSession', _StopsOwnStart)
        ok = await asyncio.wait_for(
            manager.run('t-cancel', 'p', no_store=True), timeout=2
        )
        assert ok is False
        assert manager._slots.in_flight == 0
        assert 't-cancel' not in manager._sessions
        assert 't-cancel' not in manager._launching
        assert 't-cancel' not in manager._cancelled


class TestStalePersistAfterRetry:
    async def test_a_superseded_run_cannot_overwrite_the_retry_clear(
        self, monkeypatch
    ):
        """After retry cleared session_id and bumped retry_count, the
        old session's early persist, result save and final settle
        persist are dropped — they must not write the old id/result
        over the fresh run."""
        engine = create_async_engine(
            'sqlite+aiosqlite://',
            connect_args={'check_same_thread': False},
            poolclass=StaticPool,
        )
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(
            engine, class_=AsyncSession, expire_on_commit=False
        )
        async with maker() as db:
            db.add(
                Task(
                    id='task-stale',
                    title='race',
                    created_by='u',
                    status='running',
                    priority=1,
                    plan_mode=False,
                    retry_count=0,
                    created_at=datetime.now(UTC).isoformat(),
                    updated_at=datetime.now(UTC).isoformat(),
                )
            )
            await db.commit()

        mgr_mod = _light_launch_patches(monkeypatch)
        monkeypatch.setattr(mgr_mod, 'async_session', maker)
        monkeypatch.setattr(persist_mod, 'async_session', maker)
        manager = mgr_mod.ClaudeCodeBackend()

        class _LatePersistSession(cb_mod.AgentSession):
            instance = None

            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.go = asyncio.Event()
                _LatePersistSession.instance = self

            async def start(self):
                self._task = asyncio.create_task(self._body())

            async def _body(self):
                await self.go.wait()
                # The user retried: DB cleared and retry_count bumped.
                async with maker() as db:
                    t = await db.get(Task, 'task-stale')
                    t.session_id = None
                    t.retry_count = 1
                    t.status = 'queued'
                    await db.commit()
                self.session_id = 'old-sid'
                await self._persist_session_id('old-sid')
                await self._save_result('stale prose')

        monkeypatch.setattr(mgr_mod, 'AgentSession', _LatePersistSession)
        assert await manager.run('task-stale', 'p', no_store=True) is True
        session = _LatePersistSession.instance
        assert session is not None
        session.go.set()
        for _ in range(200):
            if manager._slots.in_flight == 0:
                break
            await asyncio.sleep(0.01)
        assert manager._slots.in_flight == 0

        async with maker() as db:
            t = await db.get(Task, 'task-stale')
            assert t.session_id is None, (
                'a superseded run wrote its session_id back over the '
                f'retry clear ({t.session_id!r})'
            )
            assert t.transcript_tail in (None, '')
        await engine.dispose()
