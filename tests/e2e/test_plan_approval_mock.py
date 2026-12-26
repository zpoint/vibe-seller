"""The Run button and a restart never execute an unapproved plan (mock CLI).

A plan waits for review on a real server: stopping it and pressing Run
plans again, and a restart leaves it waiting. A plan its schedule
approved still runs.
"""

import os
import time

import httpx
import pytest

from tests.e2e.e2e_helpers import login_client, run_tag
from tests.e2e.own_server import owned_agent_stack

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the plan-approval e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]


@pytest.fixture(scope='module')
def server():
    with owned_agent_stack(
        env={'MOCK_CLI': MOCK_CLI}, auto_answer=False
    ) as owned:
        yield owned


@pytest.fixture
def api(server):
    with httpx.Client(base_url=server.base_url, timeout=30) as client:
        login_client(client, server.base_url)
        yield client


def _until(read, done, timeout=60.0):
    end = time.time() + timeout
    while time.time() < end:
        value = read()
        if done(value):
            return value
        time.sleep(0.5)
    raise AssertionError(f'never reached the expected state; last: {value}')


def _task(api, task_id):
    return api.get(f'/api/tasks/{task_id}').json()


def _wait_status(api, task_id, *statuses):
    return _until(
        lambda: _task(api, task_id), lambda t: t['status'] in statuses
    )


def _post(api, path, **kwargs):
    r = api.post(path, **kwargs)
    assert r.status_code in (200, 201), r.text
    return r.json()


def _plan_task(api, title, **fields):
    body = {'title': title, 'description': title, 'plan_mode': True, **fields}
    return _post(api, '/api/tasks', json=body)['id']


def test_run_on_a_stopped_unreviewed_task_plans_again(api):
    store = _post(api, '/api/stores', json={'name': f'Plan {run_tag()}'})
    task_id = _plan_task(
        api, f'ship ORD-1001 {run_tag()}', store_id=store['id']
    )
    _wait_status(api, task_id, 'planned')
    _post(api, f'/api/tasks/{task_id}/agent/stop')
    _wait_status(api, task_id, 'failed')

    _post(api, f'/api/tasks/{task_id}/start')

    task = _wait_status(api, task_id, 'planned', 'completed')
    assert task['status'] == 'planned', task['result']
    assert not task['started_at'] and not task.get('plan_approved_at')
    # A plan waiting for review holds an agent slot.
    _post(api, f'/api/tasks/{task_id}/agent/stop')


def _approved_schedule(api):
    title = f'weekly shipping {run_tag()}'
    schedule_id = _post(
        api,
        '/api/schedules',
        json={
            'title': title,
            'description': title,
            'phase_mode': 'single',
            'schedule_type': 'weekly',
            'schedule_day': 1,
            'plan_mode': True,
        },
    )['id']
    pending = _until(
        lambda: api.get(f'/api/schedules/{schedule_id}').json(),
        lambda s: s['plan_status'] == 'pending_approval',
    )
    _post(
        api,
        f'/api/schedules/{schedule_id}/plan/approve',
        json={'plan_version': pending['plan_version']},
    )
    return schedule_id


def _fire(api, schedule_id):
    """Trigger the schedule; the id of the task it created."""
    _post(api, f'/api/schedules/{schedule_id}/trigger')
    fires = _until(
        lambda: [
            t
            for t in api.get('/api/tasks').json()
            if t['schedule_id'] == schedule_id and not t['is_plan_only']
        ],
        bool,
    )
    return fires[0]['id']


def _set_slots(api, slots):
    r = api.put('/api/settings', json={'max_agent_concurrency': slots})
    assert r.status_code == 200, r.text


def test_a_restart_keeps_a_revised_plan_waiting(server, api):
    schedule_id = _approved_schedule(api)
    _set_slots(api, 1)
    try:
        # A plan waiting for review holds the only slot, so the fire
        # waits its turn, and the user can still ask it for changes.
        blocker = _plan_task(api, f'ship ORD-1002 {run_tag()}')
        _wait_status(api, blocker, 'planned')
        task_id = _fire(api, schedule_id)
        assert _task(api, task_id)['status'] == 'planned'
        _post(
            api,
            f'/api/tasks/{task_id}/messages',
            json={'content': 'skip step two'},
        )
        _post(api, f'/api/tasks/{blocker}/agent/stop')
        task = _wait_status(api, task_id, 'planned', 'completed', 'failed')
        assert task['status'] == 'planned', task['error']
        assert not task.get('plan_approved_at')
    finally:
        _set_slots(api, 4)

    server.start()

    with httpx.Client(base_url=server.base_url, timeout=30) as after:
        login_client(after, server.base_url)
        # Long enough for the recovered queue to have run the plan.
        time.sleep(8)
        task = _task(after, task_id)
        assert task['status'] == 'planned', task['result']
        assert not task['started_at']


def test_run_on_a_stopped_fire_executes_the_approved_plan(api):
    schedule_id = _approved_schedule(api)
    _set_slots(api, 1)
    try:
        blocker = _plan_task(api, f'ship ORD-1003 {run_tag()}')
        _wait_status(api, blocker, 'planned')
        task_id = _fire(api, schedule_id)
        _post(api, f'/api/tasks/{task_id}/agent/stop')
        _wait_status(api, task_id, 'failed')
        _post(api, f'/api/tasks/{blocker}/agent/stop')

        _post(api, f'/api/tasks/{task_id}/start')

        task = _wait_status(api, task_id, 'completed', 'planned')
        assert task['status'] == 'completed', task['plan']
    finally:
        _set_slots(api, 4)
