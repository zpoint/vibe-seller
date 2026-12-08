"""Workflow tests for concurrent waits (M9 A7).

20 concurrent ``wait_task`` long-polls on running tasks while a
writer keeps working. The contract: the writes must not stall (their
latency stays bounded), and no DB connection may be held across the
wait — which the stall bound proves operationally (SQLite blocks a
writer while a reader holds a transaction, so a held connection
would freeze every write until the wait ended) and which the code
proves by design (``wait_task`` rolls the request session back
before polling and each poll uses its own short-lived session).
"""

import asyncio
import shutil
import time

import pytest

from app.workspace.manager import VIBE_SELLER_DIR
from tests.workflow.conftest import wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario
from tests.workflow.test_wf_agent_mcp import call_tool, make_store

pytestmark = pytest.mark.workflow

_TASKS_DIR = VIBE_SELLER_DIR / 'tasks'

# A write that takes longer than this while 20 waits poll is a stall:
# the poll cycle is ~1 s with short-lived sessions, so a healthy
# write lands in well under this bound.
WRITE_STALL_BOUND_SECONDS = 10.0


class TestConcurrentWaits:
    async def test_twenty_waits_do_not_stall_writes(
        self, admin_client, install_fake_agent
    ):
        # Four gate-held RUNNING tasks for the waiters to poll.
        gate = asyncio.Event()
        install_fake_agent.default_scenario = FakeAgentScenario(
            result='held', gate=gate
        )
        store_id = await make_store(admin_client, 'Concurrency Store')
        task_ids = []
        for i in range(4):
            r = await admin_client.post(
                '/api/tasks',
                json={'title': f'held {i}', 'store_id': store_id},
            )
            task_ids.append(r.json()['id'])
        for task_id in task_ids:
            await install_fake_agent.wait_started(task_id)

        # The writer's latencies, measured WHILE the waits poll.
        write_latencies: list[float] = []
        stop = asyncio.Event()

        async def _writer():
            n = 0
            while not stop.is_set():
                started = time.monotonic()
                r = await admin_client.post(
                    '/api/tasks',
                    json={
                        'title': f'writer {n}',
                        'description': 'x',
                        'defer_start': True,
                    },
                )
                assert r.status_code == 200, r.text
                write_latencies.append(time.monotonic() - started)
                n += 1
                await asyncio.sleep(0.2)

        async def _waiter(task_id: str):
            result, envelope = await call_tool(
                admin_client,
                'wait_task',
                {'task_id': task_id, 'timeout_seconds': 8},
            )
            # The gates are still held: every wait runs its full
            # course as a long-poll (or ends on the disconnect path —
            # either way it must not be an error).
            assert envelope['isError'] is False, result

        writer = asyncio.create_task(_writer())
        try:
            # 20 concurrent long-polls, five per running task.
            await asyncio.gather(*[
                _waiter(task_ids[i % len(task_ids)]) for i in range(20)
            ])
        finally:
            stop.set()
            await writer
            gate.set()
            for task_id in task_ids:
                await wait_for_task(admin_client, task_id, timeout=10.0)
                shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)

        # THE contract: writes kept landing while 20 waits polled.
        assert len(write_latencies) >= 5, write_latencies
        worst = max(write_latencies)
        assert worst < WRITE_STALL_BOUND_SECONDS, (
            f'a write took {worst:.1f}s under 20 concurrent waits — '
            'a connection is being held across the wait'
        )
