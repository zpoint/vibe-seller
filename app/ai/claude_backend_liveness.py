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
