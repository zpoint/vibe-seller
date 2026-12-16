"""Workflow: a message after a stop reaches a NEW turn, not the doomed
session's stdin.

A stop commits FAILED before the agent dies. The message route used
to deliver a message arriving in that window straight to the dying
session's stdin (observed on the mock e2e: the mock was mid-
uninterruptible sleep, the message sat unread, and the continued turn
never started — three launches in the log, none carrying the
continue). The route now waits the death out first, so the follow-up
path spawns a fresh turn carrying the message.
"""

import asyncio
import uuid

import pytest
from sqlalchemy import select

import app.database as _db
from app.models.task import Task
from app.models.user import User
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = [pytest.mark.workflow]


async def _failed_task():
    task_id = str(uuid.uuid4())
    async with _db.async_session() as db:
        u = (await db.execute(select(User).limit(1))).scalars().first()
        db.add(
            Task(
                id=task_id,
                title='reconcile',
                description='reconcile the payouts',
                status='failed',
                plan_mode=False,
                error='Stopped by user',
                error_category='stopped_by_user',
                created_by=u.id,
            )
        )
        await db.commit()
    return task_id


class TestMessageAfterAStop:
    async def test_the_continue_reaches_a_new_turn(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """FAILED row + a session still winding down (the stop's
        window): the message must spawn a fresh turn carrying it, not
        be written into the doomed stdin."""
        task_id = await _failed_task()
        # The doomed session: running, about to die. wait_until_gone
        # models the death — it completes after a moment, flipping
        # the running flag the way the real process exit does.
        install_fake_agent._running[task_id] = True

        async def _die_during_wait(tid, timeout_s=15.0):
            await asyncio.sleep(0.05)
            install_fake_agent._running[tid] = False
            return True

        monkeypatch.setattr(
            install_fake_agent, 'wait_until_gone', _die_during_wait
        )
        install_fake_agent.default_scenario = FakeAgentScenario(
            result='Turn received: go on'
        )

        r = await admin_client.post(
            f'/api/tasks/{task_id}/messages',
            json={'content': 'go on'},
        )
        assert r.status_code == 200, r.text

        # NOT delivered to the doomed session's stdin...
        sent = [
            c
            for c in install_fake_agent.get_calls(task_id)
            if c.action == 'send_message'
        ]
        assert not sent, sent
        # ...but spawned as a fresh turn that carries the message and
        # completes with it.
        task = None
        for _ in range(200):
            async with _db.async_session() as db:
                task = await db.get(Task, task_id)
                if task.status == 'completed':
                    break
            await asyncio.sleep(0.05)
        assert task.status == 'completed', task.status
        runs = [
            c
            for c in install_fake_agent.get_calls(task_id)
            if c.action == 'run'
        ]
        assert runs, 'no fresh turn was spawned'
