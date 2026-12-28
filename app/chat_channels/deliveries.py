"""Holding shutdown's cancel off a delivery that has started.

A graceful stop must never leave a message sent but unrecorded: cutting
a job between the platform send and its record makes the next boot send
it again. Every path that puts a message into a chat and then records
that it went out (a task report and its files, a message's or a click's
answer, a cut-off notice) runs both halves inside
:meth:`Deliveries.section`. ``ChatManager.stop()`` never cancels a task
in one; a send that still will not finish is cancelled after a second
bounded wait, and logged.
"""

import asyncio
from contextlib import contextmanager
import logging

logger = logging.getLogger(__name__)


class Deliveries:
    """The jobs inside a send-and-record section right now."""

    def __init__(self):
        #: task -> how many sections it is inside (nested sections stay
        #: held until the outermost one ends).
        self._tasks: dict[asyncio.Task, int] = {}

    @contextmanager
    def section(self):
        """Mark the current job as inside a send-and-record section.

        The mark is set before the caller's first await, so ``stop()``
        sees it in time: nothing awaits between the mark and the send.
        """
        task = asyncio.current_task()
        if task is None:
            yield
            return
        held = self._tasks.get(task, 0)
        self._tasks[task] = held + 1
        try:
            yield
        finally:
            if held:
                self._tasks[task] = held
            else:
                self._tasks.pop(task, None)

    def holding(self, task: asyncio.Task) -> bool:
        """Whether *task* is inside a section now."""
        return task in self._tasks

    async def wait(self, tasks, grace: float) -> None:
        """Wait up to *grace* for tasks still in a section; cancel and
        log any that will not finish (a send retrying for minutes)."""
        live = [task for task in tasks if task and task in self._tasks]
        if not live:
            return
        _, stuck = await asyncio.wait(live, timeout=grace)
        for task in stuck:
            logger.warning('chat delivery still running at shutdown: cancelled')
            task.cancel()
