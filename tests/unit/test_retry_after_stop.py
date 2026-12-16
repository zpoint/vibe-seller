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
from types import SimpleNamespace

import pytest

from app.ai.claude_backend_manager import ClaudeCodeBackend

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
