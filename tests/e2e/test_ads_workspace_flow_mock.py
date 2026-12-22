"""E2E (mock CLI): the ads workspace end to end, with no model.

A scripted agent (``tests/e2e/mock_cli.py``, ``[[MOCK_ADS_WORKSPACE]]``)
works against the real server and the ads stand-in
(``tests/e2e/fake_ads_service.py``):

* a review opens a workspace; its card sits in the conversation under
  the reply; 执行 on the workspace page returns to the task, the
  service's go-ahead is posted once, and the plan is carried out;
* the ads workspace's schedule: a fire with nothing due starts no task;
  a plan nobody returned to gets one task, shown as started by the ads
  workspace;
* the workspace turned off: the schedule is disabled (still listed),
  its live task is stopped, and it is enabled again when the workspace
  comes back;
* one task per approved plan: the person's own task asked to apply the
  approved changes holds the plan while the schedule fires (no task is
  started), a task the schedule started that loses the plan to it stops
  with the service's words and applies nothing, and a run the person
  closed the page on goes on alone.
"""

from __future__ import annotations

import os
import time

import httpx
import pytest

from tests.e2e import e2e_helpers, fake_ads_service
from tests.e2e.e2e_helpers import (
    create_store,
    create_task,
    login_client,
    poll_task_status,
)
from tests.e2e.own_server import owned_agent_stack, pick_free_port

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the ads workspace e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

SCHEDULE = '_ads_plans'
#: The person's own request to a new task of theirs (path C).
OWN_REQUEST = '请现在执行我在广告工作台批准的广告调整。'
REVIEW = '[[MOCK_ADS_WORKSPACE]] 看看上周沙特站的广告，列出建议调整，让我审阅。'


@pytest.fixture(scope='module')
def stack():
    service = fake_ads_service.serve(port=pick_free_port())
    try:
        with owned_agent_stack(
            env={
                'MOCK_CLI': MOCK_CLI,
                'VIBE_ADS_SERVICE_URL': fake_ads_service.url_of(service),
                'VIBE_SKIP_FRONTEND_BUILD': '1',
            },
        ) as srv:
            yield srv, service
    finally:
        service.shutdown()
        service.server_close()


@pytest.fixture
def api(stack):
    srv, _service = stack
    client = httpx.Client(timeout=120, trust_env=False)
    login_client(client, srv.base_url)
    yield client
    client.close()


def _base(stack) -> str:
    return stack[0].base_url


def _sync(api, base: str) -> None:
    api.post(f'{base}/api/ads/stores/sync').raise_for_status()


@pytest.fixture
def store(api, stack):
    """An authorized store, so the stand-in shows the workspace."""
    service = stack[1]
    found = create_store(
        api,
        f'shop{fake_ads_service.AUTHORIZED_MARK}{int(time.time() * 1000)}',
    )
    service.workspace_gated = False
    _sync(api, _base(stack))
    return found


def _done(api, task_id: str) -> dict:
    task = poll_task_status(api, task_id, {'completed', 'failed'})
    assert task['status'] == 'completed', task
    return task


def _reviewed(api, stack, store) -> tuple[str, str]:
    """A review task that opened its workspace; (task id, workspace)."""
    task = create_task(
        api, '复盘上周沙特站广告', store_id=store['id'], description=REVIEW
    )
    _done(api, task['id'])
    base = _base(stack)
    cards = api.get(
        f'{base}/api/tasks/{task["id"]}/ads-workspaces?lang=zh'
    ).json()['workspaces']
    assert len(cards) == 1, cards
    return task['id'], cards[0]['workspace_id']


def _press_execute(api, stack, task_id: str, ws_id: str) -> str:
    """The person's 执行 on the workspace page: the return token."""
    base, service = _base(stack), stack[1]
    url = api.post(
        f'{base}/api/tasks/{task_id}/ads-workspaces/{ws_id}/link',
        json={'origin_task_url': f'{base}/tasks/{task_id}', 'lang': 'zh'},
    ).json()['url']
    token = url.split('#t=', 1)[1].split('&', 1)[0]
    with httpx.Client(trust_env=False, timeout=30) as c:
        answer = c.post(
            f'{fake_ads_service.url_of(service)}/run-console/execute',
            json={'workspace_id': ws_id, 'token': token},
        ).json()
    return answer['return_token']


def _messages(api, base: str, task_id: str) -> list[dict]:
    return api.get(f'{base}/api/tasks/{task_id}/messages').json()


def _schedule_runs(api, base: str) -> list[dict]:
    return api.get(f'{base}/api/schedules/{SCHEDULE}/tasks').json()


def _fire(api, base: str) -> None:
    before = api.get(f'{base}/api/schedules/{SCHEDULE}').json()
    api.post(f'{base}/api/schedules/{SCHEDULE}/trigger').raise_for_status()
    deadline = time.time() + 30
    while time.time() < deadline:
        now = api.get(f'{base}/api/schedules/{SCHEDULE}').json()
        if now['last_checked_at'] != before['last_checked_at']:
            return
        time.sleep(0.3)
    raise AssertionError('the schedule did not run its check')


def test_review_then_go_ahead_then_the_plan_is_applied(api, stack, store):
    base = _base(stack)
    task_id, ws_id = _reviewed(api, stack, store)

    token = _press_execute(api, stack, task_id, ws_id)
    posted = api.post(
        f'{base}/api/tasks/{task_id}/ads-workspaces/{ws_id}/execute',
        json={'token': token, 'lang': 'zh'},
    ).json()
    again = api.post(
        f'{base}/api/tasks/{task_id}/ads-workspaces/{ws_id}/execute',
        json={'token': token, 'lang': 'zh'},
    ).json()
    assert posted['posted'] is True and again['posted'] is False

    deadline = time.time() + 120
    while time.time() < deadline:
        msgs = _messages(api, base, task_id)
        if any(
            '执行完毕' in m['content'] for m in msgs if m['role'] == 'result'
        ):
            break
        time.sleep(1)
    _done(api, task_id)
    users = [m['content'] for m in msgs if m['role'] == 'user']
    assert users.count(fake_ads_service.GO_AHEAD['zh']) == 1
    [card] = api.get(
        f'{base}/api/tasks/{task_id}/ads-workspaces?lang=zh'
    ).json()['workspaces']
    assert card['counts_label'] == '已执行 3'


def test_the_card_sits_under_the_reply(api, stack, store, page):
    base = _base(stack)
    task_id, _ws_id = _reviewed(api, stack, store)
    page.goto(base)
    page.evaluate(
        "() => { localStorage.setItem('vibe-seller-language', 'zh');"
        " localStorage.setItem('vibe-seller-guide-seen', '1') }"
    )
    page.evaluate(
        """async (c) => (await fetch('/api/auth/login', {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        credentials: 'include', body: JSON.stringify(c)})).status""",
        e2e_helpers.admin_credentials(),
    )
    page.goto(f'{base}/tasks/{task_id}')
    card = page.get_by_test_id('ads-run-workspace-card')
    card.wait_for(timeout=30_000)
    reply = page.get_by_text('清单。请点「打开清单」', exact=False).first
    assert reply.bounding_box()['y'] < card.bounding_box()['y']


def test_a_fire_with_nothing_due_starts_no_task(api, stack, store):
    base = _base(stack)
    before = len(_schedule_runs(api, base))

    _fire(api, base)

    assert len(_schedule_runs(api, base)) == before


def test_a_plan_nobody_returned_to_gets_one_task_from_the_workspace(
    api, stack, store, page
):
    base = _base(stack)
    task_id, ws_id = _reviewed(api, stack, store)
    _press_execute(api, stack, task_id, ws_id)  # the page was closed
    before = {t['id'] for t in _schedule_runs(api, base)}

    _fire(api, base)
    _fire(api, base)

    [fired] = [t for t in _schedule_runs(api, base) if t['id'] not in before]
    _done(api, fired['id'])
    assert fired['store_id'] == store['id']
    result = [
        m['content']
        for m in _messages(api, base, fired['id'])
        if m['role'] == 'result'
    ]
    assert result and '执行完毕' in result[-1]
    page.goto(base)
    page.evaluate(
        """async (c) => (await fetch('/api/auth/login', {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        credentials: 'include', body: JSON.stringify(c)})).status""",
        e2e_helpers.admin_credentials(),
    )
    page.evaluate("() => localStorage.setItem('vibe-seller-language', 'zh')")
    page.goto(f'{base}/tasks/{fired["id"]}')
    page.get_by_test_id('task-started-by-ads-workspace').wait_for(
        timeout=30_000
    )
    assert (
        '由广告工作台开启'
        in page.get_by_test_id('task-started-by-ads-workspace').inner_text()
    )


def test_turning_the_workspace_off_disables_it_and_stops_its_task(
    api, stack, store
):
    base, service = _base(stack), stack[1]
    task_id, ws_id = _reviewed(api, stack, store)
    _press_execute(api, stack, task_id, ws_id)
    before = {t['id'] for t in _schedule_runs(api, base)}
    with service.runs.lock:
        service.runs.prompt_suffix = ' [[MOCK_ADS_HOLD]]'
    try:
        _fire(api, base)
        [live] = [t for t in _schedule_runs(api, base) if t['id'] not in before]
        poll_task_status(api, live['id'], {'running'}, timeout=60)

        service.workspace_gated = True
        _sync(api, base)

        sched = api.get(f'{base}/api/schedules/{SCHEDULE}').json()
        assert sched['is_active'] is False  # disabled, still listed
        stopped = poll_task_status(api, live['id'], {'failed'}, timeout=60)
        assert stopped['status'] == 'failed'
    finally:
        with service.runs.lock:
            service.runs.prompt_suffix = ''
        service.workspace_gated = False
        _sync(api, base)
    assert api.get(f'{base}/api/schedules/{SCHEDULE}').json()['is_active']


# ── One task per approved plan ────────────────────────────────────────


def _plan_of(service, ws_id: str) -> str:
    with service.runs.lock:
        return next(
            p['id'] for p in service.runs.plans if p['origin_ref'] == ws_id
        )


def _claimed_by(service, plan_id: str, task_id: str) -> None:
    deadline = time.time() + 90
    while time.time() < deadline:
        with service.runs.lock:
            held = service.runs.claims.get(plan_id) or {}
        if held.get('task') == task_id:
            return
        time.sleep(0.5)
    raise AssertionError(f'{task_id} did not claim {plan_id}')


def _release(service, plan_id: str) -> None:
    with service.runs.lock:
        service.runs.released.add(plan_id)


def _executes(service, plan_id: str) -> list[str | None]:
    with service.runs.lock:
        return [t for p, t in service.runs.executes if p == plan_id]


def _results(api, base: str, task_id: str) -> list[str]:
    return [
        m['content']
        for m in _messages(api, base, task_id)
        if m['role'] == 'result'
    ]


def test_path_c_the_persons_own_task_runs_it_and_no_task_is_started(
    api, stack, store
):
    """The person asks a task of their own to apply what they approved;
    the schedule fires while it holds the plan — once listing the plan
    claimed, once having read the list before the claim landed (its
    launch record is refused). No task is started; the changes are
    applied once, by the person's task."""
    base, service = _base(stack), stack[1]
    task_id, ws_id = _reviewed(api, stack, store)
    _press_execute(api, stack, task_id, ws_id)  # the page was closed
    plan_id = _plan_of(service, ws_id)
    before = {t['id'] for t in _schedule_runs(api, base)}
    own = create_task(
        api,
        '执行批准的广告调整',
        store_id=store['id'],
        description=f'{OWN_REQUEST} [[MOCK_ADS_HOLD_CLAIMED]]',
    )
    try:
        _claimed_by(service, plan_id, own['id'])
        _fire(api, base)
        with service.runs.lock:
            service.runs.stale_needs = True
        _fire(api, base)
    finally:
        with service.runs.lock:
            service.runs.stale_needs = False
        _release(service, plan_id)
    assert {t['id'] for t in _schedule_runs(api, base)} == before
    assert plan_id not in service.runs.launches
    _done(api, own['id'])
    assert '执行完毕' in _results(api, base, own['id'])[-1]
    assert _executes(service, plan_id) == [own['id']]


def test_path_c_a_started_task_that_loses_the_plan_stops(api, stack, store):
    """The schedule started a task for the plan; before it claimed, the
    person's own task claimed and applied it. The started task is told
    the plan is another task's: it says so and applies nothing."""
    base, service = _base(stack), stack[1]
    task_id, ws_id = _reviewed(api, stack, store)
    _press_execute(api, stack, task_id, ws_id)  # the page was closed
    plan_id = _plan_of(service, ws_id)
    before = {t['id'] for t in _schedule_runs(api, base)}
    with service.runs.lock:
        service.runs.prompt_suffix = ' [[MOCK_ADS_HOLD_UNCLAIMED]]'
    try:
        _fire(api, base)
        [started] = [
            t for t in _schedule_runs(api, base) if t['id'] not in before
        ]
        poll_task_status(api, started['id'], {'running'}, timeout=60)
        own = create_task(
            api,
            '执行批准的广告调整',
            store_id=store['id'],
            description=OWN_REQUEST,
        )
        _done(api, own['id'])
    finally:
        with service.runs.lock:
            service.runs.prompt_suffix = ''
        _release(service, plan_id)
    _done(api, started['id'])
    assert (
        _results(api, base, started['id'])[-1]
        == (fake_ads_service.HELD_ELSEWHERE['zh'])
    )
    assert '执行完毕' in _results(api, base, own['id'])[-1]
    assert _executes(service, plan_id) == [own['id']]
    with service.runs.lock:
        log = [(t, s) for p, t, s in service.runs.claim_log if p == plan_id]
    assert log == [(own['id'], 200), (started['id'], 409)]


def test_path_a_the_page_closed_after_the_run_began(api, stack, store, page):
    """执行, back to the task: its run claims the plan; the person closes
    the page and the schedule fires meanwhile. No second task is started,
    and the run finishes the plan alone, once."""
    base, service = _base(stack), stack[1]
    task_id, ws_id = _reviewed(api, stack, store)
    before = {t['id'] for t in _schedule_runs(api, base)}
    with service.runs.lock:
        service.runs.go_ahead_suffix = ' [[MOCK_ADS_HOLD_CLAIMED]]'
    try:
        token = _press_execute(api, stack, task_id, ws_id)
        posted = api.post(
            f'{base}/api/tasks/{task_id}/ads-workspaces/{ws_id}/execute',
            json={'token': token, 'lang': 'zh'},
        ).json()
        assert posted['posted'] is True
        plan_id = _plan_of(service, ws_id)
        _claimed_by(service, plan_id, task_id)
        page.goto(base)
        page.evaluate(
            """async (c) => (await fetch('/api/auth/login', {method: 'POST',
            headers: {'Content-Type': 'application/json'},
            credentials: 'include', body: JSON.stringify(c)})).status""",
            e2e_helpers.admin_credentials(),
        )
        page.goto(f'{base}/tasks/{task_id}')
        page.get_by_test_id('ads-run-workspace-card').wait_for(timeout=30_000)
        page.close()  # the person closes the page mid-run
        _fire(api, base)
        _fire(api, base)
    finally:
        with service.runs.lock:
            service.runs.go_ahead_suffix = ''
        _release(service, plan_id)
    deadline = time.time() + 120
    while time.time() < deadline:
        if any('执行完毕' in r for r in _results(api, base, task_id)):
            break
        time.sleep(1)
    _done(api, task_id)
    assert {t['id'] for t in _schedule_runs(api, base)} == before
    assert plan_id not in service.runs.launches
    assert _executes(service, plan_id) == [task_id]
