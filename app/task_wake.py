"""What a woken task's next turn is told.

Two executors deliver a wake: ``execute_woken_task`` to a task that may
act, and ``auto_run_task`` to one still in the plan phase
(:func:`app.plan_states.plan_phase_active`), whose turn must plan.
"""

from datetime import UTC, datetime
import json

from sqlalchemy import select

from app.database import async_session
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.subtask_results import children_done_context, children_snapshot
from app.task_runner import (
    PromptBundle,
    coalesce_history,
    format_trigger_context,
)
from app.telemetry_tasks import send_task_resumed


async def read_wake(db, task: Task, condition: dict) -> tuple[str, str | None]:
    """``(trigger context, sub-task outcomes it hands over)``."""
    strategy = condition.get('check_strategy', 'manual')
    woken_by = condition.get('woken_by', strategy)

    wait_secs: float | None = None
    if wait_started := condition.get('waiting_since'):
        try:
            wait_secs = (
                datetime.now(UTC) - datetime.fromisoformat(wait_started)
            ).total_seconds()
        except (ValueError, TypeError):
            wait_secs = None
    send_task_resumed(task, wait_secs=wait_secs, wake_reason=woken_by)

    if woken_by != 'children':
        return (
            format_trigger_context(
                strategy, woken_by, condition.get('trigger_data')
            ),
            None,
        )
    # Read now, not at wake: a sub-task the user followed up on
    # meanwhile counts with its latest outcome.
    kids = list(
        (
            await db.execute(
                select(Task)
                .where(Task.parent_task_id == task.id)
                .order_by(Task.created_at)
            )
        ).scalars()
    )
    return children_done_context(kids), children_snapshot(kids)


async def task_history(db, task_id: str) -> list[dict]:
    """The transcript a fresh session needs if ``--resume`` fails."""
    msgs = await db.execute(
        select(TaskMessage)
        .where(TaskMessage.task_id == task_id)
        .order_by(TaskMessage.seq)
    )
    return coalesce_history(msgs.scalars().all())


async def inject_planning_wake(
    task_id: str, bundle: PromptBundle
) -> tuple[PromptBundle, dict, list[dict] | None]:
    """Put a wake's reply into a planning turn.

    Returns ``(bundle, row writes, history)``. The row writes consume
    the wake and belong to the launch's status transition: until the
    run holds its slot the row keeps the reply, so a restart still
    delivers it. Unchanged when the task carries no wake.
    """
    async with async_session() as db:
        task = await db.get(Task, task_id)
        condition = json.loads(task.wait_condition or '{}')
        if 'woken_at' not in condition:
            return bundle, {}, None
        context, delivered = await read_wake(db, task, condition)
        history = await task_history(db, task_id)

    prompt = (
        f'{context}\n\n--- Original task, still being planned '
        f'(for reference) ---\n{bundle.prompt}'
    )
    if task.plan:
        prompt += f'\n\nYour draft plan, not approved:\n{task.plan}'
    writes: dict = {'wait_condition': None}
    if delivered is not None:
        writes['children_snapshot'] = delivered
    return (
        PromptBundle(
            prompt=prompt,
            system_extra=bundle.system_extra,
            mode=bundle.mode,
            answered=True,
        ),
        writes,
        history,
    )
