"""Tasks that apply an approved execution plan, and what they approve.

When a person approves changes in a run workspace, the ads service
issues an execution plan, run only by this installation's own agent, in
the plan's store's task. Which plan needs a task, and when, is the
service's decision (the runner's heartbeat, the grace after issue, the
``next_plan_id`` chain, a plan that grew, one launch per plan). This
side only knows its own tasks:

1. every 10 minutes, the system schedule ``SYSTEM_ADS_PLANS_ID``
   (shown with the other schedules, enabled only while the ads
   workspace is available: app/ads_plan_schedule.py) asks
   ``GET /v1/plans?needs_task=true`` — the plans the service says need a
   task now, each with its ``launch``. That check runs no agent turn;
   with nothing due no task starts;
2. a plan is skipped while an agent is at work on any task in
   ``launch.skip_if_task_open`` here — running or queued, not idle,
   waiting for the person or ended (the one fact only this side has);
3. otherwise the launch is recorded first (``POST /v1/plans/{id}/
   launched`` with the task id it is about to use): a 409 (taken,
   stale, not due) starts nothing;
4. then the store's task starts with the served title and request
   (:func:`start_task`), as the schedule's run, and ``AdsPlanLaunch``
   remembers it: that
   task's ``execute`` declaration counts the person's approval on the
   workspace page as the go-ahead (``launched_plans``).

What the approval says is the service's: ``plan.approval.lines`` on
``GET /v1/plans/{id}``, written as they came (:func:`approval_lines`).
There is no client wording to fall back on.
"""

from __future__ import annotations

from datetime import UTC, datetime
import logging
import uuid

from sqlalchemy import select

from app import ads_client, ads_plan_schedule, ads_stores, user_language
from app.ai.profiles import DEFAULT_PROFILE_ID, resolve_owner_profile
from app.config import DEFAULT_USER_ID
from app.database import async_session
from app.events.bus import event_bus
from app.models.ads_run import AdsPlanLaunch
from app.models.schedule import Schedule
from app.models.store import Store
from app.models.task import Task
from app.models.user import User
from app.scheduler.cron import register_ads_plans_fire
from app.schemas.task import TaskResponse
from app.task_launch import schedule_or_run
from app.task_states import TaskStatus
from app.telemetry_events import TaskSource, TelemetryEvent
from app.telemetry_tasks import send_task_created

logger = logging.getLogger(__name__)


class ApprovalUnavailable(Exception):
    """The service did not answer a plan's approval lines."""


async def launched_plans(db, task_id: str) -> list[str]:
    """The plans *task_id* was started to apply, oldest first.

    That task opens with no proposal turn of its own: the person
    approved the changes on the workspace page, and that approval is the
    confirmation an ``execute`` declaration needs — for these plans only.
    """
    rows = await db.execute(
        select(AdsPlanLaunch.plan_id)
        .where(AdsPlanLaunch.task_id == task_id)
        .order_by(AdsPlanLaunch.created_at)
    )
    return [r for r in rows.scalars().all() if r]


async def approval_lines(
    db, plan_ids: list[str], lang: str | None
) -> list[str]:
    """Each plan's ``plan.approval.lines``, as the service words them.

    Raises:
        ApprovalUnavailable: a plan's lines could not be read.
    """
    out: list[str] = []
    for plan_id in plan_ids:
        try:
            body = await ads_client.call(
                db,
                f'/v1/plans/{plan_id}',
                params=user_language.params(lang) or None,
            )
        except ads_client.AdsServiceError as exc:
            logger.info('ads plan %s approval not read: %s', plan_id, exc)
            raise ApprovalUnavailable(plan_id) from None
        plan = body.get('plan') if isinstance(body, dict) else None
        approval = plan.get('approval') if isinstance(plan, dict) else None
        lines = approval.get('lines') if isinstance(approval, dict) else None
        if not isinstance(lines, list) or not lines:
            raise ApprovalUnavailable(plan_id)
        out.extend(str(line) for line in lines)
    return out


async def start_task(
    db,
    *,
    plan_id: str,
    store: Store,
    title: str,
    prompt: str,
    owner_id: str | None = None,
    task_id: str | None = None,
    schedule_id: str | None = None,
) -> Task:
    """Start the store's task that applies *plan_id*, worded as served.

    The task is its owner's (else the admin's), on that person's model
    profile, and runs auto: the plan was reviewed on the workspace page.
    Started by the system schedule (*schedule_id*), it is that
    schedule's run, in its history.
    """
    owner_id = owner_id or DEFAULT_USER_ID
    owner = await db.get(User, owner_id)
    profile = await resolve_owner_profile(owner, db) or DEFAULT_PROFILE_ID
    task = Task(
        id=task_id or str(uuid.uuid4()),
        store_id=store.id,
        created_by=owner_id,
        title=title,
        description=prompt,
        status=TaskStatus.PENDING,
        plan_mode=False,
        schedule_id=schedule_id,
        source=TaskSource.SCHEDULE if schedule_id else TaskSource.OTHER,
        ai_profile_id=profile,
    )
    db.add(task)
    await db.flush()
    launch = await db.get(AdsPlanLaunch, plan_id)
    if launch is None:
        db.add(AdsPlanLaunch(plan_id=plan_id, task_id=task.id))
    else:
        launch.task_id = task.id
    await db.commit()
    await db.refresh(task)
    payload = TaskResponse.model_validate(task)
    payload.created_by_name = owner.username if owner else 'admin'
    await event_bus.emit(
        TelemetryEvent.TASK_CREATED,
        {
            'task_id': task.id,
            'store_id': task.store_id,
            'task': payload.model_dump(mode='json'),
        },
    )
    send_task_created(task, user_id=owner_id)
    await schedule_or_run(task.id, store)
    logger.info('ads plan %s: started task %s', plan_id, task.id)
    return task


#: The statuses in which an agent is, or will be, working on a task:
#: running or queued. A task idle or waiting for the person (planned,
#: waiting) or ended does not count — the person who pressed 执行 and
#: never came back to it would otherwise leave the plan with no task.
_AT_WORK = frozenset({
    TaskStatus.PENDING,
    TaskStatus.QUEUED,
    TaskStatus.DESIGNING,
    TaskStatus.RUNNING,
})


async def _any_at_work(db, task_ids) -> bool:
    for task_id in task_ids if isinstance(task_ids, list) else []:
        task = await db.get(Task, str(task_id)) if task_id else None
        if task is not None and task.status in _AT_WORK:
            return True
    return False


async def launch(db, plan: dict, schedule_id: str | None = None) -> str:
    """Start the task the service says *plan* needs, unless one of ours
    is still on it. Returns what happened (logged; the tests read it):
    ``task_open``, ``no_store``, ``refused``, ``launched``."""
    spec = plan.get('launch') if isinstance(plan.get('launch'), dict) else {}
    if await _any_at_work(db, spec.get('skip_if_task_open')):
        return 'task_open'
    store = await db.get(Store, str(spec.get('store_id') or ''))
    if store is None:
        return 'no_store'
    task_id = str(uuid.uuid4())
    try:
        # A client fact, never an agent's call: no task or store header.
        await ads_client.call(
            db,
            f'/v1/plans/{plan["id"]}/launched',
            method='POST',
            json_body={
                'launch_ref': spec.get('launch_ref'),
                'task_id': task_id,
            },
        )
    except ads_client.AdsServiceError as exc:
        logger.info('ads plan %s: launch not recorded: %s', plan['id'], exc)
        return 'refused'
    origin = await db.get(Task, str(spec.get('origin_task') or ''))
    await start_task(
        db,
        plan_id=str(plan['id']),
        store=store,
        title=str(spec.get('task_title') or ''),
        prompt=str(spec.get('task_prompt') or ''),
        owner_id=origin.created_by if origin is not None else None,
        task_id=task_id,
        schedule_id=schedule_id,
    )
    return 'launched'


async def _still_on(db, schedule_id: str) -> bool:
    sched = await db.get(Schedule, schedule_id)
    if sched is not None:
        await db.refresh(sched)
    return sched is not None and bool(sched.is_active)


async def run_once(db, schedule_id: str | None = None) -> dict[str, str]:
    """Ask which plans need a task now and start each one's.

    Raises:
        ads_client.AdsServiceError: the service could not be asked.
    """
    body = await ads_client.call(
        db,
        '/v1/plans',
        params={
            'needs_task': 'true',
            **await user_language.installation_params(db, None),
        },
    )
    plans = body.get('plans') if isinstance(body, dict) else None
    outcome: dict[str, str] = {}
    for plan in plans if isinstance(plans, list) else []:
        if not isinstance(plan, dict) or not plan.get('id'):
            continue
        if schedule_id and not await _still_on(db, schedule_id):
            # The workspace was turned off mid-fire: no more launches.
            break
        try:
            outcome[str(plan['id'])] = await launch(db, plan, schedule_id)
        except Exception:
            # One plan this side cannot act on never stops the others.
            logger.warning(
                'ads plan %s: launch failed', plan.get('id'), exc_info=True
            )
            await db.rollback()
            outcome[str(plan['id'])] = 'error'
    if outcome:
        logger.info('ads plans: %s', outcome)
    return outcome


async def run_schedule_fire(schedule_id: str, **_job_kwargs) -> None:
    """One fire of the system schedule (``SYSTEM_ADS_PLANS_ID``).

    The check itself runs no agent and spends no model tokens: with
    nothing due, no task starts and only the schedule's
    ``last_checked_at`` moves. A due plan's task is this schedule's run.
    """
    async with async_session() as db:
        sched = await db.get(Schedule, schedule_id)
        if sched is None or not sched.is_active:
            return
        try:
            outcome = await run_once(db, schedule_id=schedule_id)
        except ads_client.AdsServiceError as exc:
            logger.info('ads plans check failed: %s', exc)
            outcome = {}
        sched = await db.get(Schedule, schedule_id)
        if sched is not None:
            sched.last_checked_at = datetime.now(UTC).isoformat()
            await db.commit()
    await event_bus.emit(
        'schedule_checked',
        {
            'schedule_id': schedule_id,
            'launched': sum(1 for v in outcome.values() if v == 'launched'),
        },
    )


register_ads_plans_fire(run_schedule_fire)
ads_stores.follow_workspace(ads_plan_schedule.ensure)
