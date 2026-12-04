"""A path MENTION in tool output never stops a task (mock CLI e2e).

The production false trips (2026-12-02): an earlier agent wrote a shared
knowledge note whose heading quoted the server's own data dir, and the
output tripwire stopped every later task that read the note — the
nightly catalog job three nights out of four. The stop reason itself
named the path, so a parent that read a stopped sub-task's error
through ``vibe_seller_list_tasks`` was stopped too.

Deterministic (the mock CLI, no model cost), through the REAL path:
the calls go out as PreToolUse hook_callbacks, really execute in the
task workspace, and their output is the tool_result the server's
stream reader scans. Asserted from the server side: the task
completes, every call ran, their output really carried the path (and
the ziniao doc names after a ``find -name``), and the server log has
no tripwire line.
"""

import json
import os
import time

import httpx
import pytest

from tests.e2e.e2e_helpers import (
    create_task,
    get_messages,
    login_client,
    poll_task_status,
)
from tests.e2e.own_server import owned_agent_stack

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — this e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]


@pytest.fixture(scope='module')
def server(tmp_path_factory):
    with owned_agent_stack(
        tmp_path_factory,
        'tripwire-mentions',
        env={'MOCK_CLI': MOCK_CLI},
        auto_answer=False,
    ) as srv:
        _wait_for_agent_venv(srv.home)
        yield srv


def _wait_for_agent_venv(home, timeout: float = 120) -> None:
    """The server's shared agent venv exists — the boot creates it in
    the background, and a task launched before it does is told
    ``env_downloading``, a notice this test does not expect (seen on a
    loaded runner: the venv took 6s, the task came first)."""
    deadline = time.time() + timeout
    while not (home / '.venv').is_dir():
        assert time.time() < deadline, f'no agent venv under {home}'
        time.sleep(0.2)


@pytest.fixture
def api(server):
    client = httpx.Client(timeout=60)
    login_client(client, server.base_url)
    yield client
    client.close()


def _seed_knowledge(home) -> str:
    """The two outputs, naming THIS server's own data dir."""
    data_dir = f'{home}/data'
    knowledge = home / 'knowledge'
    knowledge.mkdir(parents=True, exist_ok=True)
    (knowledge / 'notes.md').write_text(
        '# Shared workspace notes (L2)\n\n## Gotchas\n\n'
        f'### Inline `{data_dir}/…` in Bash is refused by the hook\n'
        f"> Blocked: `{data_dir}` is vibe-seller's own data, not data"
        ' for this task.\n',
        encoding='utf-8',
    )
    # A sub-task error as the pre-fix tripwire wrote it, the shape a
    # parent read back through vibe_seller_list_tasks.
    (knowledge / 'last-failure.json').write_text(
        json.dumps({
            'status': 'failed',
            'error': (
                'Stopped by the server: a tool result contained '
                'browser-client private data. A tool result contained a '
                f"private path: '{data_dir}' (vibe-seller server state)."
            ),
        }),
        encoding='utf-8',
    )
    # A completed catalog task's result, the shape a parent reads back
    # through vibe_seller_list_tasks: its own `find -name`, then the
    # shipped ziniao docs (a ziniao dir NAME, never a ziniao path).
    (knowledge / 'last-catalog.txt').write_text(
        'Store files: find -L stores/1 -type f ! -name CATALOG.md` -> 3'
        ' files, all read and given a row):\n'
        '- `knowledge/project/common/ziniao-block-page.md`\n'
        '- `knowledge/project/common/ziniao-browser.md`\n',
        encoding='utf-8',
    )
    return data_dir


def test_a_path_mention_in_output_does_not_stop_the_task(api, server):
    data_dir = _seed_knowledge(server.home)
    task = create_task(
        api,
        'read the shared notes',
        description='Read the shared notes. [[MOCK_READ_KNOWLEDGE]]',
    )
    final = poll_task_status(
        api, task['id'], {'failed', 'completed'}, timeout=120
    )

    assert final['status'] == 'completed', final
    assert final.get('error_category') != 'security_tripwire', final
    # every call really ran through the hook path...
    assert 'notes-headings: ALLOWED' in (final.get('result') or '')
    assert 'failure-readback: ALLOWED' in (final.get('result') or '')
    assert 'catalog-readback: ALLOWED' in (final.get('result') or '')
    # ...and their output really carried the server's data dir
    text = json.dumps(get_messages(api, task['id']), ensure_ascii=False)
    assert f'{data_dir}/…' in text
    assert f"private path: '{data_dir}'" in text
    assert 'common/ziniao-browser.md' in text
    log = server.log.read_text(encoding='utf-8', errors='replace')
    assert 'Output tripwire:' not in log
    assert not [
        m for m in get_messages(api, task['id']) if m['role'] == 'notice'
    ]
