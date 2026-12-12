"""``e2e_helpers.agent_bash_commands`` reads commands, never prose.

The bug this pins: the package-sources e2e asserted "the agent
installed with uv, not bare pip" by substring-scanning RAW server-log
lines — and an AGENT_DEBUG line carries the agent's THINKING too, so
a model that spelled ``pip install …`` in prose while its hands typed
``uv pip install`` failed the test (PR #472, worker gw7). The
intention — judge what the agent RAN — now goes through the
structured ``tool_use`` blocks; these tests keep the detector reading
only those.
"""

import json

import pytest

from tests.e2e.e2e_helpers import agent_bash_commands

pytestmark = pytest.mark.unit

PREFIX = 'ba5ffe5d'


def _debug_line(prefix: str, content: list) -> str:
    """One AGENT_DEBUG assistant-event line, as the server writes it."""
    event = {
        'type': 'assistant',
        'message': {'id': 'msg_1', 'role': 'assistant', 'content': content},
    }
    return (
        '2026-12-12 06:10:41,590 app.ai.claude_backend_stream INFO '
        f'AGENT_DEBUG [{prefix}] event={json.dumps(event)}'
    )


def test_thinking_prose_mentioning_pip_is_not_a_command():
    """The observed failure: prose spelled `pip install`, the command
    was `uv pip install` — the prose must not read as a bare-pip run."""
    line = _debug_line(
        PREFIX,
        [
            {
                'type': 'thinking',
                'thinking': 'zxing-cpp is small: `pip install zxing-cpp`.',
            },
            {
                'type': 'tool_use',
                'name': 'Bash',
                'input': {'command': 'uv pip install zxing-cpp'},
            },
        ],
    )
    commands = agent_bash_commands(line, PREFIX)
    assert commands == ['uv pip install zxing-cpp']


def test_bash_commands_are_collected_in_order_for_that_task_only():
    other = _debug_line(
        'ffffffff',
        [
            {
                'type': 'tool_use',
                'name': 'Bash',
                'input': {'command': 'pip install segno'},
            }
        ],
    )
    ours = _debug_line(
        PREFIX,
        [
            {
                'type': 'tool_use',
                'name': 'Bash',
                'input': {'command': 'uv pip install segno'},
            },
            {
                'type': 'tool_use',
                'name': 'Write',
                'input': {'file_path': 'x', 'content': 'pip install no'},
            },
            {
                'type': 'tool_use',
                'name': 'Bash',
                'input': {'command': 'python3 make_qr.py'},
            },
        ],
    )
    commands = agent_bash_commands(f'{other}\n{ours}', PREFIX)
    assert commands == ['uv pip install segno', 'python3 make_qr.py']


def test_unparseable_and_non_event_lines_are_skipped():
    lines = '\n'.join([
        f'2026-12-12 06:10:31,301 INFO AGENT_DEBUG [{PREFIX}] '
        'stdin={"type": "user", "message": {"content": "pip install"}}',
        f'AGENT_DEBUG [{PREFIX}] event={{"unterminated json',
        f'AGENT_DEBUG [{PREFIX}] event={json.dumps({"type": "result"})}',
    ])
    assert agent_bash_commands(lines, PREFIX) == []


def test_empty_input_or_non_string_command_is_ignored():
    line = _debug_line(
        PREFIX,
        [
            {'type': 'tool_use', 'name': 'Bash', 'input': {}},
            {'type': 'tool_use', 'name': 'Bash', 'input': None},
            'plain string content block',
        ],
    )
    assert agent_bash_commands(line, PREFIX) == []
