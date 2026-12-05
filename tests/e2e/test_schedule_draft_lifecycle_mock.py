"""E2E (mock CLI): chat-drafted schedules through queueing, restarts,
stops and mode switches — nothing ends up stuck.

Runs in the e2e-mock-cli job on a server this module owns (it restarts
it). With two agent slots (the default), every task below must reach a
state the user can act on: finished, failed with Continue / Re-run, or
waiting on a button the UI shows. In particular:

* work queued behind busy slots — a schedule fired from a draft, a new
  task, a follow-up — starts when a slot frees, and no more than two
  agents ever run at once;
* a restart fails what was running (Continue resumes it), requeues what
  was queued, and keeps every draft, its state and its schedule's job;
* stopping a turn leaves the draft savable, and the next turn is told
  what the user did with it;
* a plan left waiting for review gives its slot back (after
  ``VIBE_PLAN_REVIEW_TIMEOUT_S``, short here) and still runs on Confirm or
  re-plans on feedback, so parked plans never keep queued work waiting;
* a follow-up waiting for a slot shows as queued, not running, and one
  still queued at a restart is delivered after it;
* a schedule saved from a draft in Review mode plans, is approved, and
  fires the approved plan; switching a task between Auto and Review, or
  the default for new tasks, leaves drafting working.
"""

import json
import os
from pathlib import Path
import subprocess
import time

import httpx
import pytest

from tests.e2e import e2e_helpers
from tests.e2e.e2e_helpers import create_task, login_client
from tests.e2e.mock_cli import ECHO_TURN_MARKER
from tests.e2e.own_server import owned_agent_stack

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the lifecycle mock e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

TERMINAL_S = 180
ACTIVE = {'running', 'designing'}
DRAFT = '[[MOCK_DRAFT_SCHEDULE]] make this a weekly scheduled task'


def _slow(seconds: int) -> str:
    return f'[[MOCK_SLOW:{seconds}]] reconcile the payouts'


@pytest.fixture(scope='module')
def server(tmp_path_factory):
    with owned_agent_stack(
        tmp_path_factory,
        'schedule-draft-lifecycle',
        env={'MOCK_CLI': MOCK_CLI, 'VIBE_PLAN_REVIEW_TIMEOUT_S': '5'},
    ) as srv:
        yield srv


@pytest.fixture
def api(server):
    client = httpx.Client(timeout=60)
    login_client(client, server.base_url)
    client.patch(
        f'{server.base_url}/api/auth/me/profile',
        json={'plan_mode_default': False},
    ).raise_for_status()
    client.put(
        f'{server.base_url}/api/settings', json={'max_agent_concurrency': 2}
    ).raise_for_status()
    yield client
    # Leave nothing running for the next test.
    for t in client.get(f'{server.base_url}/api/tasks').json():
        if t['status'] in ACTIVE | {'queued', 'pending', 'planned'}:
            client.post(f'{server.base_url}/api/tasks/{t["id"]}/agent/stop')
    client.close()


def _until(fn, what: str, timeout: float = TERMINAL_S):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if value := fn():
            return value
        time.sleep(0.5)
    raise AssertionError(f'timed out waiting for {what}')


def _task(client, base, task_id) -> dict:
    return client.get(f'{base}/api/tasks/{task_id}').json()


def _status(client, base, task_id) -> str:
    return _task(client, base, task_id)['status']


def _in(client, base, task_id, statuses, what=None) -> dict:
    return _until(
        lambda: (t := _task(client, base, task_id))['status'] in statuses and t,
        what or f'{task_id[:8]} to be {statuses}',
    )


def _new(client, text, **kw) -> str:
    return create_task(
        client,
        text[:40],
        description=text,
        profile_id=e2e_helpers.DEFAULT_PROFILE_ID,
        **kw,
    )['id']


def _say(client, base, task_id, text) -> None:
    r = client.post(
        f'{base}/api/tasks/{task_id}/messages', json={'content': text}
    )
    assert r.status_code == 200, r.text


def _drafts(client, base, task_id) -> list[dict]:
    msgs = client.get(f'{base}/api/tasks/{task_id}/messages').json()
    return [
        json.loads(m['content']) for m in msgs if m['role'] == 'schedule_draft'
    ]


def _drafted_task(client, base) -> tuple[str, dict]:
    """A finished chat whose last turn drafted a schedule."""
    task_id = _new(client, 'Export last week sales and total them by SKU.')
    _in(client, base, task_id, {'completed'})
    _say(client, base, task_id, DRAFT)
    draft = _until(
        lambda: (d := _drafts(client, base, task_id)) and d[-1],
        'a draft',
    )
    _in(client, base, task_id, {'completed'})
    return task_id, draft


def _save(client, base, task_id, draft, **extra) -> dict:
    r = client.post(
        f'{base}/api/schedules',
        json={
            'title': draft['title'],
            'description': draft['prompt'],
            'schedule_type': 'weekly',
            'schedule_day': 1,
            'schedule_time': '09:00',
            'draft': {'task_id': task_id, 'draft_id': draft['draft_id']},
            **extra,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def _agents(server) -> int:
    """Agent CLI processes this server runs right now — the slot count.

    Not the task rows: a row reads RUNNING until its finish is written,
    a moment after its agent exited and gave the slot to the next one.
    """
    pid = int(Path(f'.pids_{server.port}').read_text().split()[0])
    rows = subprocess.run(
        ['ps', '-A', '-o', 'pid=,ppid=,command='],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    parent, command = {}, {}
    for row in rows:
        parts = row.split(None, 2)
        if len(parts) == 3:
            p, pp, cmd = parts
            parent[int(p)], command[int(p)] = int(pp), cmd

    def ours(p: int) -> bool:
        while p > 1:
            if p == pid:
                return True
            p = parent.get(p, 1)
        return False

    return sum(
        'mock_cli.py' in cmd and '--mode=' in cmd and ours(p)
        for p, cmd in command.items()
    )


def _fired_task(client, base, schedule_id) -> dict:
    return _until(
        lambda: (
            (
                ts := client.get(
                    f'{base}/api/schedules/{schedule_id}/tasks'
                ).json()
            )
            and ts[0]
        ),
        'the fired task',
    )


def test_queued_work_starts_when_a_slot_frees(server, api):
    base = server.base_url
    task_id, draft = _drafted_task(api, base)
    sched = _save(api, base, task_id, draft)

    busy = [_new(api, _slow(15)) for _ in range(2)]
    for t in busy:
        _in(api, base, t, {'running'})

    # Three kinds of work arrive while both slots are taken.
    r = api.post(f'{base}/api/schedules/{sched["id"]}/trigger')
    assert r.status_code == 200, r.text
    fired = _fired_task(api, base, sched['id'])['id']
    fresh = _new(api, 'Summarise the returns.')
    _say(api, base, task_id, f'{ECHO_TURN_MARKER} and the refunds too')
    waiting = [fired, fresh, task_id]

    peak = 0
    deadline = time.time() + 6
    while time.time() < deadline:
        peak = max(peak, _agents(server))
        for t in waiting:
            assert _status(api, base, t) not in ACTIVE, (
                'started while both slots were busy'
            )
        time.sleep(0.5)
    assert peak == 2, f'{peak} agents while both slots were busy'

    deadline = time.time() + TERMINAL_S
    while not all(_status(api, base, t) == 'completed' for t in busy + waiting):
        assert time.time() < deadline, 'queued work never finished'
        peak = max(peak, _agents(server))
        time.sleep(0.5)
    assert peak <= 2, f'{peak} agents ran at once'


def test_stopping_a_busy_task_frees_its_slot(server, api):
    base = server.base_url
    busy = [_new(api, _slow(60)) for _ in range(2)]
    for t in busy:
        _in(api, base, t, {'running'})
    queued = _new(api, 'Check the stock levels.')
    time.sleep(3)
    assert _status(api, base, queued) not in ACTIVE
    api.post(f'{base}/api/tasks/{busy[0]}/agent/stop').raise_for_status()
    stopped = _in(api, base, busy[0], {'failed'})
    assert stopped['error_category'] == 'stopped_by_user'
    _in(api, base, queued, {'completed'})


def test_a_restart_recovers_every_state(server, api):
    base = server.base_url
    open_task, open_draft = _drafted_task(api, base)
    closed_task, closed_draft = _drafted_task(api, base)
    api.post(
        f'{base}/api/tasks/{closed_task}/schedule-draft/'
        f'{closed_draft["draft_id"]}/dismiss'
    ).raise_for_status()
    saved_task, saved_draft = _drafted_task(api, base)
    sched = _save(api, base, saved_task, saved_draft)

    running = [_new(api, _slow(120)) for _ in range(2)]
    for t in running:
        _in(api, base, t, {'running'})
    queued = _new(api, 'Summarise the reviews.')
    # A follow-up waiting for a slot: queued, carrying its message.
    _say(api, base, open_task, f'{ECHO_TURN_MARKER} add the refunds')
    time.sleep(2)
    assert _status(api, base, queued) in {'pending', 'queued'}
    assert _status(api, base, open_task) == 'queued'

    server.start()  # restart

    # What was running failed, and says why; what was queued runs.
    for t in running:
        failed = _in(api, base, t, {'failed'})
        assert failed['error_category'] == 'server_restart'
    _in(api, base, queued, {'completed'})
    # The queued follow-up's message is delivered after the restart.
    _until(
        lambda: _status(api, base, open_task) == 'completed'
        and 'add the refunds' in (_task(api, base, open_task)['result'] or ''),
        'the queued follow-up',
    )
    # Continue resumes a task the restart cut.
    _say(api, base, running[0], f'{ECHO_TURN_MARKER} please carry on')
    _until(
        lambda: (
            _status(api, base, running[0]) == 'completed'
            and ECHO_TURN_MARKER
            in (_task(api, base, running[0])['result'] or '')
        ),
        'the resumed task',
    )

    # Drafts kept their state; the open one still saves.
    assert _drafts(api, base, open_task)[-1]['status'] == 'open'
    _save(api, base, open_task, open_draft)
    assert _drafts(api, base, closed_task)[-1]['status'] == 'dismissed'
    # The agent still hears the cancel it had not been told of.
    _say(api, base, closed_task, f'{ECHO_TURN_MARKER} never mind')
    result = _until(
        lambda: (
            (t := _task(api, base, closed_task))['status'] == 'completed'
            and ECHO_TURN_MARKER in (t['result'] or '')
            and t['result']
        ),
        'the follow-up',
    )
    assert 'without saving it' in result
    # The saved schedule's job came back with the server.
    assert api.get(f'{base}/api/schedules/{sched["id"]}').json()['next_run']


def test_stop_mid_turn_then_continue(server, api):
    base = server.base_url
    task_id, draft = _drafted_task(api, base)
    _say(api, base, task_id, _slow(60))
    _in(api, base, task_id, {'running'})
    api.post(f'{base}/api/tasks/{task_id}/agent/stop').raise_for_status()
    _in(api, base, task_id, {'failed'})
    # The draft is untouched by the stop, and still saves.
    assert _drafts(api, base, task_id)[-1]['status'] == 'open'
    _save(api, base, task_id, draft)
    # Continue: the turn starts with what the user did meanwhile.
    _say(api, base, task_id, f'{ECHO_TURN_MARKER} go on')
    result = _until(
        lambda: (
            (t := _task(api, base, task_id))['status'] == 'completed'
            and ECHO_TURN_MARKER in (t['result'] or '')
            and t['result']
        ),
        'the continued turn',
    )
    assert 'saved your schedule draft' in result


def test_plans_waiting_for_review_do_not_hold_the_queue(server, api):
    base = server.base_url
    parked = [
        _new(api, 'Plan a price review.', plan_mode=True) for _ in range(2)
    ]
    for t in parked:
        _in(api, base, t, {'planned'})
    # Both slots would be gone if a plan waiting for review kept one.
    other = _new(api, 'Check the stock levels.')
    _in(api, base, other, {'completed'})
    task_id, _ = _drafted_task(api, base)
    assert _status(api, base, task_id) == 'completed'
    for t in parked:
        assert _status(api, base, t) == 'planned'
    # Feedback re-plans; Confirm then runs it.
    _say(api, base, parked[1], 'Also cover the bundles.')
    _until(
        lambda: _status(api, base, parked[1]) == 'planned'
        and api.get(f'{base}/api/tasks/{parked[1]}/messages').json()[-1]['role']
        != 'user',
        'a revised plan',
    )
    for t in parked:
        api.post(f'{base}/api/tasks/{t}/execute-plan').raise_for_status()
    for t in parked:
        _in(api, base, t, {'completed'})


def test_a_review_mode_schedule_from_a_draft_fires_its_approved_plan(
    server, api
):
    base = server.base_url
    task_id, draft = _drafted_task(api, base)
    sched = _save(api, base, task_id, draft, plan_mode=True)
    assert sched['plan_status'] == 'planning'
    proposed = _until(
        lambda: (
            (s := api.get(f'{base}/api/schedules/{sched["id"]}').json())[
                'plan_status'
            ]
            == 'pending_approval'
            and s
        ),
        'a proposed plan',
    )
    r = api.post(
        f'{base}/api/schedules/{sched["id"]}/plan/approve',
        json={'plan_version': proposed['plan_version']},
    )
    assert r.status_code == 200, r.text
    assert r.json()['plan_status'] == 'ready'
    api.post(f'{base}/api/schedules/{sched["id"]}/trigger').raise_for_status()
    fired = _fired_task(api, base, sched['id'])
    _in(api, base, fired['id'], {'completed'})


def test_switching_modes_leaves_drafting_working(server, api):
    base = server.base_url
    task_id = _new(api, 'Export last week sales and total them by SKU.')
    _in(api, base, task_id, {'completed'})
    # This task to Review, then ask for a schedule.
    api.patch(
        f'{base}/api/tasks/{task_id}/review-plan', json={'plan_mode': True}
    ).raise_for_status()
    _say(api, base, task_id, DRAFT)
    _until(lambda: _drafts(api, base, task_id), 'a draft in Review mode')
    done = _in(api, base, task_id, {'completed', 'planned'})
    if done['status'] == 'planned':  # a plan to confirm: the button shows
        api.post(f'{base}/api/tasks/{task_id}/execute-plan').raise_for_status()
        _in(api, base, task_id, {'completed'})
    # Back to Auto, and the next turn runs.
    api.patch(
        f'{base}/api/tasks/{task_id}/review-plan', json={'plan_mode': False}
    ).raise_for_status()
    _say(api, base, task_id, f'{ECHO_TURN_MARKER} thanks')
    _until(
        lambda: (
            _status(api, base, task_id) == 'completed'
            and ECHO_TURN_MARKER in (_task(api, base, task_id)['result'] or '')
        ),
        'the Auto turn',
    )

    # The default for new tasks set to Review: drafting still ends.
    api.patch(
        f'{base}/api/auth/me/profile', json={'plan_mode_default': True}
    ).raise_for_status()
    try:
        fresh = create_task(
            api,
            'Weekly sales by SKU',
            description=DRAFT,
            profile_id=e2e_helpers.DEFAULT_PROFILE_ID,
        )
        assert fresh['plan_mode'] is True
        _until(lambda: _drafts(api, base, fresh['id']), 'a draft')
        t = _in(api, base, fresh['id'], {'completed', 'planned'})
        if t['status'] == 'planned':
            api.post(
                f'{base}/api/tasks/{fresh["id"]}/execute-plan'
            ).raise_for_status()
            _in(api, base, fresh['id'], {'completed'})
    finally:
        api.patch(
            f'{base}/api/auth/me/profile', json={'plan_mode_default': False}
        )
