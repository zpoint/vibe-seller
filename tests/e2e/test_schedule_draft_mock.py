"""E2E (mock CLI): "make this a scheduled task" opens a prefilled form.

Runs in the e2e-mock-cli job (no model credits) on a server this module
owns. The user asks, in the chat, for the work to become a schedule; the
mock agent drafts it through the REAL in-task tool
(``vibe_seller_draft_schedule``: stdio MCP → API → task message → SSE).
In a real browser:

* All Stores: the form pops up by itself, prefilled; it can be saved for
  all stores or for one store the user picks, and either way the user
  stays in the conversation, whose header then lists the schedule; the
  schedule's page links back to the task;
* a store task's draft waits as a card and saves for that store only; a
  store task asked for all stores is refused, and the turn still ends;
* cancelling the form never holds the agent: the card says it was
  cancelled and can reopen it, and the agent's next turn is told;
* a newer draft replaces an older one; a draft saved twice (two tabs, or
  two saves at once) makes one schedule, and the late form says so.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
import time

import httpx
from playwright.sync_api import Page, expect
import pytest

from tests.e2e import e2e_helpers
from tests.e2e.e2e_helpers import create_store, create_task, login_client
from tests.e2e.mock_cli import (
    DRAFT_SCHEDULE_ARGS,
    DRAFT_SCHEDULE_FILE,
    ECHO_TURN_MARKER,
    READ_UPLOADS_MARKER,
    SPAWN_SUBTASKS_MARKER,
)
from tests.e2e.own_server import owned_agent_stack

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the schedule-draft mock e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

TERMINAL_S = 120
DRAFT_FILE_NAME = DRAFT_SCHEDULE_FILE[0]
PROMPT_LABEL = 'What should run each time'


def _ask(scope: str = '') -> str:
    marker = (
        f'[[MOCK_DRAFT_SCHEDULE:{scope}]]'
        if scope
        else ('[[MOCK_DRAFT_SCHEDULE]]')
    )
    return f'{marker} make this a weekly scheduled task'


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


def _done(client: httpx.Client, task_id: str) -> dict:
    task = e2e_helpers.poll_task_status(
        client,
        task_id,
        {'completed'},
        fail_statuses={'failed'},
        timeout=TERMINAL_S,
    )
    assert task['status'] == 'completed', task.get('error')
    return task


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


def _until(fn, what: str, timeout: float = 20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if value := fn():
            return value
        time.sleep(0.5)
    raise AssertionError(f'timed out waiting for {what}')


def _say(client, base, task_id, text) -> None:
    r = client.post(
        f'{base}/api/tasks/{task_id}/messages', json={'content': text}
    )
    assert r.status_code == 200, r.text

    def answered():
        # Oldest first: an assistant message after the user's last one.
        roles = [
            m['role']
            for m in client.get(f'{base}/api/tasks/{task_id}/messages').json()
        ]
        last_user = len(roles) - 1 - roles[::-1].index('user')
        status = client.get(f'{base}/api/tasks/{task_id}').json()['status']
        return status == 'completed' and 'assistant' in roles[last_user:]

    _until(answered, 'the turn to finish', timeout=TERMINAL_S)


def _send_in_ui(page: Page, text: str) -> None:
    composer = page.get_by_test_id('chat-input')
    expect(composer).to_be_visible(timeout=20_000)
    composer.fill(text)
    composer.press('Enter')


def _form(page: Page):
    prompt = page.get_by_label(PROMPT_LABEL)
    return page.locator('div.fixed.inset-0').filter(has=prompt), prompt


def test_all_stores_draft_saves_for_all_stores_and_stays_put(
    server, api, authenticated_page: Page
):
    base = server.base_url
    # A store exists, so the form offers a choice; it starts on All Stores.
    create_store(api, f'any-store-{int(time.time())}')
    task_id = _chatted_task(api, None)
    page = authenticated_page
    page.goto(f'{base}/tasks/{task_id}')
    _send_in_ui(page, _ask())

    # The form opens on its own, from the SSE push, prefilled.
    form, prompt = _form(page)
    expect(prompt).to_have_value(DRAFT_SCHEDULE_ARGS['prompt'], timeout=60_000)
    expect(
        page.get_by_text('Prefilled from your conversation', exact=False)
    ).to_be_visible()
    expect(form.get_by_test_id('schedule-draft-store')).to_have_value('')
    # The file the agent attached is in the form, as an upload would be.
    expect(form.get_by_test_id('schedule-draft-file')).to_contain_text(
        DRAFT_FILE_NAME
    )
    expect(page.get_by_test_id('schedule-draft-card')).to_have_count(1)
    page.screenshot(path=_shot('draft-form-all-stores'))

    url = page.url
    form.get_by_role('button', name='Create', exact=True).click()
    expect(prompt).to_have_count(0, timeout=15_000)
    # Saving keeps the user in the conversation.
    assert page.url == url
    expect(page.get_by_test_id('schedule-draft-saved')).to_be_visible(
        timeout=15_000
    )
    draft = _until(
        lambda: (
            (d := _drafts(api, base, task_id))
            and d[-1]['schedule_id']
            and d[-1]
        ),
        'the draft to be saved',
    )
    sched = _schedule(api, base, draft['schedule_id'])
    assert sched['store_id'] is None
    assert sched['title'] == DRAFT_SCHEDULE_ARGS['title']
    assert sched['description'] == DRAFT_SCHEDULE_ARGS['prompt']
    assert [a['file_name'] for a in sched['attachments']] == [DRAFT_FILE_NAME]
    assert (sched['schedule_type'], sched['schedule_day']) == ('weekly', 1)
    assert sched['schedule_time'].startswith('08:30')
    assert sched['source_task_id'] == task_id

    # The task header lists the schedule it made; it survives a reload.
    header = page.get_by_test_id('created-schedules')
    expect(header).to_contain_text(sched['title'], timeout=15_000)
    page.reload()
    expect(page.get_by_test_id('schedule-draft-saved')).to_be_visible(
        timeout=20_000
    )
    expect(header).to_contain_text(sched['title'], timeout=15_000)
    page.screenshot(path=_shot('draft-saved-header-link'))

    # The schedule page links back to the task.
    page.get_by_test_id('schedule-draft-view').click()
    expect(page).to_have_url(f'{base}/schedules/{sched["id"]}', timeout=15_000)
    expect(page.get_by_test_id('schedule-attachments')).to_contain_text(
        DRAFT_FILE_NAME, timeout=15_000
    )
    source = page.get_by_test_id('schedule-source-task')
    expect(source).to_contain_text('Sales by SKU')
    page.screenshot(path=_shot('schedule-created-from-task'))
    source.get_by_role('button').click()
    expect(page).to_have_url(f'{base}/tasks/{task_id}', timeout=15_000)


def test_all_stores_draft_can_be_saved_for_one_store(
    server, api, authenticated_page: Page
):
    base = server.base_url
    store = create_store(api, f'pick-store-{int(time.time())}')
    task_id = _chatted_task(api, None)
    page = authenticated_page
    page.goto(f'{base}/tasks/{task_id}')
    _send_in_ui(page, _ask())
    form, prompt = _form(page)
    expect(prompt).to_be_visible(timeout=60_000)
    form.get_by_test_id('schedule-draft-store').select_option(store['id'])
    # The user drops the file the agent attached: it is not saved.
    chip = form.get_by_test_id('schedule-draft-file')
    chip.hover()
    chip.get_by_role('button', name=f'Remove {DRAFT_FILE_NAME}').click()
    expect(chip).to_have_count(0)
    url = page.url
    form.get_by_role('button', name='Create', exact=True).click()
    expect(prompt).to_have_count(0, timeout=15_000)
    assert page.url == url
    draft = _until(
        lambda: (
            (d := _drafts(api, base, task_id))
            and d[-1]['schedule_id']
            and d[-1]
        ),
        'the draft to be saved',
    )
    saved = _schedule(api, base, draft['schedule_id'])
    assert saved['store_id'] == store['id']
    assert saved['attachments'] == []
    expect(page.get_by_test_id('created-schedules')).to_contain_text(
        store['name'], timeout=15_000
    )


def test_a_store_task_draft_waits_as_a_card_for_its_store(
    server, api, authenticated_page: Page
):
    base = server.base_url
    store = create_store(api, f'draft-store-{int(time.time())}')
    task_id = _chatted_task(api, store['id'])
    _say(api, base, task_id, _ask('store'))
    [draft] = _drafts(api, base, task_id)
    assert (draft['store_id'], draft['store_locked']) == (store['id'], True)

    page = authenticated_page
    page.goto(f'{base}/stores/{store["id"]}/tasks/{task_id}')
    card = page.get_by_test_id('schedule-draft-card')
    expect(card).to_be_visible(timeout=20_000)
    expect(card.get_by_text(store['name'])).to_be_visible()
    card.get_by_test_id('schedule-draft-open').click()
    expect(
        page.get_by_text(f'New Schedule for {store["name"]}')
    ).to_be_visible()
    form, prompt = _form(page)
    expect(prompt).to_have_value(DRAFT_SCHEDULE_ARGS['prompt'])
    # Where it runs is not the user's choice here.
    expect(form.get_by_test_id('schedule-draft-store')).to_have_count(0)
    page.screenshot(path=_shot('draft-form-store'))
    form.get_by_role('button', name='Create', exact=True).click()
    expect(card.get_by_test_id('schedule-draft-saved')).to_be_visible(
        timeout=15_000
    )
    saved = _drafts(api, base, task_id)[-1]
    assert _schedule(api, base, saved['schedule_id'])['store_id'] == store['id']


@pytest.mark.parametrize('scope', ['all_stores', 'each_store'])
def test_a_store_task_refuses_a_schedule_for_all_stores(server, api, scope):
    base = server.base_url
    store = create_store(api, f'refuse-{scope}-{int(time.time())}')
    task_id = _chatted_task(api, store['id'])
    before = {s['id'] for s in api.get(f'{base}/api/schedules').json()}
    _say(api, base, task_id, _ask(scope))
    # Nothing drafted, nothing created, and the turn ended (not stuck).
    assert _drafts(api, base, task_id) == []
    assert {s['id'] for s in api.get(f'{base}/api/schedules').json()} == before
    task = _done(api, task_id)
    assert 'schedule_scope_outside_store' in (task['result'] or '')
    assert store['name'] in (task['result'] or '')


def test_cancel_never_holds_the_agent_and_it_hears_of_it(
    server, api, authenticated_page: Page
):
    base = server.base_url
    task_id = _chatted_task(api, None)
    page = authenticated_page
    page.goto(f'{base}/tasks/{task_id}')
    _send_in_ui(page, _ask())
    form, prompt = _form(page)
    expect(prompt).to_be_visible(timeout=60_000)
    # The agent ended its turn while the form is still open.
    _done(api, task_id)
    form.get_by_role('button', name='Cancel').click()
    expect(prompt).to_have_count(0)

    card = page.get_by_test_id('schedule-draft-card')
    expect(card).to_have_attribute('data-status', 'dismissed', timeout=15_000)
    expect(card.get_by_test_id('schedule-draft-state')).to_contain_text(
        'Cancelled'
    )
    page.screenshot(path=_shot('draft-cancelled'))
    assert _drafts(api, base, task_id)[-1]['status'] == 'dismissed'

    # The next turn starts with what the user did, then their words.
    _send_in_ui(page, f'{ECHO_TURN_MARKER} fine, leave it for now')
    task = _until(
        lambda: (
            (t := api.get(f'{base}/api/tasks/{task_id}').json())['status']
            == 'completed'
            and ECHO_TURN_MARKER in (t['result'] or '')
            and t
        ),
        'the follow-up turn',
        timeout=TERMINAL_S,
    )
    assert 'without saving it' in task['result']
    assert 'fine, leave it for now' in task['result']

    # Reopening it from the card still saves it.
    card.get_by_test_id('schedule-draft-open').click()
    form, prompt = _form(page)
    expect(prompt).to_be_visible()
    form.get_by_role('button', name='Create', exact=True).click()
    expect(card).to_have_attribute('data-status', 'saved', timeout=15_000)


def test_a_newer_draft_replaces_the_older_card(
    server, api, authenticated_page: Page
):
    base = server.base_url
    task_id = _chatted_task(api, None)
    _say(api, base, task_id, _ask())
    _say(api, base, task_id, _ask('each_store'))
    old, new = _drafts(api, base, task_id)
    assert (old['status'], new['status']) == ('superseded', 'open')

    page = authenticated_page
    page.goto(f'{base}/tasks/{task_id}')
    cards = page.get_by_test_id('schedule-draft-card')
    expect(cards).to_have_count(2, timeout=20_000)
    expect(cards.nth(0)).to_have_attribute('data-status', 'superseded')
    expect(cards.nth(0).get_by_test_id('schedule-draft-open')).to_have_count(0)
    expect(cards.nth(1).get_by_test_id('schedule-draft-open')).to_be_visible()
    page.screenshot(path=_shot('draft-superseded'))


def _save_body(task_id: str, draft: dict) -> dict:
    return {
        'title': draft['title'],
        'description': draft['prompt'],
        'schedule_type': 'days',
        'draft': {'task_id': task_id, 'draft_id': draft['draft_id']},
    }


def test_two_saves_at_once_make_one_schedule(server, api):
    base = server.base_url
    task_id = _chatted_task(api, None)
    _say(api, base, task_id, _ask())
    [draft] = _drafts(api, base, task_id)
    before = len(api.get(f'{base}/api/schedules').json())
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(
            pool.map(
                lambda _: (
                    api.post(
                        f'{base}/api/schedules', json=_save_body(task_id, draft)
                    ).status_code
                ),
                range(4),
            )
        )
    assert codes == [201, 409, 409, 409], codes
    assert len(api.get(f'{base}/api/schedules').json()) == before + 1


def test_a_stale_form_says_the_draft_is_already_saved(
    server, api, authenticated_page: Page
):
    base = server.base_url
    task_id = _chatted_task(api, None)
    page = authenticated_page
    page.goto(f'{base}/tasks/{task_id}')
    _send_in_ui(page, _ask())
    form, prompt = _form(page)
    expect(prompt).to_be_visible(timeout=60_000)
    # Saved elsewhere (another tab) while this form is open.
    draft = _drafts(api, base, task_id)[-1]
    r = api.post(f'{base}/api/schedules', json=_save_body(task_id, draft))
    assert r.status_code == 201, r.text
    form.get_by_role('button', name='Create', exact=True).click()
    error = form.get_by_test_id('schedule-save-error')
    expect(error).to_contain_text('already saved', timeout=15_000)
    page.screenshot(path=_shot('draft-already-saved'))
    error.get_by_role('button').click()
    expect(page).to_have_url(
        f'{base}/schedules/{r.json()["id"]}', timeout=15_000
    )


def test_a_deleted_source_task_leaves_the_schedule(
    server, api, authenticated_page: Page
):
    base = server.base_url
    task_id = _chatted_task(api, None)
    _say(api, base, task_id, _ask())
    [draft] = _drafts(api, base, task_id)
    r = api.post(f'{base}/api/schedules', json=_save_body(task_id, draft))
    sid = r.json()['id']
    assert api.delete(f'{base}/api/tasks/{task_id}').status_code in (200, 204)
    page = authenticated_page
    page.goto(f'{base}/schedules/{sid}')
    expect(page.get_by_test_id('schedule-source-task')).to_contain_text(
        'deleted', timeout=20_000
    )


def _shot(name: str) -> str:
    out = os.path.join(os.path.dirname(__file__), 'artifacts', 'evidence')
    os.makedirs(out, exist_ok=True)
    return os.path.join(out, f'{name}.png')


def test_a_file_uploaded_in_the_form_reaches_every_run(
    server, api, authenticated_page: Page, tmp_path
):
    """The plain form (no chat): a file uploaded there is the run's
    upload — the agent finds it in its uploads/ and reads it."""
    base = server.base_url
    sku_list = tmp_path / 'skus.csv'
    sku_list.write_text('sku\nwidget-006\n', encoding='utf-8')
    prompt_text = f'{READ_UPLOADS_MARKER} Check stock against the list.'
    page = authenticated_page
    page.goto(f'{base}/schedules')
    page.get_by_role('button', name='New Schedule').first.click()
    page.locator('#schedule-prompt').fill(prompt_text)
    field = page.get_by_test_id('schedule-attachments-field')
    field.locator('input[type=file]').set_input_files(str(sku_list))
    expect(field).to_contain_text('skus.csv')
    page.screenshot(path=_shot('form-with-upload'))
    page.get_by_role('button', name='Create', exact=True).click()

    sched = _until(
        lambda: next(
            (
                s
                for s in api.get(f'{base}/api/schedules').json()
                if s['description'] == prompt_text
            ),
            None,
        ),
        'the schedule to be created',
    )
    assert [a['file_name'] for a in sched['attachments']] == ['skus.csv']

    page.goto(f'{base}/schedules/{sched["id"]}')
    expect(page.get_by_test_id('schedule-attachments')).to_contain_text(
        'skus.csv', timeout=15_000
    )
    page.get_by_role('button', name='Run Now').click()
    runs = _until(
        lambda: api.get(f'{base}/api/schedules/{sched["id"]}/tasks').json(),
        'Run Now to create a task',
    )
    run = _done(api, runs[0]['id'])
    assert 'skus.csv: sku\nwidget-006' in run['result']
    listed = api.get(f'{base}/api/attachments/{run["id"]}').json()
    assert [a['file_name'] for a in listed] == ['skus.csv']
    page.screenshot(path=_shot('run-read-upload'))


def test_a_task_with_subtasks_and_a_schedule_shows_both(
    server, api, authenticated_page: Page
):
    """A task across all stores that split its work into store
    sub-tasks, then became a schedule: its page lists the sub-tasks and
    the schedule it made, side by side."""
    base = server.base_url
    stamp = int(time.time())
    stores = [create_store(api, f'sub-{n}-{stamp}') for n in ('a', 'b')]
    ids = ','.join(s['id'] for s in stores)
    task = create_task(
        api,
        'Check both stores',
        description=f'{SPAWN_SUBTASKS_MARKER} stores: {ids} check each one',
        profile_id=e2e_helpers.DEFAULT_PROFILE_ID,
    )
    task_id = task['id']
    _done(api, task_id)
    kids = [
        t
        for t in api.get(f'{base}/api/tasks?parent_task_id={task_id}').json()
        if t.get('parent_task_id') == task_id
    ]
    assert sorted(k['store_id'] for k in kids) == sorted(
        s['id'] for s in stores
    ), kids

    _say(api, base, task_id, _ask())
    [draft] = _drafts(api, base, task_id)
    r = api.post(f'{base}/api/schedules', json=_save_body(task_id, draft))
    assert r.status_code == 201, r.text

    page = authenticated_page
    page.goto(f'{base}/tasks/{task_id}')
    subtasks = page.get_by_test_id('subtask-list')
    expect(subtasks).to_be_visible(timeout=20_000)
    for store in stores:
        expect(subtasks).to_contain_text(store['name'])
    expect(page.get_by_test_id('created-schedules')).to_contain_text(
        draft['title'], timeout=15_000
    )
    page.screenshot(path=_shot('task-with-subtasks-and-schedule'))
