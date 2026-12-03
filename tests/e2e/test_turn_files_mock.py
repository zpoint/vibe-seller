"""E2E (mock CLI): each turn shows the files it handed to the user.

Runs in the e2e-mock-cli job (no model credits) on a server this module
owns. The mock CLI writes a markdown summary, a CSV and a PNG and
records its answer through the REAL ``vibe_seller_set_task_result``
with ``files``, so the whole pipeline is exercised: stdio MCP → API
(snapshot copy) → backend stream (``files`` row after the turn's
result) → DB → UI.

Three turns: the first attaches one file, the second two, the third
none. Every turn rewrites all three files, so turn 1's CSV is
overwritten on disk by the time the page is reloaded. After the
reload, each turn's cards sit under its own result; the CSV and the
markdown previews render, the image thumbnail loads, and turn 1's CSV
still downloads with turn 1's bytes.
"""

import json
import os
from pathlib import Path
import time

import httpx
from playwright.sync_api import Page, expect
import pytest

from tests.e2e import e2e_helpers
from tests.e2e.e2e_helpers import create_store, create_task, login_client
from tests.e2e.own_server import owned_agent_stack

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the turn-files mock e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

TERMINAL_S = 120


def turn_csv(tag: str) -> str:
    # The same text tests/e2e/mock_cli.py writes for that turn.
    rows = '\n'.join(f'widget-{i:03d},{tag},{i}' for i in range(30))
    return f'sku,turn,qty\n{rows}\n'


@pytest.fixture(scope='module')
def files_server(tmp_path_factory):
    with owned_agent_stack(
        tmp_path_factory, 'turn-files-mock', env={'MOCK_CLI': MOCK_CLI}
    ) as server:
        yield server


@pytest.fixture
def api(files_server):
    client = httpx.Client(timeout=60)
    login_client(client, files_server.base_url)
    client.patch(
        f'{files_server.base_url}/api/auth/me/profile',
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


def _turn(client: httpx.Client, base: str, task_id: str, text: str):
    r = client.post(
        f'{base}/api/tasks/{task_id}/messages', json={'content': text}
    )
    assert r.status_code == 200, r.text
    # Leave the old 'completed' behind before polling for the new one.
    deadline = time.time() + 30
    while time.time() < deadline:
        status = client.get(f'{base}/api/tasks/{task_id}').json()['status']
        if status != 'completed':
            break
        time.sleep(0.5)
    _done(client, task_id)


def _rows(client: httpx.Client, base: str, task_id: str) -> list[list]:
    """Each ``files`` row's entries, checking it follows a result."""
    msgs = client.get(f'{base}/api/tasks/{task_id}/messages').json()
    out = []
    for i, m in enumerate(msgs):
        if m['role'] == 'files':
            assert msgs[i - 1]['role'] == 'result', [x['role'] for x in msgs]
            out.append(json.loads(m['content']))
    return out


def test_each_turn_shows_its_own_files(
    files_server, api, authenticated_page: Page
):
    base = files_server.base_url
    store = create_store(api, f'turn-files-{int(time.time())}')
    task = create_task(
        api,
        'Sales export',
        store_id=store['id'],
        description='[[MOCK_TURN_FILES:t1:csv]] export the sales',
        profile_id=e2e_helpers.DEFAULT_PROFILE_ID,
    )
    task_id = task['id']
    _done(api, task_id)
    _turn(api, base, task_id, '[[MOCK_TURN_FILES:t2:md,png]] add a chart')
    _turn(api, base, task_id, '[[MOCK_TURN_FILES:t3:]] thanks')

    rows = _rows(api, base, task_id)
    assert [[f['name'] for f in r] for r in rows] == [
        ['sales.csv'],
        ['summary.md', 'chart.png'],
    ]
    csv1 = rows[0][0]
    # Turn 3 rewrote the workspace CSV; turn 1's card keeps its copy.
    live = api.get(f'{base}/api/tasks/{task_id}/files/sales.csv')
    assert live.text == turn_csv('t3')
    r = api.get(f'{base}{csv1["url"]}')
    assert r.status_code == 200
    assert r.text == turn_csv('t1')
    # The copies stay out of the generated-files list.
    listed = api.get(f'{base}/api/tasks/{task_id}/files').json()
    assert not [f for f in listed if '.turn-files' in f['name']], listed

    page = authenticated_page
    page.goto(f'{base}/stores/{store["id"]}/tasks/{task_id}')
    groups = page.get_by_test_id('turn-files')
    expect(groups).to_have_count(2, timeout=20_000)
    first, second = groups.nth(0), groups.nth(1)
    # Like the reports, only the latest answer's files open by default;
    # turn 3 made none, so both fold to their names until clicked.
    expect(first).to_contain_text('sales.csv')
    expect(second).to_contain_text('summary.md, chart.png')
    expect(first.get_by_test_id('turn-file')).to_have_count(0)
    first.get_by_role('button').first.click()
    second.get_by_role('button').first.click()
    expect(first.get_by_test_id('turn-file')).to_have_count(1)
    expect(second.get_by_test_id('turn-file')).to_have_count(2)

    # Turn 1's cards come before turn 2's question, turn 2's after it.
    ask2 = page.get_by_text('add a chart').first
    before = first.evaluate(
        '(g, q) => !!(g.compareDocumentPosition(q) & 4)', ask2.element_handle()
    )
    after = second.evaluate(
        '(g, q) => !!(q.compareDocumentPosition(g) & 4)', ask2.element_handle()
    )
    assert before and after

    # CSV preview: turn 1's rows, even though the file now says t3.
    table = first.get_by_test_id('turn-file-table')
    expect(table.get_by_role('cell', name='widget-000')).to_be_visible()
    expect(table.get_by_role('cell', name='t1').first).to_be_visible()

    # Markdown preview, folded, then opened.
    md = second.get_by_test_id('turn-file-md')
    expect(md.get_by_role('heading', name='Summary t2')).to_be_visible()
    second.get_by_role('button', name='Show more').click()
    expect(md.get_by_text('point 11 of t2')).to_be_visible()

    # The image thumbnail loads.
    thumb = second.get_by_test_id('turn-file-thumb')
    expect(thumb).to_be_visible()
    page.wait_for_function(
        '(img) => img.complete && img.naturalWidth > 0',
        arg=thumb.element_handle(),
        timeout=10_000,
    )

    # Downloading turn 1's CSV gets turn 1's bytes.
    with page.expect_download() as dl:
        first.get_by_test_id('turn-file-download').click()
    assert Path(dl.value.path()).read_text() == turn_csv('t1')
