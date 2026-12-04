"""E2E (mock CLI): every turn keeps its own answer, and a parent's
answer is written by its own agent.

Runs in the e2e-mock-cli job (no model credits) on a server this module
owns. The mock CLI records reports through the REAL in-task MCP tool
and spawns sub-tasks through it, so both rules are checked through the
whole pipeline: stdio MCP → API → backend stream → DB → UI.

* T1 (API + UI): a task answers two questions in two turns, each
  recording a report with a table from a workspace file. After a
  reload, BOTH reports' tables are on the page: the latest open, the
  earlier one behind its title (one click). Before the fix each
  turn's transcript kept only the agent's one-line closing text, and
  ``task.result`` held only the latest report, so the first report's
  table was gone from the page for good.
* T2 (API): a no-store parent spawns two store sub-tasks. When both
  have ended, the parent's agent is woken with their outcomes and
  writes the answer. Before the fix the server overwrote the parent's
  result with a ✓/✗ list and the parent's agent never ran again.
"""

import os
import re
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
        'MOCK_CLI not set — the turn-results mock e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

TERMINAL_S = 120
SPAWN = '[[MOCK_SPAWN_SUBTASKS]]'


def _report(tag: str) -> str:
    # The same text tests/e2e/mock_cli.py writes and records.
    return (
        f'# Report {tag}\n\n'
        '| metric | value |\n|---|---|\n'
        f'| {tag}-cell | 42 |\n'
    )


@pytest.fixture(scope='module')
def turn_server(tmp_path_factory):
    with owned_agent_stack(
        tmp_path_factory, 'turn-results-mock', env={'MOCK_CLI': MOCK_CLI}
    ) as server:
        yield server


@pytest.fixture
def api(turn_server):
    client = httpx.Client(timeout=60)
    login_client(client, turn_server.base_url)
    client.patch(
        f'{turn_server.base_url}/api/auth/me/profile',
        json={'plan_mode_default': False},
    ).raise_for_status()
    yield client
    client.close()


def _results(client: httpx.Client, base: str, task_id: str) -> list[str]:
    msgs = client.get(f'{base}/api/tasks/{task_id}/messages').json()
    return [str(m['content']) for m in msgs if m['role'] == 'result']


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


def _follow_up(client: httpx.Client, base: str, task_id: str, text: str):
    r = client.post(
        f'{base}/api/tasks/{task_id}/messages', json={'content': text}
    )
    assert r.status_code == 200, r.text
    # Leave the old 'completed' behind before polling for the new one.
    deadline = time.time() + 30
    while time.time() < deadline:
        if client.get(f'{base}/api/tasks/{task_id}').json()['status'] != (
            'completed'
        ):
            return
        time.sleep(0.5)


class TestT1EachTurnKeepsItsReport:
    def test_both_reports_survive_a_reload(
        self, turn_server, api, authenticated_page: Page
    ):
        base = turn_server.base_url
        store = create_store(api, f'turns-{int(time.time())}')
        task = create_task(
            api,
            'Monthly profit',
            store_id=store['id'],
            description='[[MOCK_RECORD_REPORT:first]] profit by store',
            profile_id=e2e_helpers.DEFAULT_PROFILE_ID,
        )
        task_id = task['id']
        _done(api, task_id)

        _follow_up(api, base, task_id, '[[MOCK_RECORD_REPORT:second]] fees')
        done = _done(api, task_id)
        assert done['result'].strip() == _report('second').strip()

        # Each turn's transcript holds the report it recorded, not the
        # closing line that only pointed at the file.
        results = [r.strip() for r in _results(api, base, task_id)]
        assert results == [
            _report('first').strip(),
            _report('second').strip(),
        ], results

        page = authenticated_page
        page.goto(f'{base}/stores/{store["id"]}/tasks/{task_id}')

        def cell(tag: str):
            return page.get_by_role('cell', name=f'{tag}-cell', exact=True)

        # The latest report is open; the earlier one is folded to its
        # title and opens on click, its table intact.
        expect(cell('second')).to_be_visible(timeout=20_000)
        expect(cell('first')).to_have_count(0)
        page.get_by_text('Report first', exact=True).click()
        expect(cell('first')).to_be_visible(timeout=20_000)

        # Each report is its card's own text: the declared report file is
        # not listed again under the card (no row, no second rendering).
        cards = page.get_by_test_id('result-card')
        expect(cards).to_have_count(2)
        for n in range(2):
            expect(cards.nth(n).get_by_test_id('turn-file-row')).to_have_count(
                0
            )
            expect(cards.nth(n)).not_to_have_attribute(
                'data-file-count', re.compile('.')
            )

        # The working files are one line until opened.
        files = page.get_by_role(
            'button', name=re.compile('files the AI made while working')
        )
        expect(files).to_have_attribute('aria-expanded', 'false')
        # The transcript names the file too; this is the file list's link.
        link = page.locator(
            f'a[href="/api/tasks/{task_id}/files/report-first.md"]'
        )
        expect(link).to_have_count(0)
        files.click()
        expect(link).to_be_visible()


class TestT2ParentWritesTheAnswer:
    def test_the_parent_is_woken_with_its_subtasks_results(
        self, turn_server, api
    ):
        base = turn_server.base_url
        sa = create_store(api, f'parent-a-{int(time.time())}')['id']
        sb = create_store(api, f'parent-b-{int(time.time())}')['id']
        task = create_task(
            api,
            'Split per store',
            description=f'{SPAWN} stores: {sa},{sb}',
            profile_id=e2e_helpers.DEFAULT_PROFILE_ID,
        )
        parent_id = task['id']

        parent = _done(api, parent_id)
        kids = api.get(
            f'{base}/api/tasks', params={'parent_task_id': parent_id}
        ).json()
        assert {k['store_id'] for k in kids} == {sa, sb}
        assert all(k['status'] == 'completed' for k in kids), kids

        summary = 'SUMMARY: 2 sub-task(s) done, 0 failed.'
        assert parent['result'] == summary
        results = _results(api, base, parent_id)
        # The turn that delegated keeps its own answer; the summary
        # turn's answer follows it.
        assert len(results) == 2, results
        assert 'SPAWN[' in results[0]
        assert results[1] == summary
