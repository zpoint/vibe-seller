"""Give a WAITING task parked before reason codes its code (once).

A release before ``reason_code`` stored a server-written WAITING reason
as fixed English only, which the card showed as is to every user. A
task still waiting on one would keep showing English after the upgrade;
each boot codes such a task from that fixed text so the SPA shows it in
the user's language. An agent-declared reason is the agent's own text
and is left as it is.
"""

import json

from sqlalchemy import select

from app.models.task import Task
from app.task_states import TaskStatus

# The fixed English each server park wrote, by the code it now writes.
_LEGACY_PREFIXES = (
    ('The agent asked a question and paused after waiting', 'question_parked'),
    ('Agent asked a question; awaiting operator input', 'question'),
    ('Agent exited with incomplete steps', 'incomplete_steps'),
    ('Agent exited with text-only output', 'text_only'),
)


def legacy_code(reason: object) -> str | None:
    if not isinstance(reason, str):
        return None
    for prefix, code in _LEGACY_PREFIXES:
        if reason.startswith(prefix):
            return code
    return None


async def code_legacy_wait_reasons(session) -> int:
    """Commits in the caller's session; returns how many it coded."""
    rows = (
        await session.execute(
            select(Task).where(
                Task.status == TaskStatus.WAITING,
                Task.wait_condition.is_not(None),
            )
        )
    ).scalars()
    coded = 0
    for task in rows:
        try:
            cond = json.loads(task.wait_condition)
        except ValueError:
            continue
        if not isinstance(cond, dict) or cond.get('reason_code'):
            continue
        code = legacy_code(cond.get('reason'))
        if code is None:
            continue
        cond['reason_code'] = code
        task.wait_condition = json.dumps(cond)
        coded += 1
    if coded:
        await session.commit()
    return coded
