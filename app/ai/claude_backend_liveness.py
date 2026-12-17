"""The liveness surface of the agent backend: which tasks still have
an agent, and waiting for one to be fully over.

Split out of ``claude_backend_manager`` (the 800-line limit) — one
cohesive concern: everything that answers "is an agent alive for this
task right now" and "has the previous run finished dying". The state
it reads (``_sessions``, ``_launching``, ``_settling``) is owned by
:class:`ClaudeCodeBackend`.
"""

from __future__ import annotations

import asyncio
import logging
import time

from app.models.task import Task

logger = logging.getLogger(__name__)


class _LivenessMixin:
    """Liveness queries over the backend's session bookkeeping."""

    def _live_sessions(self) -> list:
        """``(task_id, session)`` for every agent a shutdown would kill.

        Includes sessions whose turn terminator already fired but whose
        PROCESS is still alive (the post-close grace window, or a
        provider stalling between result and exit) — ``running`` means
        "input-capable", not "process alive", and skipping those would
        orphan a live claude subtree across a restart.
        """
        return [
            (tid, s)
            for tid, s in list(self._sessions.items())
            if s
            and (
                s.running
                or (s._proc is not None and s._proc.returncode is None)
            )
        ]

    def live_task_ids(self) -> list[str]:
        return [tid for tid, _s in self._live_sessions()]

    def live_agent_count(self) -> int:
        """How many agents a restart right now would kill.

        The same set ``stop_all`` stops, so "is it safe to restart?" and
        "what does a restart kill?" can never disagree.
        """
        return len(self._live_sessions())

    async def wait_until_gone(
        self, task_id: str, timeout_s: float = 15.0
    ) -> bool:
        """Wait until the previous run is fully over — no launch in
        progress, the process dead AND its bookkeeping (slot release,
        the final session_id persist) finished — the precondition for
        replacing a task's on-disk state.

        A stop marks the task failed the moment it is POSTed, but the
        agent dies asynchronously and its release task persists the
        session_id after that. A retry that wipes or clears in between
        deletes the files the dying CLI is still reading (observed as
        an instant ``Settings file not found`` death) or has its
        cleanup undone by the straggler persist (a cleared session_id
        re-written). Callers that replace a run's state (the retry
        route) await this first; it returns False on timeout (the
        caller proceeds on the old best-effort footing rather than
        refusing a retry of a wedged process).
        """
        deadline = time.monotonic() + timeout_s
        while True:
            settling = self._settling.get(task_id)
            if (
                task_id not in self._launching
                and task_id not in self.live_task_ids()
                and (settling is None or settling.done())
            ):
                if settling is not None and settling.done():
                    del self._settling[task_id]
                return True
            if time.monotonic() >= deadline:
                logger.warning(
                    'Task %s still has a live/launching/settling agent'
                    ' after %.0fs — proceeding',
                    task_id[:8],
                    timeout_s,
                )
                return False
            await asyncio.sleep(0.05)

    def _session_owns_run(
        self,
        task_id: str,
        session,
        expected_retry: int,
        task: Task,
    ) -> bool:
        """Whether *session* is still the task's current run.

        Ownership ends when a newer session replaced it (follow-up,
        resume retry) or when the task was retried since the launch
        (``retry_task`` increments ``retry_count``). A run that lost
        ownership must not write its session_id / result over the fresh
        run: an immediate retry after a stop cleared ``session_id``,
        and the dying run's final persist wrote the old id back.
        """
        if self._sessions.get(task_id) is not session:
            return False
        return (task.retry_count or 0) == expected_retry

    def _bind_run_liveness(
        self,
        task_id: str,
        session,
        expected_retry: int,
        cancel: asyncio.Event | None = None,
    ) -> None:
        """Attach the run-ownership guard and the launch-cancel signal
        to *session* (see :meth:`_session_owns_run`)."""
        session.persist_guard = lambda task: self._session_owns_run(
            task_id, session, expected_retry, task
        )
        session.launch_cancel = cancel
        session._expected_retry = expected_retry

    async def _settle_run(
        self, task_id: str, session, expected_retry: int
    ) -> None:
        """Post-spawn bookkeeping: await the session's stream, persist
        its session_id (only while it still owns the run) and release
        the agent slot."""
        task = getattr(session, '_task', None)
        if task:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        if session.session_id:
            await self._persist_session_id_if_owner(
                task_id, session, expected_retry
            )
        self._slots.release()
