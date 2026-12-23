"""Real-agent e2e: a background job finishes and the task completes.

A human-intent task asks for a ~20-second background job and its
output. Whatever waiting style the model picks (park with heartbeats,
short foreground polls, TaskOutput), the task must finish COMPLETED
with the job's marker in its result — never stay parked on a finished
job's tracked entry. The module owns its server with the wait cadence
and parked bound shrunk together, keeping the production ratios
(120 s -> 15 s, 1800 s -> 225 s, 600 s -> 75 s), so a leftover parked
entry would be settled by the bound long before the test budget — and
the test asserts the bound was NOT what ended it.

Runs in the real-LLM e2e pass (tests/e2e, ``e2e-test`` job), not the
no-credit mock e2e. The deterministic reproduction of the
``task_updated``-only completion shape lives in
``test_parked_work_mock.py``.
"""

from __future__ import annotations

import json
import os
import time

import httpx
import pytest

from tests.e2e.e2e_helpers import (
    create_task,
    get_messages,
    login,
    poll_task_status,
)
from tests.e2e.own_server import owned_agent_stack

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

#: Production 120s cadence / 600s hard idle / 1800s parked bound shrunk
#: together (15s / 75s / 225s). Timing only, same knobs production reads.
PARKED_ENV = {
    'VIBE_BG_WAIT_HEARTBEAT_MS': '15000',
    'VIBE_TURN_HARD_IDLE_S': '75',
    'VIBE_PARKED_WORK_MAX_S': '225',
    'AGENT_DEBUG': '1',
}

MARKER = f'PARKED-JOB-{int(time.time())}-{os.getpid()}'
TASK_TITLE = '固定后台任务'
TASK_DESC = (
    '请帮我跑一个大约 20 秒的后台任务：等待约 20 秒后打印这一行 '
    f'`{MARKER}`。等它完成后，告诉我它打印了什么。'
)


@pytest.fixture(scope='module')
def stack():
    with owned_agent_stack(env=PARKED_ENV) as server:
        yield server


def _events(msgs: list[dict], name: str) -> list[dict]:
    out = []
    for m in msgs:
        if m.get('role') != 'agent_event':
            continue
        try:
            doc = json.loads(m.get('content') or '')
        except ValueError:
            continue
        if doc.get('event') == name:
            out.append(doc)
    return out


def test_background_job_finishes_and_task_completes(stack):
    client = httpx.Client(timeout=30)
    try:
        login(client)
        task = create_task(client, TASK_TITLE, description=TASK_DESC)
        task_id = task['id']
        data = poll_task_status(
            client,
            task_id,
            {'completed'},
            fail_statuses={'failed'},
            timeout=300,
        )
        assert data['status'] == 'completed', data.get('error')
        assert MARKER in (data.get('result') or '')
        msgs = get_messages(client, task_id)
        # The parked bound is the fallback for unverifiable work; this
        # short job ends through the CLI's own records, not the bound.
        released = _events(msgs, 'open_work_released')
        assert not [e for e in released if e.get('reason') == 'park_bound'], (
            'a ~20s job must not be ended by the parked bound'
        )
        cards = [m['content'] for m in msgs if m.get('role') == 'result']
        assert cards and MARKER in cards[-1]
    finally:
        client.close()
