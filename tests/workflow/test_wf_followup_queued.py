"""A follow-up waiting for an agent slot shows as queued, not running.

A message on a finished task starts a new turn, but the agent needs a
slot first, and with every slot busy it waits. The task must say what is
true while it waits — QUEUED — and move to RUNNING only once the agent
has its slot; meanwhile the row carries the message as a wake, so a
restart that finds it still queued delivers it instead of losing it.
"""

import asyncio
import json
import uuid

import pytest

from app import database as _db
from app.models.task import Task
from app.task_states import TaskStatus
from tests.workflow.conftest import wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = pytest.mark.workflow


async def _finished_task(admin_user, status=TaskStatus.COMPLETED) -> str:
    task_id = str(uuid.uuid4())
    async with _db.async_session() as db:
        db.add(
            Task(
                id=task_id,
                created_by=admin_user.id,
                title='chat',
                status=status,
                result='done',
                error='boom' if status == TaskStatus.FAILED else None,
            )
        )
        await db.commit()
    return task_id


async def _row(task_id) -> Task:
    async with _db.async_session() as db:
        return await db.get(Task, task_id)


@pytest.fixture
def slot_gate(install_fake_agent, monkeypatch):
    """Every agent run waits here, as if for a busy slot."""
    gate = asyncio.Event()
    run = install_fake_agent.run

    async def gated_run(*args, **kwargs):
        await gate.wait()
        return await run(*args, **kwargs)

    monkeypatch.setattr(install_fake_agent, 'run', gated_run)
    install_fake_agent.default_scenario = FakeAgentScenario(result='ok')
    return gate


@pytest.mark.parametrize('was', [TaskStatus.COMPLETED, TaskStatus.FAILED])
async def test_a_follow_up_waits_queued_then_runs(
    admin_client, admin_user, slot_gate, was
):
    task_id = await _finished_task(admin_user, was)
    r = await admin_client.post(
        f'/api/tasks/{task_id}/messages', json={'content': 'one more thing'}
    )
    assert r.status_code == 200, r.text
    await asyncio.sleep(0.2)
    task = await _row(task_id)
    assert task.status == TaskStatus.QUEUED
    wake = json.loads(task.wait_condition)
    assert wake['woken_by'] == 'user'
    assert wake['trigger_data'].endswith('one more thing')
    assert task.error is None

    slot_gate.set()
    await wait_for_task(admin_client, task_id, 'completed', timeout=10)
    task = await _row(task_id)
    assert task.wait_condition is None
    assert task.started_at


async def test_a_queued_follow_up_that_cannot_start_goes_back(
    admin_client, admin_user, install_fake_agent, monkeypatch
):
    task_id = await _finished_task(admin_user)

    async def refused(*args, **kwargs):
        return False

    monkeypatch.setattr(install_fake_agent, 'run', refused)
    await admin_client.post(
        f'/api/tasks/{task_id}/messages', json={'content': 'again'}
    )
    await asyncio.sleep(0.2)
    task = await _row(task_id)
    assert task.status == TaskStatus.COMPLETED
    assert task.wait_condition is None
