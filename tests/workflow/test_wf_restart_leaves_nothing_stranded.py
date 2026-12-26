"""After a restart, every unfinished task still has a way forward.

A restart loses every agent, queue lane and launcher. Boot recovery and
the plan reaper must leave each unfinished row either finished, queued
to run again, or waiting on something that outlives the process (a
person, a sub-task or a mailbox). A status nobody recovers is a task
that sits there for good, so a new ``TaskStatus`` has to be placed here.
"""

import itertools
import json

import pytest

from app import database as _db
from app.models.schedule import Schedule
from app.models.task import Task
from app.plan_states import PlanStatus
from app.scheduler.plan_reaper import reap_stuck_planning_tasks
from app.scheduler.task_queue import TaskQueueScheduler
from app.task_states import TaskStatus

pytestmark = pytest.mark.workflow

FINISHED = {TaskStatus.COMPLETED, TaskStatus.FAILED}
UNFINISHED = sorted(set(TaskStatus) - FINISHED)
SHAPES = ('direct', 'plan-mode', 'scheduled', 'planner')
# A row the queue must pick up again.
REQUEUED = {TaskStatus.PENDING, TaskStatus.QUEUED}


async def _row(status, shape, *, saved_plan: bool) -> str:
    async with _db.async_session() as db:
        schedule_id = None
        if shape in ('scheduled', 'planner'):
            sched = Schedule(
                title='weekly',
                schedule_type='weekly',
                schedule_time='03:00',
                plan_mode=True,
                plan_status=(
                    PlanStatus.PLANNING
                    if shape == 'planner'
                    else PlanStatus.READY
                ),
                created_by='user-1',
            )
            db.add(sched)
            await db.flush()
            schedule_id = sched.id
        task = Task(
            title='widget-006',
            status=status,
            created_by='user-1',
            schedule_id=schedule_id,
            plan_mode=shape != 'direct',
            is_plan_only=shape == 'planner',
            plan='1. Look' if saved_plan else None,
            # Old enough that the reaper judges it now, not a run later.
            updated_at='2026-01-01T00:00:00+00:00',
            wait_condition=(
                json.dumps({'reason': 'x', 'check_strategy': 'manual'})
                if status == TaskStatus.WAITING
                else None
            ),
        )
        db.add(task)
        await db.flush()
        if shape == 'planner':
            sched.current_planning_task_id = task.id
        await db.commit()
        return task.id


# A scheduled fire at PLANNED runs or waits by whether its plan was
# approved; the plan lifecycle tests own that pair.
CASES = [
    (status, shape, saved_plan)
    for status, shape, saved_plan in itertools.product(
        UNFINISHED, SHAPES, [False, True]
    )
    if (status, shape) != (TaskStatus.PLANNED, 'scheduled')
]


@pytest.mark.parametrize('status,shape,saved_plan', CASES)
async def test_a_restart_strands_no_task(
    override_async_session, status, shape, saved_plan
):
    task_id = await _row(status, shape, saved_plan=saved_plan)

    scheduler = TaskQueueScheduler()
    await scheduler._recover_from_db()
    await reap_stuck_planning_tasks()

    async with _db.async_session() as db:
        task = await db.get(Task, task_id)
    queued = any(task_id in lane for lane in scheduler._queues.values())

    if task.status in FINISHED:
        assert not queued, 'a finished task must not run again'
    elif task.status == TaskStatus.WAITING:
        assert task.wait_condition, 'nothing can wake it'
    elif task.status == TaskStatus.PLANNED and shape in (
        'direct',
        'plan-mode',
    ):
        # Waits for the user to confirm; a restart must not run it.
        assert not queued
    else:
        assert task.status in REQUEUED and queued, (
            f'{status} {shape} left {task.status} with no owner'
        )
