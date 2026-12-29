"""The launch argv must name real files the ONE thread hop wrote.

Brief #14d: a scripted edit dropped ``build_launch_artifacts`` from an
``asyncio.to_thread(...)`` call and the workspace assistant's launch
died with ``TypeError: 'str' object is not callable`` — in CI, because
no test ran ``WorkspaceAssistantSession.start()`` far enough to build
its command. Both session launches are run here to the spawn boundary
(the subprocess spawn is faked) and their ``--append-system-prompt-file``
/ ``--settings`` flags must name files that exist and
carry the right bytes. Those files are written by the one
``asyncio.to_thread`` hop, so a lost function argument fails HERE
instead of in production.
"""

import asyncio
import json
from pathlib import Path

import pytest

from app.ai import launch_artifacts
from app.ai.claude_backend import AgentSession, ProfileManager
from app.ai.workspace_assistant import WorkspaceAgentSession
from app.chat_channels.agent import ChatAgentSession
from app.config import DOWNLOADS_DIR
from app.workspace.manager import workspace_manager

pytestmark = pytest.mark.unit


class _Spawned(Exception):
    """Raised by the fake spawn: start() has built its full argv."""


async def _async_noop(*_a, **_kw):
    return None


def _flag(cmd: list[str], name: str) -> Path:
    assert name in cmd, f'{name} missing from argv: {cmd}'
    return Path(cmd[cmd.index(name) + 1])


def _prepare(monkeypatch, tmp_path):
    """Everything OUTSIDE the hop is faked; the hop itself runs real."""
    captured: list[tuple] = []

    async def fake_exec(*cmd, **kw):
        captured.append((list(cmd), kw))
        raise _Spawned

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', fake_exec)
    monkeypatch.setenv('MOCK_CLI', '')
    # Launch artifacts land under the patched home, never the real one.
    monkeypatch.setattr('app.ai.claude_backend_utils.VIBE_SELLER_DIR', tmp_path)
    monkeypatch.setattr(
        workspace_manager, 'ensure_init', _async_noop, raising=False
    )
    monkeypatch.setattr(
        ProfileManager, 'get_env_for_profile', staticmethod(lambda _p: {})
    )
    # The venv/guard wiring reads the real home; its own tests pin it.
    seen: list = []
    monkeypatch.setattr(
        launch_artifacts,
        'apply_agent_venv_path',
        lambda env, slug: seen.append(slug),
    )
    return captured


def _assert_common_argv(cmd: list[str], system_prompt: str) -> None:
    prompt_file = _flag(cmd, '--append-system-prompt-file')
    assert prompt_file.is_file()
    assert prompt_file.read_text(encoding='utf-8') == system_prompt
    settings_file = _flag(cmd, '--settings')
    settings = json.loads(settings_file.read_text(encoding='utf-8'))
    assert settings['disableAutoMode'] == 'disable'
    assert settings['useAutoModeDuringPlan'] is False


def test_the_task_launch_argv_names_the_hops_files(tmp_path, monkeypatch):
    captured = _prepare(monkeypatch, tmp_path)
    task_dir = tmp_path / 'task'
    task_dir.mkdir()
    session = AgentSession(
        task_id='launch-argv',
        prompt='do the thing',
        system_prompt_extra='SYS PROMPT',
        mode='auto',
        task_dir=task_dir,
    )
    session._register_vibe_seller_mcp = _async_noop

    with pytest.raises(_Spawned):
        asyncio.run(session.start())

    ((cmd, _kw),) = captured
    _assert_common_argv(cmd, 'SYS PROMPT')
    # No product-defined agent types are registered.
    assert '--agents' not in cmd


def test_the_workspace_launch_argv_names_the_hops_files(tmp_path, monkeypatch):
    captured = _prepare(monkeypatch, tmp_path)
    session = WorkspaceAgentSession(
        session_key='ws-launch-argv',
        prompt='hello',
        system_prompt_extra='WS SYS PROMPT',
    )

    with pytest.raises(_Spawned):
        asyncio.run(session.start())

    ((cmd, _kw),) = captured
    _assert_common_argv(cmd, 'WS SYS PROMPT')
    assert '--agents' not in cmd


def test_the_workspace_assistant_spawns_the_binary_tasks_use(
    tmp_path, monkeypatch
):
    """Observed in CI: task agents ran, the workspace assistant failed to
    start with FileNotFoundError — it spawned a bare ``claude`` found on
    PATH, while the CLI is installed project-locally (node_modules), the
    path tasks resolve. One resolution for every agent this app starts."""
    captured = _prepare(monkeypatch, tmp_path)
    monkeypatch.setattr(
        'app.ai.workspace_assistant.resolve_claude_binary',
        lambda: '/opt/vibe/node_modules/.bin/claude',
    )
    session = WorkspaceAgentSession(
        session_key='ws-binary',
        prompt='hello',
        system_prompt_extra='',
    )

    with pytest.raises(_Spawned):
        asyncio.run(session.start())

    ((cmd, _kw),) = captured
    assert cmd[0] == '/opt/vibe/node_modules/.bin/claude', cmd[:2]


def test_the_task_launch_env_exports_resolved_downloads_dir(
    tmp_path, monkeypatch
):
    """VIBE_STORE_DOWNLOADS rides the agent env, RESOLVED for this
    server's home — the machine-readable channel skills reference
    instead of a hardcoded default-home path (which sent a live agent
    into another server's home on a multi-home machine)."""
    captured = _prepare(monkeypatch, tmp_path)
    task_dir = tmp_path / 'task'
    task_dir.mkdir()
    session = AgentSession(
        task_id='dl-env',
        prompt='do the thing',
        store_slug='acme',
        mode='auto',
        task_dir=task_dir,
    )
    session._register_vibe_seller_mcp = _async_noop

    with pytest.raises(_Spawned):
        asyncio.run(session.start())

    ((cmd, kw),) = captured
    env = kw['env']
    assert env['VIBE_STORE_DOWNLOADS'] == str(DOWNLOADS_DIR / 'acme')
    assert env['VIBE_TASK_ID'] == 'dl-env'


def test_no_store_launch_env_has_no_downloads_var(tmp_path, monkeypatch):
    """A no-store (orchestrator) session gets no store downloads var —
    there is no store folder to name."""
    captured = _prepare(monkeypatch, tmp_path)
    task_dir = tmp_path / 'task'
    task_dir.mkdir()
    session = AgentSession(
        task_id='no-store-dl-env',
        prompt='do the thing',
        mode='auto',
        task_dir=task_dir,
    )
    session._register_vibe_seller_mcp = _async_noop

    with pytest.raises(_Spawned):
        asyncio.run(session.start())

    ((cmd, kw),) = captured
    assert 'VIBE_STORE_DOWNLOADS' not in kw['env']


def test_a_chat_mock_launch_gets_its_mcp_config_and_the_assistant_none(
    tmp_path, monkeypatch
):
    """The chat session's scripted (MOCK_CLI) agent calls the product's
    MCP tools, so its launch carries the same per-session --mcp-config
    the real CLI gets. The workspace assistant's scripted launch calls
    no tool and keeps none."""
    captured = _prepare(monkeypatch, tmp_path)
    monkeypatch.setattr(
        'app.ai.workspace_assistant.apply_model_path', _async_noop
    )
    monkeypatch.setenv('MOCK_CLI', 'tests/e2e/mock_cli.py')

    async def nothing(_task_id: str) -> None:
        return None

    chat = ChatAgentSession(
        token='vst_test',
        on_task=nothing,
        session_key='__chat_launch__',
        prompt='hello',
    )
    with pytest.raises(_Spawned):
        asyncio.run(chat.start())
    ((chat_cmd, _kw),) = captured
    config_path = _flag(chat_cmd, '--mcp-config')
    config = json.loads(config_path.read_text(encoding='utf-8'))
    server = config['mcpServers']['vibe-seller']
    assert server['url'].endswith('/api/mcp')
    assert server['headers']['Authorization'] == 'Bearer vst_test'
    assert server['headers']['x-vibe-chat'] == '__chat_launch__'

    captured.clear()
    assistant = WorkspaceAgentSession(
        session_key='ws-mock-launch',
        prompt='hello',
        system_prompt_extra='WS SYS PROMPT',
    )
    with pytest.raises(_Spawned):
        asyncio.run(assistant.start())
    ((ws_cmd, _kw),) = captured
    assert '--mcp-config' not in ws_cmd
