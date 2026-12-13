"""Concurrency invariants of the parked-wait design (FakeAgent, no credits).

A parked session — one whose agent ended its turn while background
work it launched is still pending, woken by the parked heartbeat or a
completion notice — interacts with the agent-slot limiter exactly like
any running session: it holds ONE slot, the heartbeat is a write into
the existing process (never a new session, never a second slot), and
the slot is released when the task finishes or is cancelled. These
tests pin that at the workflow tier with the fake agent standing in
for the model; per-session heartbeat independence is pinned at unit
level (tests/unit/test_background_wait.py::TestParkedHeartbeat).
"""

import asyncio

import pytest
from sqlalchemy import select

from app.models import Task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = [pytest.mark.workflow]


async def _create(client, title):
    resp = await client.post('/api/tasks', json={'title': title})
    resp.raise_for_status()
    return resp.json()['id']


async def _states():
    # Imported lazily: the conftest patches async_session per test.
    from app.database import async_session  # noqa: PLC0415

    async with async_session() as db:
        rows = (await db.execute(select(Task.id, Task.status))).fetchall()
        return {row[0]: row[1] for row in rows}


async def _wait_terminal(*ids, timeout=15.0):
    for _ in range(int(timeout / 0.05)):
        states = await _states()
        if all(states.get(t) in ('completed', 'failed') for t in ids):
            return states
        await asyncio.sleep(0.05)
    return await _states()


class TestParkedSlotAccounting:
    async def test_parked_task_holds_one_slot_and_queues_the_second(
        self, admin_client, monkeypatch, install_fake_agent
    ):
        """max_agent_concurrency=1: the first (parked) task runs, the
        second stays QUEUED until the first finishes, and both then
        complete in order. The heartbeat is a write into the parked
        session's own process — it can never appear here as a second
        RUNNING task."""
        from app.ai.claude_backend_manager import (  # noqa: PLC0415
            agent_manager,
        )

        agent_manager.set_max_concurrent(1)
        gate = asyncio.Event()
        try:
            install_fake_agent.default_scenario = FakeAgentScenario(gate=gate)
            first = await _create(admin_client, 'parked one')
            second = await _create(admin_client, 'queued two')

            # The first session's own start event, not a fixed sleep:
            # startup (dispatch, workspace setup, slot acquire) is
            # environment latency, not slot accounting — on a loaded
            # CI runner it outlived the old 0.3s sleep and the assert
            # read zero running tasks (PR #479 CI), the same race its
            # sibling below documents. The session is held by a gate —
            # the parked shape — so the slot is observably held for as
            # long as the assert needs it.
            await install_fake_agent.wait_started(first)
            states = await _states()
            running = [t for t, s in states.items() if s == 'running']
            assert len(running) == 1, (
                f'one slot means one running task — got {running}'
            )
            assert running[0] == first
            second_state = states.get(second)
            assert second_state in ('queued', 'pending'), (
                f'the second task must wait while the first parks '
                f'(state: {second_state})'
            )

            gate.set()
            states = await _wait_terminal(first, second)
            assert states[first] == 'completed'
            assert states[second] == 'completed', (
                'the queued task must start once the parked one finishes'
            )
        finally:
            gate.set()
            agent_manager.set_max_concurrent(2)

    async def test_cancel_frees_the_slot(
        self, admin_client, install_fake_agent
    ):
        """Cancelling the parked task releases its slot: the queued
        task starts immediately after."""
        from app.ai.claude_backend_manager import (  # noqa: PLC0415
            agent_manager,
        )

        agent_manager.set_max_concurrent(1)
        try:
            install_fake_agent.default_scenario = FakeAgentScenario(
                complete_delay=5.0
            )
            first = await _create(admin_client, 'parked to cancel')
            second = await _create(admin_client, 'waiting behind')
            await asyncio.sleep(0.3)

            resp = await admin_client.post(f'/api/tasks/{first}/agent/stop')
            resp.raise_for_status()

            state = None
            for _ in range(300):
                state = (await _states()).get(second)
                if state in ('running', 'completed'):
                    break
                await asyncio.sleep(0.05)
            assert state in ('running', 'completed'), (
                'cancelling the parked task must free the slot'
            )
        finally:
            agent_manager.set_max_concurrent(2)

    async def test_two_parked_tasks_hold_two_slots(
        self, admin_client, install_fake_agent
    ):
        """With two slots, two parked-style tasks each hold exactly
        one slot concurrently and neither starves the other. (The
        fake agent has no real AgentSession, so per-session heartbeat
        independence is pinned at unit level; what this pins is the
        limiter accounting under two concurrent parked waits.)

        Both sessions are held RUNNING by a gate — the parked shape:
        the session stays alive while background work is pending —
        and the test waits on each session's own start event, the way
        the other fake-agent tests do. A fixed sleep here raced the
        second task's startup (workspace setup plus slot acquire)
        on a loaded CI runner, which is environment latency, not
        slot accounting."""
        from app.ai.claude_backend_manager import (  # noqa: PLC0415
            agent_manager,
        )

        agent_manager.set_max_concurrent(2)
        gate = asyncio.Event()
        try:
            install_fake_agent.default_scenario = FakeAgentScenario(gate=gate)
            a = await _create(admin_client, 'parked a')
            b = await _create(admin_client, 'parked b')
            # If the limiter serialized the two, the second session
            # would never start while the first is gated — the
            # wait_started timeout IS the starvation signal.
            await install_fake_agent.wait_started(a)
            await install_fake_agent.wait_started(b)
            running = {
                t for t, s in (await _states()).items() if s == 'running'
            }
            assert {a, b} <= running, (
                f'two slots, two parked tasks — both must hold their '
                f'own slot (running: {running})'
            )
        finally:
            gate.set()
            agent_manager.set_max_concurrent(2)
        states = await _wait_terminal(a, b)
        assert states[a] == 'completed' and states[b] == 'completed'
