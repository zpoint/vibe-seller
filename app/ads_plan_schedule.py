"""The ads workspace's system schedule (「广告工作台定时任务」).

It exists only while the ads service shows this installation's ads
workspace (``workspace.available`` on its store answer): with no
workspace there is no plan to apply. Created on the first store answer
that shows it, its title and description kept current on every one.
An answer that does not show it disables it (still listed, never
firing), and every task it started that is still live is stopped
through the normal stop path — nothing of it keeps running out of
sight; the next answer that shows it enables it again. An unreachable
service changes nothing. Shown with the other schedules, every 10 minutes, and
always running like every system schedule. What one fire does is
:func:`app.ads_plan_tasks.run_schedule_fire`.
"""

from __future__ import annotations

import logging

from sqlalchemy import select

from app.config import AI_BOT_USER_ID
from app.models.schedule import Schedule
from app.models.schedule_constants import SYSTEM_ADS_PLANS_ID, PhaseMode
from app.models.task import Task
from app.scheduler.cron import add_schedule_job_for, remove_schedule_job
from app.scheduler.task_queue import task_queue_scheduler
from app.task_finalize import stop_as_failed
from app.task_states import STOPPABLE, TaskStatus

logger = logging.getLogger(__name__)

#: Minutes between fires.
EVERY_MINUTES = 10

#: The row's own words (the page shows its translated ones).
TITLE = 'Ads workspace schedule'
DESCRIPTION = (
    'With the ads workspace on, Vibe Seller checks every 10 minutes for '
    'changes you newly approved in the ads workspace and, when some need '
    'applying, starts a task in that store to apply them.'
)

#: Why a live task of the schedule was stopped.
STOPPED = 'Stopped: the ads workspace was turned off.'


async def ensure(db, available: bool) -> None:
    """Create, refresh and enable the schedule when the workspace is
    available; else disable it and stop what it started."""
    sched = await db.get(Schedule, SYSTEM_ADS_PLANS_ID)
    if available and sched is None:
        sched = Schedule(
            id=SYSTEM_ADS_PLANS_ID,
            title=TITLE,
            description=DESCRIPTION,
            schedule_type='minutes',
            schedule_time='00:00',
            interval_value=EVERY_MINUTES,
            is_active=True,
            plan_mode=False,
            ai_profile_id=None,
            is_system=True,
            phase_mode=PhaseMode.ADS_PLANS,
            created_by=AI_BOT_USER_ID,
        )
        db.add(sched)
        await db.commit()
        await db.refresh(sched)
        add_schedule_job_for(sched)
        logger.info('ads workspace schedule created')
    elif available:
        enable = not sched.is_active
        if enable or (sched.title, sched.description) != (TITLE, DESCRIPTION):
            sched.title = TITLE
            sched.description = DESCRIPTION
            sched.is_active = True
            await db.commit()
        if enable:
            await db.refresh(sched)
            add_schedule_job_for(sched)
            logger.info('ads workspace schedule enabled')
    elif sched is not None and sched.is_active:
        remove_schedule_job(SYSTEM_ADS_PLANS_ID)
        sched.is_active = False
        await db.commit()
        await stop_started_tasks(db)
        logger.info('ads workspace schedule disabled')


async def stop_started_tasks(db) -> list[str]:
    """Stop every live task the schedule started, as a person's Stop
    does: a queued one leaves the queue, then each is failed and its
    agent stopped (``task_finalize.stop_as_failed``)."""
    rows = await db.execute(
        select(Task.id, Task.status, Task.store_id).where(
            Task.schedule_id == SYSTEM_ADS_PLANS_ID,
            Task.status.in_(STOPPABLE),
        )
    )
    stopped = []
    for task_id, status, store_id in rows.all():
        if status in (TaskStatus.PENDING, TaskStatus.QUEUED):
            await task_queue_scheduler.cancel(task_id, store_id)
        if await stop_as_failed(task_id, STOPPED, 'ads_workspace_off'):
            stopped.append(task_id)
    if stopped:
        logger.info('ads workspace off: stopped tasks %s', stopped)
    return stopped
