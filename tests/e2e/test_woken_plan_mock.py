"""A reply to a task still planning gets a plan, not an execution (mock CLI).

A plan-mode task, or a schedule's planner, asks a question nobody
answers in time and parks. The reply wakes it through a real server:
the turn it starts must still be in plan mode, so what comes out is a
plan waiting for review.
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
        'MOCK_CLI not set — the woken-plan e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

MARKER = '[[MOCK_ASK_WHILE_PLANNING]]'
ACTED = 'Acted without a reviewed plan.'


@pytest.fixture(scope='module')
def server():
    with owned_agent_stack(
        env={'MOCK_CLI': MOCK_CLI, 'VIBE_QUESTION_ANSWER_TIMEOUT_S': '2'},
        auto_answer=False,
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


def _parked(api, task_id):
    return _until(
        lambda: _task(api, task_id), lambda t: t['status'] == 'waiting'
    )


def _reply(api, task_id, how):
    if how == 'message':
        r = api.post(
            f'/api/tasks/{task_id}/messages', json={'content': 'Express'}
        )
    else:
        pending = api.get(f'/api/tasks/{task_id}/questions/pending').json()
        r = api.post(
            f'/api/tasks/{task_id}/questions/answer',
            json={
                'request_id': pending['request_id'],
                'answers': {'Which shipping option?': 'Express'},
            },
        )
    assert r.status_code == 200, r.text


@pytest.mark.parametrize('how', ['message', 'answer'])
def test_reply_to_a_planning_task_waits_for_review(api, how):
    title = f'{MARKER} ship ORD-1001 {run_tag()}'
    r = api.post(
        '/api/tasks',
        json={'title': title, 'description': title, 'plan_mode': True},
    )
    assert r.status_code in (200, 201), r.text
    task_id = r.json()['id']
    _parked(api, task_id)

    _reply(api, task_id, how)

    task = _until(
        lambda: _task(api, task_id),
        lambda t: t['status'] in ('planned', 'completed', 'failed'),
    )
    assert task['status'] == 'planned', (task['result'], task['error'])
    assert task['plan'] and not task['started_at']
    assert ACTED not in (task['result'] or '')


def test_reply_to_a_parked_planner_proposes_its_plan(api):
    title = f'{MARKER} weekly shipping {run_tag()}'
    r = api.post(
        '/api/schedules',
        json={
            'title': title,
            'description': title,
            'schedule_type': 'weekly',
            'schedule_day': 1,
            'plan_mode': True,
        },
    )
    assert r.status_code == 201, r.text
    schedule_id = r.json()['id']

    def schedule():
        return api.get(f'/api/schedules/{schedule_id}').json()

    task_id = _until(schedule, lambda s: s.get('current_planning_task_id'))[
        'current_planning_task_id'
    ]
    _parked(api, task_id)

    _reply(api, task_id, 'message')

    proposed = _until(schedule, lambda s: s['plan_status'] != 'planning')
    assert proposed['plan_status'] == 'pending_approval', proposed
    assert proposed['proposed_plan']
    assert ACTED not in (_task(api, task_id)['result'] or '')
