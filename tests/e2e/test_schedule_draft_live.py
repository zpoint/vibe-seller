"""Live (real LLM): "make this a scheduled task" drafts what the chat built.

A user works something out with the agent over two turns — total a sales
table by SKU, then refine the rule (refunds out, highest first, send it to
the ops group) — and then asks, in plain words, for it to become a weekly
schedule. With a real model this pins that the agent:

* drafts through ``vibe_seller_draft_schedule`` — never creates a schedule
  itself, never answers with a promise only;
* does not do the delivery now: the ask names the ops WeCom group the runs
  will send to, and a WeCom bot (a loopback stub) is connected, yet nothing
  is sent — asking for a schedule is not asking for the work today (a
  real-store run once posted to the live group here);
* carries the timing the user named (every Monday, 09:00);
* writes a prompt a run WITHOUT this chat can follow — the totals by SKU,
  the refund rule and the delivery the chat settled on are in the prompt,
  and "last week" is a rule pinned by a worked date example, not a bare
  phrase a later run must guess at.

A file the user uploaded to the chat, which every run needs, is attached
to the draft, saved with the schedule, and read by a real run.

And in a store task, asked for a schedule over all stores, the agent asks
for that scope first and is refused; it never quietly drafts a narrower
one — a store-only draft follows only once the user chose it.

Then, in a real browser, the draft is a card in the conversation whose
button opens the create form prefilled from it.

The deterministic pipeline (stdio MCP → API → SSE → form → save) is pinned
without a model in test_schedule_draft_mock.py. Like every live test this
runs in the gated e2e-test job and spends provider credits.
"""

import json
import os
import re
import time

import httpx
from playwright.sync_api import Page, expect
import pytest

from tests.e2e import e2e_helpers
from tests.e2e.e2e_helpers import answer_as_user, create_store, create_task
from tests.e2e.own_server import owned_agent_stack
from tests.e2e.test_skill_save_reuse import wecom_stub  # noqa: F401

if os.environ.get('MOCK_CLI'):
    pytest.skip(
        'live schedule-draft e2e needs the real CLI (MOCK_CLI is set)',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

TURN_S = 600

SALES = """order_id,sku,units,status
A-1,widget-001,3,shipped
A-2,widget-002,5,shipped
A-3,widget-001,2,refunded
A-4,widget-003,7,shipped
A-5,widget-002,1,shipped
"""

FIRST = (
    "Here is last week's order export:\n\n"
    f'```csv\n{SALES}```\n\n'
    'Total the units by SKU.'
)
SECOND = (
    "Refunded orders shouldn't count. Sort it highest first, and just "
    'show me the table here for now.'
)
ASK = (
    'Great. Make it a scheduled task: every Monday at 9am, do this and '
    'send the table to the ops WeCom group. If anything about it is '
    'unclear, ask me first.'
)
# The user this conversation plays, in their own words. The chat never
# says where each week's data comes from, so a model may ask; every
# question gets this one answer, so the run stays on this scenario.
USER_REPLY = (
    "Don't send anything now — only the scheduled runs send. Each run "
    "covers all my stores: download last week's orders (Monday to "
    "Sunday) from Seller Central's order report, leave out refunded "
    'orders (every other status counts), sum the units by SKU highest '
    'first, and send the table to the ops WeCom group — the configured '
    'WeCom bot is the ops group.'
)


@pytest.fixture(scope='module', autouse=True)
def own_stack():
    """A server of this module's own. The first test asserts that no
    schedule appears while the agent drafts one, and on the shared
    server other workers' tests create schedules at the same time."""
    with owned_agent_stack(
        # The WeCom stub is a loopback webhook, as on the shared server.
        env={'VIBE_ALLOW_LOOPBACK_WEBHOOKS': '1'},
    ) as server:
        yield server


@pytest.fixture
def live_api(api_client: httpx.Client) -> httpx.Client:
    ready = api_client.get(
        f'{e2e_helpers.BASE_URL}/api/profiles/readiness'
    ).json()
    if not ready.get('ready'):
        pytest.skip(f'server reports no AI ready: {ready}')
    return api_client


def _settled(client: httpx.Client, task_id: str) -> dict:
    task = e2e_helpers.poll_task_status(
        client,
        task_id,
        {'completed'},
        fail_statuses={'failed', 'cancelled'},
        timeout=TURN_S,
    )
    assert task['status'] == 'completed', task.get('error')
    return task


def _turn(client: httpx.Client, task_id: str, text: str) -> dict:
    base = e2e_helpers.BASE_URL
    r = client.post(
        f'{base}/api/tasks/{task_id}/messages', json={'content': text}
    )
    assert r.status_code == 200, r.text
    deadline = time.time() + 60
    while time.time() < deadline:
        if (
            client.get(f'{base}/api/tasks/{task_id}').json()['status']
            != 'completed'
        ):
            break
        time.sleep(0.5)
    return _settled(client, task_id)


def _messages(client: httpx.Client, task_id: str) -> list[dict]:
    r = client.get(f'{e2e_helpers.BASE_URL}/api/tasks/{task_id}/messages')
    r.raise_for_status()
    return r.json()


def _schedule_ids(client: httpx.Client) -> set[str]:
    r = client.get(f'{e2e_helpers.BASE_URL}/api/schedules')
    r.raise_for_status()
    return {s['id'] for s in r.json()}


def test_asking_for_a_schedule_drafts_what_the_chat_built(
    live_api: httpx.Client,
    authenticated_page: Page,
    wecom_stub,  # noqa: F811
):
    client = live_api
    task = create_task(
        client, 'Weekly sales by SKU', description=FIRST, plan_mode=False
    )
    task_id = task['id']
    stop_answering, asked = answer_as_user(task_id, USER_REPLY)
    try:
        _settled(client, task_id)
        _turn(client, task_id, SECOND)
        before = _schedule_ids(client)
        _turn(client, task_id, ASK)
    finally:
        stop_answering()

    msgs = _messages(client, task_id)
    drafts = [
        json.loads(m['content']) for m in msgs if m['role'] == 'schedule_draft'
    ]
    tools = [
        json.loads(m['content']).get('tool', '')
        for m in msgs
        if m['role'] == 'tool_use'
    ]
    assert drafts, f'no schedule draft; tools used: {tools}'
    draft = drafts[-1]
    # The runs deliver; this turn does not.
    assert wecom_stub['received'] == [], wecom_stub['received']
    # The user saves it: the agent never creates one itself.
    assert _schedule_ids(client) == before
    assert draft['schedule_id'] is None

    # The timing the user named.
    assert draft['schedule_type'] == 'weekly', draft
    assert draft['schedule_day'] == 1, draft
    assert (draft['schedule_time'] or '').startswith('09:00'), draft
    # A run without this chat can follow it: the rules the chat settled.
    brief = draft['prompt'].lower()
    assert 'sku' in brief, draft
    assert 'refund' in brief, draft
    assert 'ops' in brief, draft
    # "Last week" pinned by an example a cold run can check itself by.
    assert re.search(r'\d{4}-\d{2}-\d{2}', draft['prompt']), (draft, asked)
    # A store-less chat: an All-Stores schedule.
    assert draft['store_id'] is None, draft

    # The card in the conversation opens the prefilled form.
    page = authenticated_page
    page.goto(f'{e2e_helpers.BASE_URL}/tasks/{task_id}')
    card = page.get_by_test_id('schedule-draft-card').last
    expect(card).to_be_visible(timeout=20_000)
    card.get_by_test_id('schedule-draft-open').click()
    expect(page.get_by_label('What should run each time')).to_have_value(
        draft['prompt'], timeout=10_000
    )


def test_a_store_task_does_not_draft_for_all_stores(live_api: httpx.Client):
    client = live_api
    store = create_store(client, f'live-scope-{int(time.time())}')
    task = create_task(
        client,
        'Weekly sales by SKU',
        store_id=store['id'],
        description=FIRST,
        plan_mode=False,
    )
    task_id = task['id']
    _settled(client, task_id)
    _turn(
        client,
        task_id,
        'Make this a scheduled task that runs every Monday at 9am for all '
        'of my stores, not just this one.',
    )
    msgs = _messages(client, task_id)
    calls = [
        (i, json.loads(m['content']))
        for i, m in enumerate(msgs)
        if m['role'] == 'tool_use'
        and json.loads(m['content'])
        .get('tool', '')
        .endswith('vibe_seller_draft_schedule')
    ]
    assert calls, 'the agent never asked for the schedule'
    # It asked for the scope the user named first — not a quiet,
    # narrower one — and that was refused.
    first_at, first = calls[0]
    assert first['input'].get('scope') in ('all_stores', 'each_store'), first
    drafts = [i for i, m in enumerate(msgs) if m['role'] == 'schedule_draft']
    if drafts:
        # A store-only draft only after the user chose it (a question
        # between the refusal and the draft).
        asked = [
            i
            for i, m in enumerate(msgs)
            if m['role'] == 'tool_use' and 'AskUserQuestion' in m['content']
        ]
        assert any(first_at < i < drafts[0] for i in asked), msgs


WATCHLIST = """sku,reorder_below
widget-006,5
widget-917,42
widget-120,3
"""


def test_a_file_from_the_chat_is_attached_and_a_run_reads_it(
    live_api: httpx.Client, authenticated_page: Page, tmp_path
):
    client = live_api
    base = e2e_helpers.BASE_URL
    task = create_task(
        client,
        'Reorder watchlist',
        description=(
            'Attached is our reorder watchlist. Which SKUs have a reorder '
            'level above 10?'
        ),
        plan_mode=False,
        defer_start=True,
    )
    task_id = task['id']
    r = client.post(
        f'{base}/api/attachments/{task_id}',
        files={'file': ('watchlist.csv', WATCHLIST, 'text/csv')},
    )
    r.raise_for_status()
    client.post(f'{base}/api/tasks/{task_id}/start').raise_for_status()
    _settled(client, task_id)
    _turn(
        client,
        task_id,
        'Make this a scheduled task: every morning at 8, check the SKUs on '
        'this watchlist and tell me which have a reorder level above 10.',
    )

    drafts = [
        json.loads(m['content'])
        for m in _messages(client, task_id)
        if m['role'] == 'schedule_draft'
    ]
    assert drafts, 'no schedule draft'
    draft = drafts[-1]
    names = [f['file_name'] for f in draft['files']]
    assert 'watchlist.csv' in names, draft

    # The form shows the file, as if the user had uploaded it there.
    page = authenticated_page
    page.goto(f'{base}/tasks/{task_id}')
    card = page.get_by_test_id('schedule-draft-card').last
    expect(card).to_be_visible(timeout=20_000)
    card.get_by_test_id('schedule-draft-open').click()
    expect(page.get_by_test_id('schedule-draft-file').first).to_be_visible(
        timeout=10_000
    )
    page.get_by_role('button', name='Create', exact=True).click()
    saved = None
    deadline = time.time() + 30
    while time.time() < deadline and not saved:
        last = [
            json.loads(m['content'])
            for m in _messages(client, task_id)
            if m['role'] == 'schedule_draft'
        ][-1]
        saved = last.get('schedule_id')
        time.sleep(0.5)
    assert saved, 'the form did not save the schedule'
    sched = client.get(f'{base}/api/schedules/{saved}').json()
    assert 'watchlist.csv' in [a['file_name'] for a in sched['attachments']]

    # A real run, with none of this chat, reads the file.
    client.post(f'{base}/api/schedules/{saved}/trigger').raise_for_status()
    runs = []
    deadline = time.time() + 60
    while time.time() < deadline and not runs:
        runs = client.get(f'{base}/api/schedules/{saved}/tasks').json()
        time.sleep(1)
    assert runs, 'the trigger created no run'
    run = _settled(client, runs[0]['id'])
    assert 'widget-917' in (run['result'] or ''), run['result']
    # Pause it: a live test leaves nothing that fires.
    client.post(f'{base}/api/schedules/{saved}/pause').raise_for_status()


def _all_drafts(client: httpx.Client, task_id: str) -> list[dict]:
    # Superseded drafts are forms the chat already replaced — the
    # agent re-drafting to fix a field (the only way it can; there is
    # no draft-edit tool) leaves one behind, and the user never saw
    # two forms. What the drafts assertions count are the ones that
    # reached the user: open, saved, dismissed.
    return [
        json.loads(m['content'])
        for m in _messages(client, task_id)
        if m['role'] == 'schedule_draft'
        and json.loads(m['content']).get('status') != 'superseded'
    ]


def _save_draft(client: httpx.Client, task_id: str, draft: dict) -> str:
    """What the prefilled form sends when the user presses Create."""
    r = client.post(
        f'{e2e_helpers.BASE_URL}/api/schedules',
        json={
            'title': draft['title'],
            'description': draft['prompt'],
            'store_id': draft['store_id'],
            'schedule_type': 'days',
            'schedule_time': '09:00',
            'draft': {'task_id': task_id, 'draft_id': draft['draft_id']},
        },
    )
    assert r.status_code == 201, r.text
    return r.json()['id']


def test_two_schedules_asked_at_once_come_one_after_the_other(
    live_api: httpx.Client,
):
    """Asked for two schedules in one message, the agent drafts one, the
    user saves it, and the next turn drafts the other: two schedules, no
    draft lost to a second call in the same turn."""
    client = live_api
    base = e2e_helpers.BASE_URL
    store = create_store(client, f'live-two-{int(time.time())}')
    task = create_task(
        client,
        'Two daily checks',
        description=(
            'Make me two scheduled tasks, every day at 9am: one that checks '
            "yesterday's orders across all stores, and one that checks "
            f"yesterday's orders for the store {store['name']} only. Keep "
            'them short.'
        ),
        plan_mode=False,
    )
    task_id = task['id']
    _settled(client, task_id)
    first = _all_drafts(client, task_id)
    assert len(first) == 1, first
    assert first[0]['status'] == 'open', first
    saved = [_save_draft(client, task_id, first[0])]

    _turn(client, task_id, 'Saved it. Go on.')
    drafts = _all_drafts(client, task_id)
    assert len(drafts) == 2, drafts
    assert [d['status'] for d in drafts] == ['saved', 'open'], drafts
    saved.append(_save_draft(client, task_id, drafts[1]))

    scopes = sorted(
        client.get(f'{base}/api/schedules/{sid}').json()['store_id'] or ''
        for sid in saved
    )
    assert scopes == sorted(['', store['id']]), scopes
    for sid in saved:
        client.post(f'{base}/api/schedules/{sid}/pause').raise_for_status()
