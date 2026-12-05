"""E2E (mock CLI): "make this a scheduled task" opens a prefilled form.

Runs in the e2e-mock-cli job (no model credits) on a server this module
owns. The user asks, in the chat, for the work to become a schedule; the
mock agent drafts it through the REAL in-task tool
(``vibe_seller_draft_schedule``: stdio MCP → API → task message → SSE).
In a real browser:

* asked in an open All-Tasks conversation, the create-schedule form pops
  up by itself, prefilled — prompt, the timing the user named, and the
  conversation's README background — and saving it turns the draft card
  into a link to the schedule, which carries the background;
* asked in a store task whose page was not open, the draft waits as a
  card in the conversation; its button opens the same form, for that
  store.
"""

import json
import os
import time

import httpx
from playwright.sync_api import Page, expect
import pytest

from tests.e2e import e2e_helpers
from tests.e2e.e2e_helpers import create_store, create_task, login_client
from tests.e2e.mock_cli import DRAFT_SCHEDULE_ARGS, DRAFT_SCHEDULE_MARKER
from tests.e2e.own_server import owned_agent_stack

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the schedule-draft mock e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

TERMINAL_S = 120
ASK = f'{DRAFT_SCHEDULE_MARKER} make this a weekly scheduled task'


@pytest.fixture(scope='module')
def server(tmp_path_factory):
    with owned_agent_stack(
        tmp_path_factory, 'schedule-draft-mock', env={'MOCK_CLI': MOCK_CLI}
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
    yield client
    client.close()


def _done(client: httpx.Client, task_id: str) -> None:
    task = e2e_helpers.poll_task_status(
        client,
        task_id,
        {'completed'},
        fail_statuses={'failed'},
        timeout=TERMINAL_S,
    )
    assert task['status'] == 'completed', task.get('error')


def _chatted_task(client: httpx.Client, store_id: str | None) -> str:
    """A finished one-turn task to follow up on."""
    task = create_task(
        client,
        'Sales by SKU',
        store_id=store_id,
        description='Export last week sales and total them by SKU.',
        profile_id=e2e_helpers.DEFAULT_PROFILE_ID,
    )
    _done(client, task['id'])
    return task['id']


def _drafts(client: httpx.Client, base: str, task_id: str) -> list[dict]:
    msgs = client.get(f'{base}/api/tasks/{task_id}/messages').json()
    return [
        json.loads(m['content']) for m in msgs if m['role'] == 'schedule_draft'
    ]


def _schedule(client: httpx.Client, base: str, schedule_id: str) -> dict:
    r = client.get(f'{base}/api/schedules/{schedule_id}')
    r.raise_for_status()
    return r.json()


def _wait_saved(client, base, task_id) -> dict:
    deadline = time.time() + 20
    while time.time() < deadline:
        drafts = _drafts(client, base, task_id)
        if drafts and drafts[-1]['schedule_id']:
            return drafts[-1]
        time.sleep(0.5)
    raise AssertionError(f'draft never saved: {_drafts(client, base, task_id)}')


def test_asking_in_the_chat_pops_up_the_prefilled_form(
    server, api, authenticated_page: Page
):
    base = server.base_url
    task_id = _chatted_task(api, None)
    page = authenticated_page
    page.goto(f'{base}/tasks/{task_id}')
    composer = page.get_by_test_id('chat-input')
    expect(composer).to_be_visible(timeout=20_000)
    composer.fill(ASK)
    composer.press('Enter')

    # The form opens on its own, from the SSE push, prefilled.
    prompt = page.get_by_label('What should run each time')
    expect(prompt).to_have_value(DRAFT_SCHEDULE_ARGS['prompt'], timeout=60_000)
    expect(
        page.get_by_text('Prefilled from your conversation', exact=False)
    ).to_be_visible()
    form = page.locator('div.fixed.inset-0').filter(has=prompt)
    expect(form.get_by_test_id('schedule-context')).to_be_visible()
    form.get_by_test_id('schedule-context-toggle').click()
    expect(form.get_by_test_id('schedule-context-editor')).to_have_value(
        DRAFT_SCHEDULE_ARGS['context']
    )
    # The draft card is in the conversation behind it.
    expect(page.get_by_test_id('schedule-draft-card')).to_have_count(1)
    page.screenshot(path=_shot('schedule-draft-form'))

    form.get_by_role('button', name='Create', exact=True).click()
    expect(prompt).to_have_count(0, timeout=15_000)

    # The card now says it was created, and keeps saying so on reload.
    expect(page.get_by_test_id('schedule-draft-saved')).to_be_visible(
        timeout=15_000
    )
    draft = _wait_saved(api, base, task_id)
    page.reload()
    expect(page.get_by_test_id('schedule-draft-saved')).to_be_visible(
        timeout=20_000
    )
    page.screenshot(path=_shot('schedule-draft-saved'))

    sched = _schedule(api, base, draft['schedule_id'])
    assert sched['store_id'] is None
    assert sched['title'] == DRAFT_SCHEDULE_ARGS['title']
    assert sched['description'] == DRAFT_SCHEDULE_ARGS['prompt']
    assert sched['context'] == DRAFT_SCHEDULE_ARGS['context']
    assert (sched['schedule_type'], sched['schedule_day']) == ('weekly', 1)
    assert sched['schedule_time'].startswith('08:30')

    # "View schedule" leads to it, background attached.
    page.get_by_text('View schedule').click()
    expect(page).to_have_url(f'{base}/schedules/{sched["id"]}', timeout=15_000)
    expect(page.get_by_test_id('schedule-context')).to_be_visible(
        timeout=15_000
    )


def test_a_store_task_draft_waits_as_a_card(
    server, api, authenticated_page: Page
):
    base = server.base_url
    store = create_store(api, f'draft-store-{int(time.time())}')
    task_id = _chatted_task(api, store['id'])
    r = api.post(f'{base}/api/tasks/{task_id}/messages', json={'content': ASK})
    assert r.status_code == 200, r.text
    deadline = time.time() + TERMINAL_S
    while not _drafts(api, base, task_id):
        assert time.time() < deadline, 'the agent never drafted'
        time.sleep(0.5)
    _done(api, task_id)
    [draft] = _drafts(api, base, task_id)
    assert draft['store_id'] == store['id']

    page = authenticated_page
    page.goto(f'{base}/stores/{store["id"]}/tasks/{task_id}')
    card = page.get_by_test_id('schedule-draft-card')
    expect(card).to_be_visible(timeout=20_000)
    expect(card.get_by_text(store['name'])).to_be_visible()
    card.get_by_test_id('schedule-draft-open').click()
    expect(
        page.get_by_text(f'New Schedule for {store["name"]}')
    ).to_be_visible()
    prompt = page.get_by_label('What should run each time')
    expect(prompt).to_have_value(DRAFT_SCHEDULE_ARGS['prompt'])
    page.get_by_role('button', name='Create', exact=True).click()
    expect(card.get_by_test_id('schedule-draft-saved')).to_be_visible(
        timeout=15_000
    )
    saved = _wait_saved(api, base, task_id)
    assert _schedule(api, base, saved['schedule_id'])['store_id'] == store['id']


def _shot(name: str) -> str:
    out = os.path.join(os.path.dirname(__file__), 'artifacts', 'evidence')
    os.makedirs(out, exist_ok=True)
    return os.path.join(out, f'{name}.png')
