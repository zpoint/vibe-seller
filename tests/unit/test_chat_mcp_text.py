"""What the MCP endpoint says to the chat bot's session.

Every domain fact lives ONCE in the shared MCP instructions and tool
descriptions — what external agents read. The chat is the same text
composed with the capability fragments of its client profile
(``app.agent_mcp.capabilities.CHAT``): no full rewritten copies. These
tests pin that composition, the F-8 guarantee (the chat is never told
about a tool it does not have), and that importing the chat text
module first has no import cycle.
"""

from pathlib import Path
import re
import subprocess
import sys

import pytest

from app.agent_mcp.capabilities import CHAT, EXTERNAL
from app.agent_mcp.lifecycle import TASK_STATUS_MEANINGS
from app.agent_mcp.registry import tool_definitions
from app.chat_channels.agent import DISPATCH_TOOLS
from app.chat_channels.mcp_text import CHAT_INSTRUCTIONS, chat_tool_definitions
from app.prompts import CHAT_CHANNEL_PROMPT
from app.task_states import TaskStatus

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]


def _by_name(definitions):
    return {d['name']: d for d in definitions}


def test_the_chat_serves_the_same_tool_set():
    shared = [d['name'] for d in tool_definitions()]
    chat = [d['name'] for d in chat_tool_definitions()]
    assert chat == shared


def _argument(definitions, tool: str, name: str) -> str:
    entry = _by_name(definitions)[tool]
    return entry['inputSchema']['properties'][name]['description']


def test_domain_facts_are_the_same_text_for_both_audiences():
    """The parts true for every client are one text; only what a client
    can do changes a description."""
    shared = tool_definitions()
    chat = chat_tool_definitions()
    paragraphs = [
        _by_name(d)['create_task']['description'].split('\n\n')[1:]
        for d in (shared, chat)
    ]
    assert paragraphs[0] and paragraphs[0] == paragraphs[1]
    brief = [_argument(d, 'create_task', 'description') for d in (shared, chat)]
    assert brief[0] == brief[1]


def test_a_chat_has_no_bytes_to_encode():
    """Its files are staged by the server: the base64 argument is not
    offered to it, and staged ids are."""
    shared = _by_name(tool_definitions())
    chat = _by_name(chat_tool_definitions())
    for tool in ('create_task', 'send_message', 'create_schedule'):
        offered = chat[tool]['inputSchema']['properties']
        assert 'attachments' not in offered
        assert 'attachment_uploads' in offered
        assert 'attachments' in shared[tool]['inputSchema']['properties']


def test_external_definitions_are_unchanged_by_the_chat_variant():
    before = tool_definitions()
    chat_tool_definitions()
    after = tool_definitions()
    shared = _by_name(after)
    assert 'wait_task' in shared['create_task']['description']
    assert 'save_to_disk' in shared['task_files']['description']
    for entry in before:
        assert shared[entry['name']]['description'] == entry['description']
        assert shared[entry['name']]['inputSchema'] == entry['inputSchema']


def test_a_pending_task_is_not_described_as_waiting():
    """An ack said "queued" for a task that started within a second."""
    pending = TASK_STATUS_MEANINGS[TaskStatus.PENDING]
    assert 'not started yet' not in pending
    assert 'starts at once' in pending


def test_a_next_action_the_chat_cannot_take_is_not_named():
    every = ['wait_task', 'stop_task', 'delete_task', 'get_task']
    assert CHAT.usable(every) == ['stop_task', 'get_task']
    assert EXTERNAL.usable(every) == every


def test_chat_instructions_stay_short():
    assert len(CHAT_INSTRUCTIONS) <= 2048
    assert 'create_task' in CHAT_INSTRUCTIONS


def _mentions_tool(text: str, tool: str) -> bool:
    """Whether *text* tells the reader about the tool *tool*."""
    if tool in ('browser', 'integration'):
        # Ordinary English in store data / setup prose ("browser
        # backend", "integrations"); a tool reference is backticked or
        # a call instruction.
        return bool(
            re.search(
                rf'(`{tool}`|\b(?:call|use|try)\s+(?:the\s+)?{tool}\b)',
                text,
            )
        )
    return bool(
        re.search(rf'(?<![A-Za-z0-9_]){re.escape(tool)}(?![A-Za-z0-9_])', text)
    )


def _chat_visible_text() -> str:
    chat = _by_name(chat_tool_definitions())
    texts = [CHAT_INSTRUCTIONS, CHAT_CHANNEL_PROMPT]
    for name in sorted(DISPATCH_TOOLS):
        entry = chat[name]
        texts.append(entry['description'])
        for spec in entry['inputSchema'].get('properties', {}).values():
            if isinstance(spec, dict):
                texts.append(str(spec.get('description', '')))
                for item in (
                    (spec.get('items') or {}).get('properties', {}).values()
                ):
                    if isinstance(item, dict):
                        texts.append(str(item.get('description', '')))
    return '\n'.join(texts)


def test_f8_the_chat_is_never_told_about_tools_it_does_not_have():
    """F-8: every surface the chat's model reads — the MCP
    instructions, the tool descriptions of its dispatch set and the
    chat prompt — names only tools the chat has."""
    names = [d['name'] for d in tool_definitions()]
    absent = [name for name in names if name not in DISPATCH_TOOLS]
    assert absent, 'the dispatch set must be a proper subset'
    text = _chat_visible_text()
    found = [name for name in absent if _mentions_tool(text, name)]
    assert found == []


def test_the_chat_dispatcher_is_not_given_the_playbooks():
    """The playbooks are an external agent's own loop (a shell, waiting
    on a task, setting Vibe Seller up); a dispatcher's rules are its
    instructions and tool descriptions, and reading an external flow
    leaked its words into task briefs."""
    assert 'guide' not in DISPATCH_TOOLS
    assert 'guide' not in CHAT_INSTRUCTIONS
    assert 'guide' not in _chat_visible_text()


def test_a_named_period_keeps_the_users_words_with_the_asked_date():
    """The store defines its own periods; the brief carries the user's
    period words and the date it was asked, not a converted range."""
    brief = _argument(tool_definitions(), 'create_task', 'description')
    assert 'Keep a period the user named in their own words' in brief
    assert 'with the date it was asked' in brief
    assert 'Resolve relative dates' not in brief
    prompt = ' '.join(CHAT_CHANNEL_PROMPT.split())
    assert "Brief: yesterday's sales, asked 2026-12-01" in prompt
    assert 'Brief: last month, asked 2026-12-01' in prompt
    assert 'Brief: sales for 2026-11-30' not in prompt
    assert 'last month (2026-11)' not in prompt


def test_the_task_list_note_says_an_earlier_list_misses_newer_tasks():
    """A list_tasks result read earlier in the chat is not the list now."""
    prompt = ' '.join(CHAT_CHANNEL_PROMPT.split())
    assert (
        'When the user names a task you have not seen, call `list_tasks` in '
        'this turn (then `get_task` on the match) before concluding there is '
        'no such task' in prompt
    )
    assert (
        'a list read earlier only shows the tasks that existed then' in prompt
    )
    assert 'so look one up (`list_tasks`, then `get_task`)' not in prompt


def test_the_unrelated_reply_rule_says_who_reports_tasks():
    """The chat is told Vibe Seller reports tasks itself, so a reply
    about something else is only its answer."""
    prompt = ' '.join(CHAT_CHANNEL_PROMPT.split())
    assert (
        'A reply is about the message it answers: Vibe Seller reports every '
        "task's progress and result into the chat itself, so a message about "
        'anything else gets only its answer.' in prompt
    )
    assert 'the tasks reach the user by themselves' not in prompt


def test_importing_the_chat_text_module_first_has_no_cycle():
    """`import app.chat_channels.mcp_text` used to fail: mcp_text ->
    agent_mcp.registry -> agent_mcp/__init__ -> router -> mcp_text."""
    result = subprocess.run(
        [
            sys.executable,
            '-c',
            'import app.chat_channels.mcp_text as m; '
            'print(len(m.CHAT_INSTRUCTIONS))',
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        encoding='utf-8',
    )
    assert result.returncode == 0, result.stderr
    assert int(result.stdout.strip()) <= 2048
    assert CHAT.waits is False
