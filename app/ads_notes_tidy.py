"""The plain-tidy task a retraction pass queues for the same night.

Split from ``app/task_runner_auto.py`` to keep that module under the
size gate. Imported only by the runner (and its tests): it pulls
``app.telemetry_tasks``, whose import chain (the ``ai`` package)
must not be entered from ``app/ads_notes_contract.py``, which the
ads modules import early.
"""

from __future__ import annotations

import logging

from app.database import async_session
from app.models.store import Store
from app.models.task import Task
from app.prompts import CATALOG_DESC_L2, CATALOG_DESC_L3, render_prompt
from app.task_states import TaskStatus
from app.telemetry_events import TaskSource
from app.telemetry_tasks import send_task_created

logger = logging.getLogger(__name__)


async def create_ads_tidy_task(
    pass_task_id: str, tidy_task_id: str, store: Store | None
) -> Task:
    """Create the plain-tidy half of a retraction pair, PENDING.

    A sibling of the pass's task — same schedule, store, profile,
    batch and description an ordinary catalog-sync task of that scope
    gets — so the run is exactly what an install owing nothing would
    execute.
    Submitted elsewhere, not here: this module cannot import the
    queue without an import cycle. The queue starts a store half once
    the pass's coroutine — snapshot, guard and restore included — has
    fully returned; the global half's wait (the night's store runs
    first) is the orphan reconciler's to own, restart-stable.
    """
    async with async_session() as db:
        pass_task = await db.get(Task, pass_task_id)
        if pass_task is None:
            raise ValueError(f'pass task {pass_task_id} not found')
        description = (
            CATALOG_DESC_L2
            if pass_task.store_id is None
            else render_prompt(
                CATALOG_DESC_L3, store_slug=store.slug if store else ''
            )
        )
        tidy = Task(
            id=tidy_task_id,
            store_id=pass_task.store_id,
            schedule_id=pass_task.schedule_id,
            created_by=pass_task.created_by,
            title=pass_task.title,
            description=description,
            status=TaskStatus.PENDING,
            plan_mode=False,
            source=TaskSource.SCHEDULE,
            ai_profile_id=pass_task.ai_profile_id or 'default',
            # The night's batch, so the global tidy half's waiter (and
            # the batch's UI) sees this run as part of the same night.
            batch_id=pass_task.batch_id,
        )
        db.add(tidy)
        await db.commit()
        await db.refresh(tidy)
    send_task_created(tidy)
    return tidy
