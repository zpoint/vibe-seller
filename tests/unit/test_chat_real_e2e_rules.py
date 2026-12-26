"""Domain facts the real-store runs showed agents lacking: how tasks on
one store run, which currency a figure is in, and what a follow-up is.

They live once in the shared tool text, read by the chat bot and by
external agents.
"""

import pytest

from app.agent_mcp import tools_task_files
from app.agent_mcp.registry import tool_definitions
from app.chat_channels.mcp_text import chat_tool_definitions

pytestmark = pytest.mark.unit

BOTH = pytest.mark.parametrize(
    'definitions',
    [tool_definitions, chat_tool_definitions],
    ids=['external', 'chat'],
)


def _flat(definitions, name: str) -> str:
    entry = {d['name']: d for d in definitions}[name]
    return ' '.join(entry['description'].split())


@BOTH
def test_tasks_on_one_store_are_said_to_run_side_by_side(definitions):
    text = _flat(definitions(), 'create_task')
    assert 'side by side' in text and 'queued' in text


@BOTH
def test_a_figure_keeps_its_currency(definitions):
    # With the file an agent reads, not in the tool listing a chat's
    # brief is written from.
    text = _flat(definitions(), 'task_files')
    assert 'currency' not in text
    note = ' '.join(tools_task_files._TASK_FILES_READ_NOTE.split())
    assert 'currency' in note and 'rate' in note


@BOTH
def test_a_new_ask_is_told_apart_from_a_follow_up(definitions):
    text = _flat(definitions(), 'send_message')
    assert 'SAME request' in text and 'create_task' in text
