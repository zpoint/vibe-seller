"""The shell side of "a system file is never deleted by an agent".

The server refuses an agent write that would delete or empty a system
file (app/workspace/agent_files.py); the PreToolUse chain refuses the
same through Bash: rm / unlink / shred / truncate / mv naming one, a
``>`` that would overwrite one (``>>`` appends and stays allowed), and
removing a directory that holds them.
"""

import pytest

from app.ai.system_file_guard import system_file_shell_deny
from app.ai.tool_call_guards import tool_call_deny

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    'cmd',
    [
        'rm knowledge/notes.md',
        'rm -f /srv/vs-home/knowledge/notes.md',
        'cd /tmp && rm stores/acme/notes.md',
        'mv knowledge/notes.md /tmp/x',
        'truncate -s 0 stores/acme/STORE.md',
        'echo test > knowledge/notes.md',
        ': > stores/acme/metadata.json',
        'echo x 1> knowledge/CATALOG.md',
        'rm -rf stores/acme',
        'rm -rf knowledge/',
        'mv stores/acme /tmp/',
    ],
)
def test_refused(cmd):
    reason = system_file_shell_deny('Bash', {'command': cmd})
    assert reason and 'vibe_seller_append_workspace_file' in reason, cmd


@pytest.mark.parametrize(
    'cmd',
    [
        'cat >> knowledge/notes.md <<EOF\nx\nEOF',
        "grep -n '^#' knowledge/notes.md",
        'cat knowledge/notes.md > /tmp/copy.md',
        'rm stores/acme/old-report.md',
        'rm store-data/acme/notes.md',
        'rm -rf stores/acme/tmp',
        'rm -rf store-data/acme',
        'git checkout abc -- knowledge/notes.md',
        'echo "see knowledge/notes.md" > /tmp/x.txt',
    ],
)
def test_allowed(cmd):
    assert system_file_shell_deny('Bash', {'command': cmd}) is None, cmd


def test_only_bash():
    assert (
        system_file_shell_deny('Read', {'file_path': 'knowledge/notes.md'})
        is None
    )


def test_the_pretooluse_chain_refuses_it():
    class _S:
        task_id = 't'

    reason = tool_call_deny(
        _S(),
        {
            'tool_name': 'Bash',
            'tool_input': {'command': 'rm knowledge/notes.md'},
            'tool_use_id': 'u1',
        },
    )
    assert reason and 'system files' in reason
