"""A blank plan is never put up for review.

An agent can call ExitPlanMode with no plan text (no plan file written,
only the deprecated ``allowedPrompts`` in the input). Saving that made
an EMPTY plan reviewable: a schedule's empty proposal could be approved
(``ready``) and then every fire answered 409 because there was no plan.

The FakeAgent saves its plan through the same ``save_agent_plan`` the
real hook uses, so these journeys run the real persistence rule; the
hook's refusal round is pinned in ``tests/unit/test_empty_exit_plan_mode``.
"""

import asyncio

import pytest
from sqlalchemy import select

import app.database as _db
from app.models.schedule import Schedule
from app.scheduler.plan_reaper import reap_stuck_planning_tasks
from tests.workflow.conftest import TERMINAL_STATUSES, wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = pytest.mark.workflow


async def _schedule(schedule_id: str) -> Schedule:
    async with _db.async_session() as db:
        return (
            await db.execute(select(Schedule).where(Schedule.id == schedule_id))
        ).scalar_one()


async def _planner_id(client, schedule_id: str) -> str:
    for _ in range(100):
        sched = (await client.get(f'/api/schedules/{schedule_id}')).json()
        if sched.get('current_planning_task_id'):
            return sched['current_planning_task_id']
        await asyncio.sleep(0.05)
    raise AssertionError('No planning task appeared')


@pytest.mark.parametrize('blank', ['', '  \n\t'], ids=['empty', 'whitespace'])
async def test_a_blank_plan_never_waits_for_approval(
    admin_client, install_fake_agent, blank
):
    install_fake_agent.default_scenario = FakeAgentScenario(plan=blank)
    r = await admin_client.post(
        '/api/tasks', json={'title': 'Plan something', 'plan_mode': True}
    )
    assert r.status_code in (200, 201), r.text
    task_id = r.json()['id']

    data = await wait_for_task(admin_client, task_id, TERMINAL_STATUSES)

    assert data['status'] != 'planned'
    assert not data.get('plan')
    assert not data.get('plan_history')


async def test_a_schedule_planner_with_a_blank_plan_fails_planning(
    admin_client, install_fake_agent
):
    install_fake_agent.default_scenario = FakeAgentScenario(plan='')
    r = await admin_client.post(
        '/api/schedules',
        json={
            'title': 'Weekly check',
            'description': 'Check every listing',
            'schedule_type': 'days',
            'schedule_time': '09:05',
            'plan_mode': True,
        },
    )
    assert r.status_code == 201, r.text
    schedule_id = r.json()['id']
    planner_id = await _planner_id(admin_client, schedule_id)

    planner = await wait_for_task(admin_client, planner_id, TERMINAL_STATUSES)
    assert planner['status'] == 'failed'
    assert not planner.get('plan')

    await reap_stuck_planning_tasks()

    sched = await _schedule(schedule_id)
    assert sched.plan_status == 'failed'
    assert sched.plan_error_code == 'no_plan'
    assert sched.proposed_plan is None
    assert sched.plan is None
    # Nothing to approve, so nothing a fire could run.
    r = await admin_client.post(
        f'/api/schedules/{schedule_id}/plan/approve',
        json={'plan_version': sched.plan_version},
    )
    assert r.status_code == 409, r.text
