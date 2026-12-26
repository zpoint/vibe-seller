"""Parked background-work e2e against the mock CLI — deterministic.

Reproduces the production stuck loop and its two escapes end to end
through the real server, AgentSession stream loop, DB and API:

- ``[[MOCK_BG_PARK_RELEASE]]``: a background shell launches, the turn
  parks on its tracked entry, the parked heartbeat wakes the agent, and
  the job's ONLY completion record is ``system/task_updated``
  ``completed`` (no ``task_notification`` — the shape CLI 2.1.196 emits
  when the job ends while a foreground call is in flight). The entry
  must release and the task must complete with the continuation result.
- ``[[MOCK_BG_PARK_BOUND]]``: no completion record ever arrives; the
  server's shortened parked bound must release the unverifiable entry
  and settle the held result as a success.
- ``[[MOCK_BG_PARK_USER]]``: a user message posted while parked still
  reaches the agent, and the task completes once the job ends.

This module owns its server (dedicated port + home) so the parked
heartbeat cadence and the parked bound are shrunk for the run without
touching the other mock tests' 120 s default.
"""

import json
import os
import time

import httpx
import pytest

from tests.e2e.e2e_helpers import login_client
from tests.e2e.own_server import owned_agent_stack

pytestmark = [pytest.mark.e2e]

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the parked-work mock e2e needs the mock CLI',
        allow_module_level=True,
    )

#: Parked timing shrunk together for the module's owned server: one
#: heartbeat second, a 4 s parked bound, short linger — ratios of the
#: production knobs (120 s cadence / 1800 s bound), timing only.
PARKED_ENV = {
    'MOCK_CLI': MOCK_CLI,
    'VIBE_BG_WAIT_HEARTBEAT_MS': '1000',
    'VIBE_PARKED_WORK_MAX_S': '4',
    'VIBE_TURN_LINGER_S': '2',
    'VIBE_TURN_LINGER_QUIET_S': '1',
    'MOCK_BG_BOUND_WAIT_S': '7',
    'AGENT_DEBUG': '1',
}

TASK_TIMEOUT_S = 45


@pytest.fixture(scope='module')
def parked_server():
    with owned_agent_stack(env=PARKED_ENV, auto_answer=False) as server:
        yield server


#: The looping-agent cases wait through SEVERAL parks, and the park
#: bound counts the whole wait episode from the first park. On the 4 s
#: bound above, the bound raced the second check-in (observed in CI:
#: released 1 s after the second park, before its heartbeat). These
#: cases keep the production ratio instead (1800 s bound / 120 s
#: cadence = 15 cadences), so the bound can never end the wait the
#: script is driving; the bound itself is pinned by the 4 s case.
LOOP_ENV = {**PARKED_ENV, 'VIBE_PARKED_WORK_MAX_S': '15'}


@pytest.fixture(scope='module')
def loop_server():
    with owned_agent_stack(env=LOOP_ENV, auto_answer=False) as server:
        yield server


def _client(server):
    client = httpx.Client(timeout=30)
    login_client(client, server.base_url)
    return client


@pytest.fixture
def api(parked_server):
    client = _client(parked_server)
    yield client
    client.close()


@pytest.fixture
def loop_api(loop_server):
    client = _client(loop_server)
    yield client
    client.close()


def _create(api: httpx.Client, base: str, marker: str, title: str) -> str:
    r = api.post(
        f'{base}/api/tasks',
        json={'title': title, 'description': f'{marker} {title}'},
    )
    r.raise_for_status()
    return r.json()['id']


def _messages(api: httpx.Client, base: str, task_id: str) -> list[dict]:
    r = api.get(f'{base}/api/tasks/{task_id}/messages')
    r.raise_for_status()
    return r.json()


def _wait(api, base, task_id, pred, timeout=TASK_TIMEOUT_S):
    deadline = time.time() + timeout
    while time.time() < deadline:
        task = api.get(f'{base}/api/tasks/{task_id}').json()
        if pred(task):
            return task
        time.sleep(0.25)
    raise AssertionError(f'task {task_id[:8]} never reached the condition')


def _stop_log(server) -> list[str]:
    """Task ids the mock recorded stopping on a ``stop_task`` request."""
    path = server.home / 'mock-stop-log'
    if not path.exists():
        return []
    return path.read_text(encoding='utf-8').split()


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


def test_task_updated_only_completion_releases_and_completes(
    parked_server, api
):
    base = parked_server.base_url
    task_id = _create(
        api,
        base,
        '[[MOCK_BG_PARK_RELEASE]]',
        'parked release via task_updated',
    )
    task = _wait(
        api,
        base,
        task_id,
        lambda t: t['status'] in {'completed', 'failed'},
    )
    assert task['status'] == 'completed', task.get('error')
    assert 'background job finished: MOCK_BG_DONE' in (task['result'] or '')

    msgs = _messages(api, base, task_id)
    # The turn really parked and the parked heartbeat woke the agent.
    assert _events(msgs, 'open_work_parked')
    assert _events(msgs, 'parked_heartbeat')
    cards = [m['content'] for m in msgs if m.get('role') == 'result']
    assert len(cards) == 1
    assert 'background job finished: MOCK_BG_DONE' in cards[0]


def test_parked_bound_releases_and_settles_held_result(parked_server, api):
    base = parked_server.base_url
    task_id = _create(
        api,
        base,
        '[[MOCK_BG_PARK_BOUND]]',
        'parked bound releases unverified work',
    )
    task = _wait(
        api,
        base,
        task_id,
        lambda t: t['status'] in {'completed', 'failed'},
    )
    assert task['status'] == 'completed', task.get('error')
    assert 'parked: background job still running' in (task['result'] or '')
    assert not task.get('error')

    msgs = _messages(api, base, task_id)
    released = _events(msgs, 'open_work_released')
    assert released and released[0]['reason'] == 'park_bound'
    cards = [m['content'] for m in msgs if m.get('role') == 'result']
    assert cards == ['parked: background job still running']


def test_a_listed_background_shell_is_stopped_at_the_bound(parked_server, api):
    """A shell the CLI's live list still names at the bound (the real
    CLI's shape for ``run_in_background``) is stopped with a
    ``stop_task`` request before stdin closes, and the run says it did
    not finish."""
    task, msgs = _run_to_end(
        api,
        parked_server.base_url,
        '[[MOCK_BG_PARK_BOUND_LISTED]]',
        'parked bound stops a listed shell',
    )
    assert task['status'] == 'completed', task.get('error')
    result = task['result'] or ''
    assert 'Not finished' in result
    assert 'Mock background job' in result
    cards = [m['content'] for m in msgs if m.get('role') == 'result']
    assert len(cards) == 1 and 'Ended with open work' in cards[0]
    assert 'mockbg1' in _stop_log(parked_server)


def test_user_message_during_park_is_delivered(parked_server, api):
    base = parked_server.base_url
    task_id = _create(
        api,
        base,
        '[[MOCK_BG_PARK_USER]]',
        'user message during park',
    )
    _wait(
        api,
        base,
        task_id,
        lambda t: bool(
            _events(_messages(api, base, task_id), 'open_work_parked')
        ),
    )
    r = api.post(
        f'{base}/api/tasks/{task_id}/messages',
        json={'content': 'PING-USER: one question while you wait'},
    )
    assert r.status_code == 200, r.text
    task = _wait(
        api,
        base,
        task_id,
        lambda t: t['status'] in {'completed', 'failed'},
    )
    assert task['status'] == 'completed', task.get('error')
    assert 'PING-USER' in (task['result'] or '')
    assert 'user note: PING-USER' in (task['result'] or '')


def test_a_monitor_watch_holds_the_run_until_it_reports(loop_server, loop_api):
    """A Monitor watcher is background work: the run stays open past the
    linger, and its event is delivered."""
    task, msgs = _run_to_end(
        loop_api,
        loop_server.base_url,
        '[[MOCK_MONITOR_EVENT]]',
        'monitor watch reports',
    )
    assert task['status'] == 'completed', task.get('error')
    assert 'MONITOR_SAW_REPLY' in (task['result'] or '')
    assert 'Not finished' not in task['result']
    assert _events(msgs, 'open_work_parked')


def test_a_watch_that_outlives_the_run_is_reported_unfinished(
    parked_server, api
):
    """Still watching at the parked bound: the run ends (stopping the
    watcher) and says so, on the result and on its card."""
    task, msgs = _run_to_end(
        api,
        parked_server.base_url,
        '[[MOCK_MONITOR_OUTLIVES]]',
        'monitor watch outlives the run',
    )
    assert task['status'] == 'completed', task.get('error')
    result = task['result'] or ''
    assert 'Not finished' in result
    assert 'Watch the mock case for a reply' in result
    released = _events(msgs, 'open_work_released')
    assert released and released[0]['reason'] == 'park_bound'
    cards = [m['content'] for m in msgs if m.get('role') == 'result']
    assert len(cards) == 1 and 'Ended with open work' in cards[0]
    assert 'mockmon1' in _stop_log(parked_server)


def _run_to_end(api, base, marker, title) -> tuple[dict, list[dict]]:
    task_id = _create(api, base, marker, title)
    task = _wait(
        api,
        base,
        task_id,
        lambda t: t['status'] in {'completed', 'failed'},
    )
    return task, _messages(api, base, task_id)


def test_looping_agent_is_parked_not_killed(loop_server, loop_api):
    """A looping agent with a background job running: the breaker ends
    the turn and parks it on the job instead of killing the session
    (which took a healthy job down with it, seen live on
    glm-5.3-flash). The check-in wakes it; the task completes.
    """
    task, msgs = _run_to_end(
        loop_api,
        loop_server.base_url,
        '[[MOCK_BG_LOOP_PARK]]',
        'looping agent parks on its job',
    )
    assert task['status'] == 'completed', task.get('error')
    # One teaching, one park.
    assert 'parks: 1, wakes: 1, refusals: 2' in (task['result'] or '')
    assert _events(msgs, 'open_work_parked')
    assert _events(msgs, 'parked_heartbeat')
    cards = [m['content'] for m in msgs if m.get('role') == 'result']
    assert len(cards) == 1 and 'looped, parks: 1' in cards[0]


def test_a_resumed_loop_is_parked_again_and_succeeds(loop_server, loop_api):
    """Woken from the park, the agent loops again: it is parked again
    (never killed) while the job runs, wakes again, and delivers on the
    job's completion record."""
    task, msgs = _run_to_end(
        loop_api,
        loop_server.base_url,
        '[[MOCK_BG_LOOP_PARK_TWICE]]',
        'looping agent parks twice',
    )
    assert task['status'] == 'completed', task.get('error')
    result = task['result'] or ''
    assert 'parks: 2, wakes: 2, refusals: 3, again: 1' in result
    # Delivered on the job's completion record, not settled by the bound.
    assert not _events(msgs, 'open_work_released')
    assert len(_events(msgs, 'open_work_parked')) >= 2
    assert len(_events(msgs, 'parked_heartbeat')) >= 2


def test_a_loop_with_no_background_work_is_still_killed(loop_server, loop_api):
    """Nothing pending: the first firing kills, exactly as before."""
    task, _ = _run_to_end(
        loop_api,
        loop_server.base_url,
        '[[MOCK_LOOP_NO_WORK]]',
        'loop with nothing running',
    )
    assert task['status'] == 'failed'
    assert task.get('error_category') == 'agent_loop', task
