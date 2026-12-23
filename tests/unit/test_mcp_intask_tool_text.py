"""The in-task MCP tools describe themselves the way a new colleague
would need: purpose first, plain case, no history, and no pointer to a
tool the reader does not have.

Anthropic's tool-writing guidance asks for descriptions written for a
new hire, with implicit context made explicit; capitals are the tell
of a reason that was not trusted to land on its own, and a tool's past
names are nothing the agent needs to use it.
"""

import json
import re
from unittest.mock import AsyncMock, patch

import pytest

from app.ai.workspace_assistant import ASSISTANT_SKILL_TOOLS
from app.mcp_server import handle_tool_call
from app.mcp_tool_schemas import TOOLS
from app.prompts import WORKSPACE_ASSISTANT_PROMPT

pytestmark = pytest.mark.unit

# Acronyms and fixed tokens that are spelled in capitals by nature.
_ACRONYMS = {
    'API',
    'GET',
    'HTML',
    'IANA',
    'ISO',
    'JSON',
    'PDF',
    'POST',
    'ROAS',
    'URL',
    'YAML',
    'YYYY',
}
# File names (CHANGES.tsv, SKILL.md) and env vars ($VIBE_STORE_DOWNLOADS)
# are names, not emphasis.
_NAMES = re.compile(
    r'\$[A-Z_]+|[\w./<>-]*\.(?:md|tsv|json|txt|py|csv|png|zip|gz|skill)\b'
)
_TOOL_NAME = re.compile(r'vibe_seller_[a-z_]+')


def _texts(node):
    """Every description in a tool: its own and its parameters'."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == 'description' and isinstance(value, str):
                yield value
            else:
                yield from _texts(value)
    elif isinstance(node, list):
        for value in node:
            yield from _texts(value)


def _tool(name: str) -> dict:
    return next(t for t in TOOLS if t['name'] == name)


@pytest.mark.parametrize('tool', TOOLS, ids=lambda t: t['name'])
def test_no_all_caps_emphasis(tool):
    shouted = set()
    for text in _texts(tool):
        words = re.findall(r'\b[A-Z]{3,}\b', _NAMES.sub('', text))
        shouted |= set(words) - _ACRONYMS
    assert not shouted, f'{tool["name"]}: all-caps emphasis {shouted}'


@pytest.mark.parametrize('tool', TOOLS, ids=lambda t: t['name'])
def test_no_history_in_the_contract(tool):
    for text in _texts(tool):
        assert 'Formerly' not in text, tool['name']
        assert 'calls written before' not in text, tool['name']


@pytest.mark.parametrize('tool', TOOLS, ids=lambda t: t['name'])
def test_every_tool_says_what_it_is_for(tool):
    """A one-line label ("Create a new task in Vibe Seller") says
    neither when to use the tool nor what it takes or returns."""
    assert len(tool['description']) >= 150, tool['name']


def test_write_tool_example_paths_are_writable():
    """``store-data/<slug>/ads/`` is server-owned (the write route
    refuses it); the write tool names the tool that owns it instead of
    offering a path there as an example."""
    desc = _tool('vibe_seller_write_workspace_file')['description']
    assert not re.search(r'"store-data/[^"]*/ads/', desc)
    assert 'vibe_seller_sync_ad_tables' in desc


def test_skill_tools_divide_the_work():
    """A one-passage change goes to edit_skill, not a SKILL.md retype."""
    save = _tool('vibe_seller_save_skill')['description']
    listing = _tool('vibe_seller_list_skills')['description']
    assert 'vibe_seller_edit_skill' in save
    assert 'vibe_seller_import_skill' in save
    assert 'vibe_seller_edit_skill' in listing


def test_assistant_has_every_tool_its_text_points_to():
    """The workspace assistant sees only its allowlist; a description
    or prompt line pointing it at a tool outside that list sends it to
    a tool it does not have."""
    allowed = set(ASSISTANT_SKILL_TOOLS.split(','))
    texts = [WORKSPACE_ASSISTANT_PROMPT]
    for name in allowed:
        texts.extend(_texts(_tool(name)))
    named = {m for text in texts for m in _TOOL_NAME.findall(text)}
    assert named <= allowed, sorted(named - allowed)


async def test_send_chat_file_passes_the_task_for_relative_paths():
    """A workspace-relative path is resolved in this task's workspace,
    so the call carries the task id."""
    with (
        patch.dict('app.mcp_server._config', {'task_id': 't-9'}),
        patch(
            'app.mcp_server.call_api',
            new_callable=AsyncMock,
            return_value={'ok': True},
        ) as api,
    ):
        out = await handle_tool_call(
            'vibe_seller_send_chat_file',
            {'bot_id': 'b1', 'path': 'reports/r.xlsx'},
        )

    assert not out.get('isError')
    assert json.loads(out['content'][0]['text']) == {'ok': True}
    api.assert_awaited_once_with(
        'POST',
        '/api/chat-bots/b1/send-file',
        {'path': 'reports/r.xlsx', 'task_id': 't-9'},
    )
