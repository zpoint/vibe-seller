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
  the refund rule and the delivery the chat settled on are in the prompt
  or its background README, and "last week" is a rule pinned by a worked
  date example, not a bare phrase a later run must guess at.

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
from tests.e2e.e2e_helpers import create_store, create_task
from tests.e2e.test_skill_save_reuse import wecom_stub  # noqa: F401

if os.environ.get('MOCK_CLI'):
    pytest.skip(
        'live schedule-draft e2e needs the real CLI (MOCK_CLI is set)',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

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
    "Refunded orders shouldn't count. Sort it highest first, and this is "
    'the table I send to the ops group every week.'
)
ASK = (
    'Great. Every Monday at 9am, do this and send the table to the ops '
    'WeCom group. Make it a scheduled task.'
)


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
    _settled(client, task_id)
    _turn(client, task_id, SECOND)
    before = _schedule_ids(client)
    _turn(client, task_id, ASK)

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
    brief = f'{draft["prompt"]}\n{draft["context"] or ""}'.lower()
    assert 'sku' in brief, draft
    assert 'refund' in brief, draft
    assert 'ops' in brief, draft
    # "Last week" pinned by an example a cold run can check itself by.
    assert re.search(r'\d{4}-\d{2}-\d{2}', draft['prompt']), draft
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
