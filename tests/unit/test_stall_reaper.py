"""Unit tests for the stalled-RUNNING-task reaper.

Covers:
  - Core reaper logic (status transitions, skip rules)
  - The authority split: an alive, input-capable agent is only
    reapable past its stream-silence bound; a dead (or
    terminator-passed) process is reaped on the flat 3-min rule
  - Partial result preservation (saves last assistant message)
  - _maybe_bump_updated_at throttle (delta streaming heartbeat)
  - effective_api_timeout_ms / ensure_bounded_api_timeout (the
    env guarantee that every CLI gets a bounded request
    timeout — the number the reaper's alive-branch defers to)
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
import uuid

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

import app.ai.claude_backend_manager as _cb
import app.ai.claude_backend_stream as _stream_mod
from app.ai.profiles import (
    DEFAULT_API_TIMEOUT_MS,
    DEFAULT_STREAM_IDLE_TIMEOUT_MS,
    effective_api_timeout_ms,
    effective_stream_idle_timeout_ms,
    ensure_bounded_api_timeout,
    ensure_stream_liveness_env,
    stream_watchdog_enabled,
)
import app.database as _db
from app.models.base import Base
from app.models.task import Task
from app.models.task_message import TaskMessage
import app.scheduler.stall_reaper as _reaper
from app.task_owners import holding
from app.task_states import TaskStatus

pytestmark = pytest.mark.unit


def _spawn_env(**overrides) -> dict:
    """A realistic spawn env: what ``get_env_for_profile`` produces
    for a profile that sets nothing — the stream guards injected."""
    env = ensure_stream_liveness_env(ensure_bounded_api_timeout({}))
    env.update(overrides)
    return env


class _FakeAgentSession:
    """Stand-in for AgentSession with just the liveness surface the
    reaper reads: ``running`` (input-capable) and ``_proc.returncode``."""

    def __init__(self, *, running: bool, returncode: int | None):
        self.running = running
        self._proc = SimpleNamespace(returncode=returncode)


class _FakeManager:
    """Substitute for agent_manager — records stop() calls."""

    def __init__(self):
        self.stopped: list[str] = []
        self.pending: dict[str, dict] = {}
        self.sessions: dict[str, _FakeAgentSession] = {}
        self.launching: set[str] = set()

    async def stop(self, task_id: str) -> bool:
        self.stopped.append(task_id)
        return True

    def get_pending_questions(self, task_id: str) -> dict | None:
        return self.pending.get(task_id)

    def get_session(self, task_id: str):
        return self.sessions.get(task_id)

    def is_process_alive(self, task_id: str) -> bool:
        session = self.sessions.get(task_id)
        proc = getattr(session, '_proc', None) if session else None
        return proc is not None and proc.returncode is None

    def is_launching(self, task_id: str) -> bool:
        return task_id in self.launching


@pytest_asyncio.fixture
async def reaper_env(monkeypatch):
    """In-memory DB + fake agent_manager for reaper tests."""
    engine = create_async_engine(
        'sqlite+aiosqlite://',
        connect_args={'check_same_thread': False},
        poolclass=StaticPool,
        # AUTOCOMMIT avoids stale-read races across sessions
        # (seed in S1/S2 → reaper reads in S3 must see committed
        # rows including TaskMessage inserted by _add_msg).
        isolation_level='AUTOCOMMIT',
        echo=False,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    monkeypatch.setattr(_db, 'async_session', maker)
    monkeypatch.setattr(_reaper, 'async_session', maker)
    monkeypatch.setattr(_stream_mod, 'async_session', maker)
    fake = _FakeManager()
    monkeypatch.setattr(_reaper, 'agent_manager', fake)
    monkeypatch.setattr(_cb, 'agent_manager', fake)
    yield maker, fake


async def _seed(
    maker,
    *,
    status: str,
    minutes_since_update: float,
) -> str:
    """Seed one Task and return its id."""
    task_id = str(uuid.uuid4())
    stale_at = (
        datetime.now(UTC) - timedelta(minutes=minutes_since_update)
    ).isoformat()
    async with maker() as db:
        db.add(
            Task(
                id=task_id,
                created_by='u',
                title='t',
                status=status,
                updated_at=stale_at,
                created_at=stale_at,
            )
        )
        await db.commit()
    return task_id


async def _get(maker, task_id: str) -> Task:
    async with maker() as db:
        return await db.get(Task, task_id)


class TestStallReaper:
    """The reaper flips only RUNNING tasks past the 3-minute cutoff."""

    async def test_stalled_running_task_is_failed(self, reaper_env):
        """RUNNING + stale `updated_at` → status flipped to FAILED."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        await _reaper.reap_stalled_running_tasks()
        t = await _get(maker, task_id)
        assert t.status == TaskStatus.FAILED
        assert t.error_category == 'agent_stream_stalled'
        assert t.completed_at is not None
        assert fake.stopped == [task_id]

    async def test_recently_updated_running_task_is_left_alone(
        self, reaper_env
    ):
        """RUNNING but fresh → reaper does nothing (still ticking)."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=1
        )
        await _reaper.reap_stalled_running_tasks()
        t = await _get(maker, task_id)
        assert t.status == TaskStatus.RUNNING
        assert t.error is None
        assert fake.stopped == []

    async def test_non_running_statuses_are_skipped(self, reaper_env):
        """COMPLETED / FAILED / WAITING / DESIGNING are out of scope.

        DESIGNING has its own plan_reaper. WAITING has its own
        check_waiting_tasks. Terminal statuses are already terminal.
        """
        maker, fake = reaper_env
        ids = {}
        for status in (
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.WAITING,
            TaskStatus.DESIGNING,
            TaskStatus.PENDING,
        ):
            ids[status] = await _seed(
                maker, status=status, minutes_since_update=30
            )
        await _reaper.reap_stalled_running_tasks()
        for status, tid in ids.items():
            t = await _get(maker, tid)
            assert t.status == status, f'{status} was mutated'
        assert fake.stopped == []

    async def test_multiple_stalled_tasks_in_single_pass(self, reaper_env):
        """Reaper processes all stalled tasks in one invocation."""
        maker, fake = reaper_env
        ids = [
            await _seed(
                maker,
                status=TaskStatus.RUNNING,
                minutes_since_update=20,
            )
            for _ in range(3)
        ]
        await _reaper.reap_stalled_running_tasks()
        for tid in ids:
            t = await _get(maker, tid)
            assert t.status == TaskStatus.FAILED
        assert sorted(fake.stopped) == sorted(ids)

    async def test_running_task_with_pending_question_is_skipped(
        self, reaper_env
    ):
        """RUNNING + stale `updated_at` BUT with an outstanding
        AskUserQuestion is left alone — the agent is legitimately
        blocked on operator input, not stalled upstream.
        """
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        fake.pending[task_id] = {
            'request_id': 'req-1',
            'questions': [{'question': 'country?'}],
        }
        await _reaper.reap_stalled_running_tasks()
        t = await _get(maker, task_id)
        assert t.status == TaskStatus.RUNNING
        assert t.error is None
        assert fake.stopped == []

    async def test_idempotent_on_repeated_runs(self, reaper_env):
        """Re-running the reaper doesn't re-fail already-FAILED tasks."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        await _reaper.reap_stalled_running_tasks()
        first_completed_at = (await _get(maker, task_id)).completed_at
        await _reaper.reap_stalled_running_tasks()
        t = await _get(maker, task_id)
        # Status should still be FAILED and the timestamp shouldn't
        # have been overwritten on the second pass.
        assert t.status == TaskStatus.FAILED
        assert t.completed_at == first_completed_at
        # agent_manager.stop() should have been called exactly once —
        # the second pass saw no RUNNING task and did nothing.
        assert fake.stopped == [task_id]


class TestAliveAgentDefersToStreamIdleBound:
    """The authority split: ``updated_at`` staleness alone must not
    kill an agent whose process is alive and input-capable.

    Pins the observed live bug (MiniMax-M3, 3× in one day): a
    healthy agent sat silent for 3–4 min after a large tool_result
    while the model composed a report; the flat 3-min rule
    force-failed it with rc=0 and no result. While the process is
    alive, the CLI's own stream-idle watchdog (armed in every spawn
    env) is the authority for "the stream is dead" — the reaper
    defers until true stdout silence outlasts that watchdog bound
    plus recovery headroom.
    """

    async def test_alive_composing_agent_not_reaped(
        self, reaper_env, monkeypatch
    ):
        """10 min stale + alive input-capable agent + default 13-min
        silence bound → left alone (the slow-model case)."""
        maker, fake = reaper_env
        monkeypatch.setattr(
            _reaper.ProfileManager,
            'get_env_for_profile',
            staticmethod(lambda pid: _spawn_env()),
        )
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        fake.sessions[task_id] = _FakeAgentSession(
            running=True, returncode=None
        )
        await _reaper.reap_stalled_running_tasks()
        t = await _get(maker, task_id)
        assert t.status == TaskStatus.RUNNING
        assert t.error is None
        assert fake.stopped == []

    async def test_alive_agent_past_silence_bound_is_reaped(
        self, reaper_env, monkeypatch
    ):
        """Silence beyond the stream-idle bound with the process
        still alive → the CLI's own watchdog machinery failed to
        make the stream loud; the reaper is the backstop and fires."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=30
        )
        fake.sessions[task_id] = _FakeAgentSession(
            running=True, returncode=None
        )
        monkeypatch.setattr(
            _reaper, '_stream_silence_bound', lambda task: timedelta(minutes=5)
        )
        await _reaper.reap_stalled_running_tasks()
        t = await _get(maker, task_id)
        assert t.status == TaskStatus.FAILED
        assert t.error_category == 'agent_stream_stalled'
        assert fake.stopped == [task_id]

    async def test_default_bound_pinned_between_12_and_14_min(
        self, reaper_env, monkeypatch
    ):
        """The actual default bound, both directions, no patching of
        the bound itself: 420 000 ms watchdog + 360 s headroom =
        780 s. A 12-min-silent live agent survives; a 14-min-silent
        one is reaped. (With the presets' previous API_TIMEOUT_MS
        bound this window was ~52 min — the #141 detection
        regression this pins away.)"""
        maker, fake = reaper_env
        monkeypatch.setattr(
            _reaper.ProfileManager,
            'get_env_for_profile',
            staticmethod(lambda pid: _spawn_env()),
        )
        survivor = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=12
        )
        victim = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=14
        )
        for tid in (survivor, victim):
            fake.sessions[tid] = _FakeAgentSession(
                running=True, returncode=None
            )
        await _reaper.reap_stalled_running_tasks()
        assert (await _get(maker, survivor)).status == TaskStatus.RUNNING
        assert (await _get(maker, victim)).status == TaskStatus.FAILED

    async def test_alive_past_terminator_reaped_on_flat_rule(self, reaper_env):
        """Process alive but NOT input-capable (stdin closed by the
        turn terminator, stop() in progress): the post-close kill
        escalation owns it with a 120 s grace, so the reaper keeps
        the fast 3-min rule instead of the silence bound."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        fake.sessions[task_id] = _FakeAgentSession(
            running=False, returncode=None
        )
        await _reaper.reap_stalled_running_tasks()
        t = await _get(maker, task_id)
        assert t.status == TaskStatus.FAILED
        assert fake.stopped == [task_id]

    async def test_dead_process_reaped_on_flat_rule(self, reaper_env):
        """Session exists but the process exited — nothing can bump
        ``updated_at``; staleness is authoritative again."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        fake.sessions[task_id] = _FakeAgentSession(running=False, returncode=0)
        await _reaper.reap_stalled_running_tasks()
        t = await _get(maker, task_id)
        assert t.status == TaskStatus.FAILED
        assert fake.stopped == [task_id]

    async def test_bound_is_watchdog_plus_headroom(
        self, reaper_env, monkeypatch
    ):
        """``_stream_silence_bound`` = the spawn env's
        CLAUDE_STREAM_IDLE_TIMEOUT_MS + _RECOVERY_HEADROOM — the
        same env the CLI was actually spawned with
        (get_env_for_profile injects the key when missing), so
        reaper and CLI can never disagree."""
        maker, _ = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=1
        )
        async with maker() as db:
            t = await db.get(Task, task_id)
            t.ai_profile_id = 'slowprov'
            await db.commit()
        monkeypatch.setattr(
            _reaper.ProfileManager,
            'get_env_for_profile',
            staticmethod(
                lambda pid: _spawn_env(CLAUDE_STREAM_IDLE_TIMEOUT_MS='45000')
            ),
        )
        bound = _reaper._stream_silence_bound(t)
        assert (
            bound == timedelta(milliseconds=45000) + _reaper._RECOVERY_HEADROOM
        )

    async def test_bound_degrades_to_request_timeout_without_watchdog(
        self, reaper_env, monkeypatch
    ):
        """A profile that explicitly disarms the watchdog removes the
        only body-silence bound the CLI has, so the reaper falls
        back to the request-timeout form (API_TIMEOUT_MS + margin) —
        matching the machinery that env actually runs."""
        maker, _ = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=1
        )
        async with maker() as db:
            t = await db.get(Task, task_id)
            await db.commit()
        monkeypatch.setattr(
            _reaper.ProfileManager,
            'get_env_for_profile',
            staticmethod(
                lambda pid: _spawn_env(
                    CLAUDE_ENABLE_STREAM_WATCHDOG='0',
                    API_TIMEOUT_MS='45000',
                )
            ),
        )
        bound = _reaper._stream_silence_bound(t)
        assert bound == timedelta(milliseconds=45000) + _reaper._ALIVE_MARGIN

    async def test_stale_alive_task_deferred_then_reaped_after_bound(
        self, reaper_env, monkeypatch
    ):
        """Both directions in sequence: the same alive+stale task is
        skipped while inside the bound, then reaped once the bound
        drops below its staleness (a pass simulating the CLI's
        watchdog window having elapsed)."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        fake.sessions[task_id] = _FakeAgentSession(
            running=True, returncode=None
        )
        monkeypatch.setattr(
            _reaper, '_stream_silence_bound', lambda task: timedelta.max
        )
        await _reaper.reap_stalled_running_tasks()
        assert (await _get(maker, task_id)).status == TaskStatus.RUNNING
        monkeypatch.setattr(
            _reaper,
            '_stream_silence_bound',
            lambda task: timedelta(minutes=1),
        )
        await _reaper.reap_stalled_running_tasks()
        assert (await _get(maker, task_id)).status == TaskStatus.FAILED


class TestLaunchOwnerIsAlive:
    """A launch/pipeline owner still working toward the spawn is alive.

    The parked-launch bug: run() flips the task RUNNING at on_start,
    then can wait minutes (skill-dep install join, shared-venv build)
    before any CLI process exists. Reaped as agent_stream_stalled, that
    produced a wrong "provider dropped the SSE stream" failure for a
    task whose model was never contacted. The reaper must leave such
    tasks to their owner — the same rule plan_reaper applies
    (pipeline_owns_outcome)."""

    async def test_launching_task_not_reaped(self, reaper_env):
        """Between run() accepting the task and the subprocess existing
        — no session, no process — the launch owns the outcome."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        fake.launching.add(task_id)
        await _reaper.reap_stalled_running_tasks()
        assert (await _get(maker, task_id)).status == TaskStatus.RUNNING
        assert fake.stopped == []

    async def test_held_task_with_no_process_not_reaped(self, reaper_env):
        """The orchestrator (@holds_task) is preparing the run or
        unwinding a finished one with no agent process — it writes the
        terminal status, not the reaper."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        with holding(task_id):
            await _reaper.reap_stalled_running_tasks()
        assert (await _get(maker, task_id)).status == TaskStatus.RUNNING
        assert fake.stopped == []

    async def test_held_task_with_live_process_keeps_silence_bound(
        self, reaper_env
    ):
        """Held WITH a live process: the hold adds nothing — the
        stream-silence bound still governs (an unheld task in the same
        shape is reaped past it, see TestAliveAgentDefersToStreamIdle
        Bound)."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        fake.sessions[task_id] = _FakeAgentSession(
            running=True, returncode=None
        )
        with holding(task_id):
            await _reaper.reap_stalled_running_tasks()
        assert (await _get(maker, task_id)).status == TaskStatus.RUNNING
        assert fake.stopped == []

    async def test_agent_cannot_progress_false_while_launching(
        self, reaper_env
    ):
        """The exported verdict agrees with the scan (plan_reaper
        consumes it through _planner_live)."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        fake.launching.add(task_id)
        task = await _get(maker, task_id)
        assert _reaper.agent_cannot_progress(task, datetime.now(UTC)) is False

    async def test_unowned_stale_task_still_reaped(self, reaper_env):
        """No owner, no process, no session — the fast rule keeps its
        backstop role (a task nothing can advance still ends)."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        await _reaper.reap_stalled_running_tasks()
        t = await _get(maker, task_id)
        assert t.status == TaskStatus.FAILED
        assert t.error_category == 'agent_stream_stalled'

    async def test_launch_parked_past_launch_bound_reaped_honestly(
        self, reaper_env
    ):
        """A launch parked pre-spawn past ``_LAUNCH_BOUND`` (every
        launch-phase wait expired) is wedged, not waiting: it fails
        with ``agent_launch_stalled`` — never the SSE-stream text."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=30
        )
        fake.launching.add(task_id)
        await _reaper.reap_stalled_running_tasks()
        t = await _get(maker, task_id)
        assert t.status == TaskStatus.FAILED
        assert t.error_category == 'agent_launch_stalled'
        assert 'get started' in t.error
        assert fake.stopped == [task_id]

    async def test_launch_parked_below_launch_bound_not_reaped(
        self, reaper_env
    ):
        """Inside the launch bound (deps/venv waits still legitimately
        running) the launch owns the outcome."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=5
        )
        fake.launching.add(task_id)
        await _reaper.reap_stalled_running_tasks()
        assert (await _get(maker, task_id)).status == TaskStatus.RUNNING
        assert fake.stopped == []

    async def test_unwinding_pipeline_protected_then_reaped_past_grace(
        self, reaper_env
    ):
        """Held with a session whose process exited: the pipeline is
        unwinding a finished run and writes the outcome itself — so it
        is protected for a short grace past the staleness threshold
        (the finalizer commits within seconds), and reaped past it: a
        HUNG unwinding pipeline must not be immortal (a crashed one
        releases its hold; see test_unowned_stale_task_still_reaped).
        """
        maker, fake = reaper_env
        # Inside the grace (3.2 min stale < threshold + 30 s).
        fresh_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=3.2
        )
        fake.sessions[fresh_id] = _FakeAgentSession(running=False, returncode=0)
        with holding(fresh_id):
            await _reaper.reap_stalled_running_tasks()
        assert (await _get(maker, fresh_id)).status == TaskStatus.RUNNING
        assert fake.stopped == []
        # Past the grace (10 min stale): the fast rule resumes.
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        fake.sessions[task_id] = _FakeAgentSession(running=False, returncode=0)
        with holding(task_id):
            await _reaper.reap_stalled_running_tasks()
        t = await _get(maker, task_id)
        assert t.status == TaskStatus.FAILED
        assert t.error_category == 'agent_stream_stalled'


class TestEffectiveApiTimeout:
    """Parsing + injection of the bounded per-request timeout."""

    def test_missing_falls_back_to_default(self):
        assert effective_api_timeout_ms({}) == DEFAULT_API_TIMEOUT_MS
        assert effective_api_timeout_ms(None) == DEFAULT_API_TIMEOUT_MS

    def test_garbage_falls_back_to_default(self):
        assert (
            effective_api_timeout_ms({'API_TIMEOUT_MS': 'soon'})
            == DEFAULT_API_TIMEOUT_MS
        )

    def test_non_positive_falls_back_to_default(self):
        assert (
            effective_api_timeout_ms({'API_TIMEOUT_MS': '0'})
            == DEFAULT_API_TIMEOUT_MS
        )
        assert (
            effective_api_timeout_ms({'API_TIMEOUT_MS': '-5'})
            == DEFAULT_API_TIMEOUT_MS
        )

    def test_valid_value_honoured(self):
        assert effective_api_timeout_ms({'API_TIMEOUT_MS': '45000'}) == 45000

    def test_ensure_injects_when_missing(self):
        env = {'ANTHROPIC_MODEL': 'x'}
        ensure_bounded_api_timeout(env)
        assert env['API_TIMEOUT_MS'] == str(DEFAULT_API_TIMEOUT_MS)

    def test_ensure_preserves_explicit_value(self):
        env = {'API_TIMEOUT_MS': '90000'}
        ensure_bounded_api_timeout(env)
        assert env['API_TIMEOUT_MS'] == '90000'


class TestStreamLivenessEnv:
    """The spawn-env contract that makes dead streams loud in the
    CLI: watchdog armed above the worst observed silent compose,
    and partial messages on so a healthy compose is stdout noise,
    not silence."""

    def test_idle_timeout_missing_falls_back_to_default(self):
        assert (
            effective_stream_idle_timeout_ms({})
            == DEFAULT_STREAM_IDLE_TIMEOUT_MS
        )
        assert (
            effective_stream_idle_timeout_ms(None)
            == DEFAULT_STREAM_IDLE_TIMEOUT_MS
        )

    def test_idle_timeout_garbage_falls_back_to_default(self):
        assert (
            effective_stream_idle_timeout_ms({
                'CLAUDE_STREAM_IDLE_TIMEOUT_MS': 'soon'
            })
            == DEFAULT_STREAM_IDLE_TIMEOUT_MS
        )

    def test_idle_timeout_non_positive_falls_back_to_default(self):
        assert (
            effective_stream_idle_timeout_ms({
                'CLAUDE_STREAM_IDLE_TIMEOUT_MS': '0'
            })
            == DEFAULT_STREAM_IDLE_TIMEOUT_MS
        )

    def test_idle_timeout_valid_value_honoured(self):
        assert (
            effective_stream_idle_timeout_ms({
                'CLAUDE_STREAM_IDLE_TIMEOUT_MS': '90000'
            })
            == 90000
        )

    def test_watchdog_truthiness_mirrors_cli(self):
        """'1'/'true'/'yes'/'on' arm it (case-insensitive, the CLI's
        isEnvTruthy); everything else — including '0'/'false'/'off'/
        empty/missing — disarms. A profile that sets 'off' must get
        the degraded reaper bound, not the watchdog one."""
        for raw in ('1', 'true', 'YES', 'On'):
            assert stream_watchdog_enabled({
                'CLAUDE_ENABLE_STREAM_WATCHDOG': raw
            })
        for raw in ('0', 'false', 'off', '', 'no'):
            assert not stream_watchdog_enabled({
                'CLAUDE_ENABLE_STREAM_WATCHDOG': raw
            })
        assert not stream_watchdog_enabled({})

    def test_ensure_injects_all_three_when_missing(self):
        env = {'ANTHROPIC_MODEL': 'x'}
        ensure_stream_liveness_env(env)
        assert env['CLAUDE_ENABLE_STREAM_WATCHDOG'] == '1'
        assert env['CLAUDE_STREAM_IDLE_TIMEOUT_MS'] == str(
            DEFAULT_STREAM_IDLE_TIMEOUT_MS
        )
        assert env['CLAUDE_CODE_INCLUDE_PARTIAL_MESSAGES'] == '1'

    def test_ensure_preserves_explicit_overrides(self):
        """An operator-tuned profile wins on every key — e.g. the
        CLI's own 90 s watchdog default, or partial messages off."""
        env = {
            'CLAUDE_ENABLE_STREAM_WATCHDOG': '0',
            'CLAUDE_STREAM_IDLE_TIMEOUT_MS': '90000',
            'CLAUDE_CODE_INCLUDE_PARTIAL_MESSAGES': '0',
        }
        ensure_stream_liveness_env(env)
        assert env['CLAUDE_ENABLE_STREAM_WATCHDOG'] == '0'
        assert env['CLAUDE_STREAM_IDLE_TIMEOUT_MS'] == '90000'
        assert env['CLAUDE_CODE_INCLUDE_PARTIAL_MESSAGES'] == '0'


async def _add_msg(maker, task_id, role, content, seq):
    """Insert a TaskMessage row."""
    async with maker() as db:
        db.add(
            TaskMessage(
                task_id=task_id,
                role=role,
                content=content,
                seq=seq,
            )
        )
        await db.commit()


class TestStallReaperPartialResult:
    """Verify the reaper preserves partial assistant output
    when force-failing a stalled task.

    This catches the bug where MiniMax's SSE stream drops
    mid-response: the agent's 15000-char report was in
    task_messages but lost on force-fail because no `result`
    event arrived.
    """

    async def test_saves_last_assistant_as_partial_result(self, reaper_env):
        """Stalled task with assistant messages → result preserved."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        await _add_msg(
            maker,
            task_id,
            'assistant',
            'Here is the full ads-tuning report with all 7 '
            'campaigns, per-campaign problems, recommended '
            'actions, and expected outcomes for each.',
            seq=0,
        )

        await _reaper.reap_stalled_running_tasks()

        t = await _get(maker, task_id)
        assert t.status == TaskStatus.FAILED
        assert t.result is not None
        assert '[PARTIAL — stream stalled' in t.result
        assert 'ads-tuning report' in t.result

    async def test_result_event_means_completed_not_failed(self, reaper_env):
        """A recovered `result` event = the deliverable is done.

        The session's main loop finished and only the stop event was
        lost — a transport failure, not a task failure. The task must
        land COMPLETED with the result saved verbatim, never FAILED
        with a "Re-run to retry" banner over finished work.
        """
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        await _add_msg(
            maker,
            task_id,
            'assistant',
            'Thinking out loud about the campaigns...',
            seq=0,
        )
        await _add_msg(
            maker,
            task_id,
            'result',
            'Final tuning report with detailed '
            'recommendations for all 7 active campaigns '
            'including per-keyword bid adjustments and '
            'negation targets.',
            seq=1,
        )

        await _reaper.reap_stalled_running_tasks()

        t = await _get(maker, task_id)
        assert t.status == TaskStatus.COMPLETED
        assert t.error is None
        assert 'tuning report' in t.result
        assert '[PARTIAL' not in t.result

    async def test_declared_result_means_completed(self, reaper_env):
        """Task.result already set (vibe_seller_set_task_result) and
        no error recorded → the agent declared success before the
        stream died → COMPLETED."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        async with maker() as db:
            t = await db.get(Task, task_id)
            t.result = 'AD_AUDIT_2026-06-05.md — full audit, review ok'
            await db.commit()

        await _reaper.reap_stalled_running_tasks()

        t = await _get(maker, task_id)
        assert t.status == TaskStatus.COMPLETED
        assert t.error is None
        assert t.result == 'AD_AUDIT_2026-06-05.md — full audit, review ok'

    async def test_result_plus_error_still_fails(self, reaper_env):
        """result + error together is the documented partial-output-
        on-failure combination — the error wins, task FAILED."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        async with maker() as db:
            t = await db.get(Task, task_id)
            t.result = 'Partial output before the browser died'
            t.error = 'browser cannot start'
            await db.commit()

        await _reaper.reap_stalled_running_tasks()

        t = await _get(maker, task_id)
        assert t.status == TaskStatus.FAILED

    async def test_no_result_when_only_tool_use_messages(self, reaper_env):
        """Tool-use messages aren't useful as partial results."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        await _add_msg(
            maker,
            task_id,
            'tool_use',
            '{"tool": "Read", "input": {}}',
            seq=0,
        )

        await _reaper.reap_stalled_running_tasks()

        t = await _get(maker, task_id)
        assert t.status == TaskStatus.FAILED
        assert t.result is None

    async def test_skips_short_assistant_messages(self, reaper_env):
        """Messages under 100 chars are too short to preserve."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        await _add_msg(maker, task_id, 'assistant', 'OK', seq=0)

        await _reaper.reap_stalled_running_tasks()

        t = await _get(maker, task_id)
        assert t.status == TaskStatus.FAILED
        assert t.result is None

    async def test_no_overwrite_of_existing_result(self, reaper_env):
        """If task already has a result, the reaper keeps it."""
        maker, fake = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=10
        )
        async with maker() as db:
            t = await db.get(Task, task_id)
            t.result = 'Original result from agent'
            await db.commit()
        await _add_msg(maker, task_id, 'assistant', 'Newer message' * 20, seq=0)

        await _reaper.reap_stalled_running_tasks()

        t = await _get(maker, task_id)
        assert t.result == 'Original result from agent'


class TestMaybeBumpUpdatedAt:
    """Throttled DB heartbeat during delta streaming.

    This catches the bug where _emit_ephemeral never bumps
    updated_at, so slow streaming can false-positive trigger
    the stall reaper.
    """

    async def test_first_call_bumps_immediately(self, reaper_env):
        maker, _ = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=0
        )

        mixin = _stream_mod._StreamMixin()
        mixin.task_id = task_id

        await mixin._maybe_bump_updated_at()

        t = await _get(maker, task_id)
        assert t.updated_at is not None

    async def test_second_call_within_60s_is_noop(self, reaper_env):
        """Throttle: second call <60s after first does no DB write."""
        maker, _ = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=0
        )

        mixin = _stream_mod._StreamMixin()
        mixin.task_id = task_id

        await mixin._maybe_bump_updated_at()
        t1 = await _get(maker, task_id)
        first_ts = t1.updated_at

        await mixin._maybe_bump_updated_at()
        t2 = await _get(maker, task_id)
        assert t2.updated_at == first_ts

    async def test_call_after_60s_bumps_again(self, reaper_env):
        """After the throttle window, a new bump is written."""
        maker, _ = reaper_env
        task_id = await _seed(
            maker, status=TaskStatus.RUNNING, minutes_since_update=0
        )

        mixin = _stream_mod._StreamMixin()
        mixin.task_id = task_id

        await mixin._maybe_bump_updated_at()
        t1 = await _get(maker, task_id)
        first_ts = t1.updated_at

        # Simulate 61s elapsed
        mixin._last_updated_at_bump = datetime.now(UTC) - timedelta(seconds=61)

        await mixin._maybe_bump_updated_at()
        t2 = await _get(maker, task_id)
        assert t2.updated_at != first_ts
