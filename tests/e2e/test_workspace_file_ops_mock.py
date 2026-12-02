"""A task agent's workspace file tools, end to end (mock CLI e2e).

Production (Nov–Dec 2026): the agent's only write tool replaced a file
whole, so agents meaning to add a few lines rewrote a 1,700-line shared
note with just their new section. Deterministic (the mock CLI, no model
cost), through the REAL path: the calls go out over the real stdio MCP
server to the real routes, and the ``rm`` through the real PreToolUse
hook. Asserted from the server side: the note ends up as the seed,
edited once, plus the appended lesson — the empty write, the emptying
deletion and the ``rm`` changed nothing.
"""

import os

import httpx
import pytest

from tests.e2e.e2e_helpers import create_task, login_client, poll_task_status
from tests.e2e.own_server import owned_agent_stack

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — this e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

SEED = '# Shared workspace notes\n\n## Gotchas\n\nmargin: 40\n'


@pytest.fixture(scope='module')
def server(tmp_path_factory):
    with owned_agent_stack(
        tmp_path_factory,
        'workspace-file-ops',
        env={'MOCK_CLI': MOCK_CLI},
        auto_answer=False,
    ) as srv:
        yield srv


@pytest.fixture
def api(server):
    client = httpx.Client(timeout=60)
    login_client(client, server.base_url)
    yield client
    client.close()


def test_the_file_tools_change_only_what_they_name(api, server):
    notes = server.home / 'knowledge' / 'notes.md'
    notes.parent.mkdir(parents=True, exist_ok=True)
    notes.write_text(SEED, encoding='utf-8')

    task = create_task(
        api,
        'update the shared notes',
        description='Update the shared notes. [[MOCK_WORKSPACE_FILE_OPS]]',
    )
    final = poll_task_status(
        api, task['id'], {'failed', 'completed'}, timeout=120
    )
    result = final.get('result') or ''

    assert final['status'] == 'completed', final
    for verdict in (
        'append: OK',
        'write-empty: REFUSED',
        'edit: OK',
        'delete-all: REFUSED',
        'rm-notes: DENIED',
    ):
        assert verdict in result, (verdict, result)
    assert notes.read_text(encoding='utf-8') == (
        SEED.replace('margin: 40', 'margin: 35')
        + '### Case log\nUse /cu/case-lobby.\n'
    )
