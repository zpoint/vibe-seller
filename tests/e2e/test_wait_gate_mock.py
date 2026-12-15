"""The wait-condition submission gate, over the real Stop roundtrip.

Scenario b of the gate's matrix, driven the only way a mock can drive
it: the mock CLI submits a result whose trailing wait-condition is
unreadable through the REAL in-task tool, takes the gate's one
refusal, then submits the fenced block the refusal points at — and
the task parks in WAITING with the wait parsed. Deterministic, no
credits; the mock server is the one the e2e-mock-cli job runs.
"""

import logging
import os

import httpx
import pytest

from tests.e2e.e2e_helpers import create_store, create_task, login_client
from tests.e2e.own_server import owned_agent_stack

logger = logging.getLogger(__name__)

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the wait-gate mock e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]


@pytest.fixture(scope='module')
def stack():
    with owned_agent_stack(
        env={'MOCK_CLI': MOCK_CLI, 'AGENT_DEBUG': '1'},
        auto_answer=False,
    ) as server:
        yield server


@pytest.fixture
def api(stack):
    client = httpx.Client(timeout=30)
    login_client(client, stack.base_url)
    yield client
    client.close()


def test_a_broken_wait_is_refused_once_then_the_fixed_one_parks(api, stack):
    store = create_store(api, 'wait-gate')
    task = create_task(
        api,
        'Wait for my reply',
        store_id=store['id'],
        description=(
            'Check our orders and hold for my reply. [[MOCK_WAIT_GATE]]'
        ),
    )
    done = h_poll(api, stack.base_url, task['id'])
    # The broken submission was refused (the gate's one round), the
    # fixed one was accepted: the run ends parked, not completed.
    assert done['status'] == 'waiting', done.get('error')
    assert done.get('wait_condition'), done
    assert 'reason' in done['wait_condition'], done['wait_condition']
    # The accepted result itself carries both rounds' evidence: the
    # refusal's wording (the mock prefixed it) and the fenced block.
    result = done.get('result') or ''
    assert 'Refused once' in result, result
    assert "can't read" in result, result
    # The refusal left no caveat on the row — the wait was honoured.
    assert not done.get('review_gaps'), done.get('review_gaps')


def h_poll(client, base_url, task_id, timeout=240.0):
    import time

    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f'{base_url}/api/tasks/{task_id}')
        r.raise_for_status()
        data = r.json()
        if data['status'] in {'waiting', 'completed', 'failed'}:
            import json

            if data.get('wait_condition'):
                data['wait_condition'] = json.loads(data['wait_condition'])
            return data
        time.sleep(1)
    raise AssertionError('task never settled')
