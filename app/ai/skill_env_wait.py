"""The Skill hook's environment wait (B').

Extracted from ``claude_backend_hooks`` only to keep that module
under the repo's 800-line gate — the wait belongs to the hook
semantically: it parks the control-request handler (the same
well-precedented park AskUserQuestion uses) until the skill's
packages are installed, bounded, with the two task notices.
"""

import asyncio
import json
import time


async def await_skill_env(session, skill_name: str) -> None:
    """Wait for a skill's dependencies before its load.

    The launch no longer waits for skill deps (the model starts
    answering at once); THIS is where the wait lives, and only for
    a skill whose packages are not installed yet. Bounded at
    ``SKILL_WAIT_S``; on timeout the load is allowed anyway and
    the user is told the task continues without some components
    (the install keeps running in the background). While waiting,
    the task's liveness is tied to the install's progress
    (``proc_guard.last_progress_at``) so the stall reaper never
    sees a healthy install as a dead stream.

    A priority jump cannot preempt a child already running (uv
    locks the venv); the bound covers it.
    """
    from app.ai.unseen_images import NOTICE_ROLE  # noqa: PLC0415
    from app.workspace import proc_guard  # noqa: PLC0415
    from app.workspace.env_prepare import (  # noqa: PLC0415
        SKILL_WAIT_S,
        env_prepare,
    )

    if env_prepare.skill_ready(skill_name):
        return
    if not getattr(session, '_env_notice_posted', False):
        session._env_notice_posted = True
        await session._emit_message(
            NOTICE_ROLE, json.dumps({'kind': 'env_downloading'})
        )
    # A partial notice is only due while the downloading notice is
    # fresh; once it has fired once it never fires again.
    if not getattr(session, '_env_partial_notice_posted', False):
        session._env_partial_notice_due = True

    async def _bump_on_progress() -> None:
        seen = proc_guard.last_progress_at
        deadline = time.monotonic() + SKILL_WAIT_S
        while time.monotonic() < deadline:
            await asyncio.sleep(10)
            if proc_guard.last_progress_at != seen:
                seen = proc_guard.last_progress_at
                await session._maybe_bump_updated_at()

    bumper = asyncio.create_task(_bump_on_progress())
    try:
        ready = await env_prepare.ensure_skill_ready(
            skill_name, timeout_s=SKILL_WAIT_S
        )
    finally:
        bumper.cancel()
        try:
            await bumper
        except asyncio.CancelledError:
            pass
    if not ready and getattr(session, '_env_partial_notice_due', False):
        # At most once per task: a second unready Skill load tells
        # the user nothing new.
        session._env_partial_notice_due = False
        session._env_partial_notice_posted = True
        await session._emit_message(
            NOTICE_ROLE, json.dumps({'kind': 'env_partial'})
        )
