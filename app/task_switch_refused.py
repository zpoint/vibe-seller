"""A message whose model cannot take the task's conversation.

The conversation has a picture and the chosen model reads text only
(``app.ai.model_switch.text_only_model``). The turn fails the way one
without credit does — the message stays in the conversation, the reason
is the task's error — only no model is called, and the task keeps the
model it had.
"""

import json

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.task import Task
from app.task_finalize import stop_as_failed
from app.task_outcome import clear_run_state
from app.task_runner_followup import requeue_for_followup
from app.task_states import TaskStatus

CATEGORY = 'model_cannot_see_images'
_UNDELIVERED = 'undelivered'


async def fail_refused_switch(
    db: AsyncSession, task: Task, content: str, model: str
) -> None:
    """Fail *task* for *model*, keeping *content* for the next turn."""
    if task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
        # A new turn on a finished task, like any other follow-up.
        clear_run_state(task)
        await requeue_for_followup(db, task, content)
    task.wait_condition = json.dumps({_UNDELIVERED: content})
    await db.commit()
    await stop_as_failed(
        task.id,
        f'Switch failed: `{model}` does not support images.',
        CATEGORY,
    )


def with_undelivered(task: Task, content: str) -> str:
    """*content*, after what the user said in turns that were refused:
    no agent has read that yet."""
    if task.error_category != CATEGORY:
        return content
    missed = json.loads(task.wait_condition or '{}').get(_UNDELIVERED)
    return f'{missed}\n\n{content}' if missed else content
