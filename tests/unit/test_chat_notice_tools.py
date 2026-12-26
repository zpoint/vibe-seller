"""The turns the server starts on its own can change nothing.

A chat agent once created a task while wording a failure notice.
Those turns now get a session with every state-changing tool
taken away; only the user's own messages can start or retry work.
"""

import pytest

from app.agent_mcp.registry import tool_definitions
from app.chat_channels.agent import ChatAgentSession

pytestmark = pytest.mark.unit


def _reachable(read_only: bool) -> dict[str, dict]:
    """name -> definition of each MCP tool the session's model can call."""
    session = ChatAgentSession(
        token='vst_test',
        on_task=None,
        read_only=read_only,
        session_key='k',
        prompt='',
    )
    flags = session._tool_flags()
    builtin = '' if read_only else 'CronCreate,CronDelete,CronList'
    assert flags[:2] == ['--tools', builtin], 'scheduling tools at most'
    denied = set(flags[flags.index('--disallowedTools') + 1].split(','))
    return {
        d['name']: d
        for d in tool_definitions()
        if f'mcp__vibe-seller__{d["name"]}' not in denied
    }


def test_a_notice_turn_can_only_read_tasks():
    tools = _reachable(read_only=True)
    assert set(tools) == {
        'get_pending_questions',
        'get_task',
        'task_files',
    }
    assert all(d['annotations'].get('readOnlyHint') for d in tools.values())


def test_a_users_turn_only_dispatches():
    """The control for the check above, and the chat's whole reach: no
    logs, files, settings or integrations."""
    tools = set(_reachable(read_only=False))
    # retry_task asks the user first (the server holds it).
    assert {'create_task', 'retry_task', 'send_message'} <= tools
    assert not tools & {
        'ads_api',
        'app_settings',
        'browser',
        'get_task_log',
        'integration',
        'manage_store',
        'workspace_assistant',
        'workspace_file',
    }
    assert {'create_schedule', 'list_schedules', 'run_schedule'} <= tools
    # The playbooks are an external agent's own loops, not a dispatcher's.
    assert 'guide' not in tools
    assert len(tools) == 15
