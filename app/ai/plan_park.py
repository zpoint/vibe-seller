"""A plan waiting for review gives its agent slot back.

**An agent slot is held only by an agent that can make progress**
(app/ai/question_wait.py). A plan waiting for the user's Confirm is a
person's decision, not work: unbounded, two plans nobody reviewed held
both default slots and every task queued behind them waited for ever.

So the review wait is bounded (``VIBE_PLAN_REVIEW_TIMEOUT_S``). Past it
the session stops itself; the task stays PLANNED with its plan, which
is all the UI needs to show Confirm. Confirm then starts a new session
that resumes this one and executes (``execute_planned_task``); feedback
resumes it to re-plan. A stop is not an error and not a failed resume
(``_apply_exit_code``, ``_is_resume_failure``), and a resume waits for
the stopping session to exit (``ClaudeBackendManager.run``).
"""

import asyncio
import json
import logging

from app.ai.question_wait import plan_review_timeout_s

logger = logging.getLogger(__name__)


async def park_plan_for_review(session) -> None:
    """Stop ``session``; its task waits PLANNED, its slot free.

    No control response is sent. ``stop()`` runs as its own task — the
    caller runs inside ``session._task``, which ``stop()`` waits on.
    """
    session._plan_park = True
    logger.info(
        'Task %s: plan not reviewed within %.0fs — stopping the agent '
        'to free its slot; the plan waits for Confirm',
        session.task_id[:8],
        plan_review_timeout_s(),
    )
    await session._emit_message(
        'agent_event',
        json.dumps({'event': 'plan_parked', 'reason': 'review_timeout'}),
    )
    asyncio.create_task(session.stop())


async def wait_out_plan_park(session) -> None:
    """Wait for a session that is stopping to park its plan to exit.

    The run that resumes it (Confirm, feedback) must not start while the
    old process still holds the task.
    """
    if session and session.running and session._plan_park and session._task:
        try:
            await asyncio.shield(session._task)
        except (asyncio.CancelledError, Exception):
            pass
