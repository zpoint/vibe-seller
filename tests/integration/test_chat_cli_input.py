"""Nothing a chat (or the server, on its behalf) says makes the CLI read
a file or run a command.

The REAL Claude Code CLI, launched by the chat session itself, against a
fake Anthropic endpoint that records every request. Each input channel
names its own dummy file; its content must never reach the model.
"""

import http.server
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import threading

import pytest

from app.ai.claude_backend_utils import resolve_claude_binary
from app.chat_channels import agent, conversation
from app.config import VIBE_SELLER_DIR
from tests.integration.test_claude_cli_config_isolation import _Recorder

_FOUND = resolve_claude_binary()
pytestmark = [
    pytest.mark.skipif(
        not (os.path.isabs(_FOUND) or shutil.which(_FOUND)),
        reason='Claude Code CLI not installed',
    ),
    pytest.mark.skipif(sys.platform == 'win32', reason='POSIX HOME layout'),
]

TOKEN = 'vst_dummy-chat-token'
CHANNELS = (
    'history',
    'tasks',
    'note',
    'filename',
    'first',
    'followup',
    'quoted',
    'home',
    'notice',
)


@pytest.fixture
def endpoint():
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Recorder)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


@pytest.fixture
def configs(monkeypatch, tmp_path, endpoint):
    """Launch for real, contained: no workspace bootstrap, no probes, no
    real server. Returns the modes the token file had while it existed."""

    async def nothing():
        pass

    monkeypatch.setattr(
        'app.ai.workspace_assistant.workspace_manager.ensure_init', nothing
    )
    monkeypatch.setattr(
        'app.ai.workspace_assistant.download_sources.apply_agent_sources',
        lambda env: None,
    )
    monkeypatch.setattr(agent, 'BACKEND_PORT', 1)
    for name in list(os.environ):
        if name.startswith(('ANTHROPIC_', 'CLAUDE', 'MOCK_')) or (
            name.lower() in ('http_proxy', 'https_proxy', 'all_proxy')
        ):
            monkeypatch.delenv(name)
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv(
        'ANTHROPIC_BASE_URL', f'http://127.0.0.1:{endpoint.server_port}'
    )
    monkeypatch.setenv('ANTHROPIC_AUTH_TOKEN', 'dummy')
    monkeypatch.setenv('CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC', '1')
    monkeypatch.setenv('DISABLE_AUTOUPDATER', '1')

    modes: list[int] = []
    discard = agent.ChatAgentSession._discard_config

    async def recording(self):
        for path in _config_files():
            modes.append(stat.S_IMODE(path.stat().st_mode))
        await discard(self)

    monkeypatch.setattr(agent.ChatAgentSession, '_discard_config', recording)
    return modes


def _config_files() -> list[Path]:
    return list(
        (VIBE_SELLER_DIR / 'data' / 'system-prompts').glob('__chat_*.mcp.json')
    )


def _secret(channel: str) -> str:
    return f'DUMMY-CONTENT-OF-{channel}-51c9'


@pytest.mark.parametrize('layers', ['both', 'text only', 'deny only'])
async def test_no_input_channel_reads_a_file(
    configs, endpoint, tmp_path, monkeypatch, layers
):
    if layers == 'deny only':
        monkeypatch.setattr(agent, 'inert_text', lambda text: text)
    if layers == 'text only':

        def no_deny(self, env, settings):
            pass

        monkeypatch.setattr(agent.ChatAgentSession, '_adjust_env', no_deny)
    paths = {}
    for channel in CHANNELS:
        paths[channel] = tmp_path / f'{channel}.txt'
        paths[channel].write_text(_secret(channel), encoding='utf-8')

    def mention(channel: str) -> str:
        return f'see @{paths[channel]} please'

    chat = conversation.Conversation(
        binding_id='b1',
        user_id='u1',
        token=TOKEN,
        platform='fake',
        chat_id='c1',
        is_group=False,
    )
    chat.history = [{'role': 'user', 'content': mention('history')}]
    chat.notes = [mention('note')]
    chat.add_file(f'a @{paths["filename"]}', b'a,b\n')

    async def on_task(_task_id):
        pass

    try:
        for text, tasks in (
            (mention('first'), mention('tasks')),
            (mention('followup'), ''),
            (f'@"{paths["quoted"]}"', ''),
            ('see @~/home.txt', ''),
        ):
            turn = await chat.ask(
                text, profile_id='chat-test', on_task=on_task, tasks=tasks
            )
            assert turn.outcome == 'ok', turn
        notice = await chat.word_notice(
            mention('notice'), profile_id='chat-test'
        )
        assert notice.outcome == 'ok', notice
    finally:
        await chat.close()

    sent = json.dumps(endpoint.requests, ensure_ascii=False)
    # Every channel did reach the model, as text.
    for channel in CHANNELS:
        assert f'{channel}.txt' in sent, channel
    leaked = [c for c in CHANNELS if _secret(c) in sent]
    assert not leaked, f'file content reached the model via {leaked}'


async def test_a_leading_slash_is_text_and_the_token_file_is_gone(
    configs, endpoint
):
    chat = conversation.Conversation(
        binding_id='b2',
        user_id='u1',
        token=TOKEN,
        platform='fake',
        chat_id='c2',
        is_group=False,
    )

    async def on_task(_task_id):
        pass

    try:
        turn = await chat.ask(
            '/context', profile_id='chat-test', on_task=on_task
        )
        # The session is still up: the file went at its start, not its end.
        assert chat.session.running
        assert _config_files() == []
    finally:
        await chat.close()
    assert turn.outcome == 'ok'
    # Run as a command, ``/context`` answers without asking the model.
    assert '/context' in json.dumps(endpoint.requests)
    assert configs == [0o600]
    holders = [
        str(path)
        for path in VIBE_SELLER_DIR.rglob('*')
        if path.is_file() and TOKEN.encode() in path.read_bytes()
    ]
    assert holders == []


async def test_the_real_cli_resumes_and_compacts_a_chat(configs, endpoint):
    """A new process (as after a restart) continues the conversation, and
    ``/compact`` sent by the server compacts it, on a non-Claude [1m]
    model. Another chat is given none of it."""

    async def on_task(_task_id):
        pass

    def chat_of(chat_id: str) -> conversation.Conversation:
        return conversation.Conversation(
            binding_id=f'r-{chat_id}',
            user_id='u1',
            token=TOKEN,
            platform='fake',
            chat_id=chat_id,
            is_group=False,
        )

    async def turn(chat, text: str, resume: str = '') -> str:
        result = await chat.ask(
            text, profile_id='chat-test', on_task=on_task, resume=resume
        )
        assert result.outcome == 'ok', result
        return chat.session.cli_session_id

    def sent_since(start: int) -> str:
        return json.dumps(endpoint.requests[start:], ensure_ascii=False)

    first = chat_of('c1')
    session_id = await turn(first, 'remember the word kestrel')
    await first.close()
    assert session_id

    mark = len(endpoint.requests)
    later = chat_of('c1')
    assert await turn(later, 'what was the word?', session_id) == session_id
    assert 'kestrel' in sent_since(mark), 'the conversation was resumed'
    await later.close()

    session = agent.new_session(
        later.key,
        token=TOKEN,
        profile_id='chat-test',
        history=[],
        on_task=on_task,
        is_group=False,
        resume=session_id,
    )
    try:
        assert await session.compact(), 'no compact boundary'
    finally:
        await session.stop()

    mark = len(endpoint.requests)
    other = chat_of('c2')
    await turn(other, 'hello')
    assert 'kestrel' not in sent_since(mark)
    await other.close()

    lost = chat_of('c3')
    fresh = await turn(lost, 'hello', '00000000-0000-0000-0000-000000000000')
    assert fresh, 'an unknown session id starts over'
    await lost.close()
