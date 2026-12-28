"""The REAL Claude Code CLI for a chat across days: every turn carries
the current date, a lost transcript falls back to the inlined history,
and a [1m] non-Claude model auto-compacts headless when the profile
sets CLAUDE_CODE_AUTO_COMPACT_WINDOW.

No model credits: a local HTTP server answers /v1/messages and records
the requests.
"""

from datetime import datetime
import http.server
import json
import os
import shutil
import sys
import threading

import pytest

from app.ai.claude_backend_utils import resolve_claude_binary
from app.chat_channels import agent, conversation

_FOUND = resolve_claude_binary()
pytestmark = [
    pytest.mark.skipif(
        not (os.path.isabs(_FOUND) or shutil.which(_FOUND)),
        reason='Claude Code CLI not installed',
    ),
    pytest.mark.skipif(sys.platform == 'win32', reason='POSIX HOME layout'),
]

TOKEN = 'vst_dummy-chat-token'


class _Recorder(http.server.BaseHTTPRequestHandler):
    """Answers every Messages request with OK; the server carries the
    usage the CLI sees (to cross its auto-compact threshold)."""

    def log_message(self, *args):
        pass

    def _send(self, body: bytes, ctype: str):
        self.send_response(200)
        self.send_header('content-type', ctype)
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(b'{}', 'application/json')

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('content-length') or 0))
        try:
            body = json.loads(raw)
        except ValueError:
            body = {}
        self.server.requests.append({'path': self.path, 'body': body})
        if 'count_tokens' in self.path:
            self._send(b'{"input_tokens": 1}', 'application/json')
            return
        usage = {
            'input_tokens': 1,
            'output_tokens': 1,
            **getattr(self.server, 'usage', {}),
        }
        msg = {
            'id': f'msg_fake_{len(self.server.requests)}',
            'type': 'message',
            'role': 'assistant',
            'model': body.get('model', 'fake'),
            'content': [],
            'stop_reason': None,
            'stop_sequence': None,
            'usage': usage,
        }
        if not body.get('stream'):
            msg['content'] = [{'type': 'text', 'text': 'OK'}]
            msg['stop_reason'] = 'end_turn'
            self._send(json.dumps(msg).encode(), 'application/json')
            return
        events = [
            {'type': 'message_start', 'message': msg},
            {
                'type': 'content_block_start',
                'index': 0,
                'content_block': {'type': 'text', 'text': ''},
            },
            {
                'type': 'content_block_delta',
                'index': 0,
                'delta': {'type': 'text_delta', 'text': 'OK'},
            },
            {'type': 'content_block_stop', 'index': 0},
            {
                'type': 'message_delta',
                'delta': {'stop_reason': 'end_turn', 'stop_sequence': None},
                'usage': {'output_tokens': 1},
            },
            {'type': 'message_stop'},
        ]
        sse = ''.join(
            f'event: {e["type"]}\ndata: {json.dumps(e)}\n\n' for e in events
        )
        self._send(sse.encode(), 'text/event-stream')


@pytest.fixture
def endpoint():
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Recorder)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


@pytest.fixture
def cli_env(monkeypatch, tmp_path, endpoint):
    """Contained real launches: no workspace bootstrap, no probes, no
    real server; the fake endpoint answers."""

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
    return endpoint


async def _on_task(_task_id):
    pass


def _chat(chat_id: str) -> conversation.Conversation:
    return conversation.Conversation(
        binding_id='b1',
        user_id='u1',
        token=TOKEN,
        platform='fake',
        chat_id=chat_id,
        is_group=False,
    )


def _texts(request: dict) -> str:
    """Every text block of one request body."""
    body = request['body']
    parts = [json.dumps(body.get('system') or [], ensure_ascii=False)]
    for message in body.get('messages') or []:
        content = message.get('content')
        if isinstance(content, str):
            parts.append(content)
        else:
            parts.append(json.dumps(content, ensure_ascii=False))
    return '\n'.join(parts)


async def test_every_turn_carries_the_date_and_a_lost_transcript_keeps_its_history(
    cli_env, endpoint
):
    """(1) A resumed turn — days after the first — is told the current
    date again, not the one the CLI wrote into the first message. (2) A
    session id whose transcript is gone starts over with the inlined
    recent turns, so the agent still knows the chat."""
    today = datetime.now().strftime('%Y-%m-%d')
    first = _chat('idle-date')
    try:
        turn = await first.ask(
            'remember the word kestrel',
            profile_id='chat-test',
            on_task=_on_task,
        )
        assert turn.outcome == 'ok', turn
        session_id = first.session.cli_session_id
    finally:
        await first.close()
    assert session_id
    first_sent = _texts(endpoint.requests[-1])
    assert '[Vibe Seller] Current date and time:' in first_sent
    assert today in first_sent

    mark = len(endpoint.requests)
    later = _chat('idle-date')
    later.history = [
        {'role': 'user', 'content': 'remember the word kestrel'},
        {'role': 'assistant', 'content': 'OK'},
    ]
    try:
        turn = await later.ask(
            'what was the word?',
            profile_id='chat-test',
            on_task=_on_task,
            resume=session_id,
        )
        assert turn.outcome == 'ok', turn
    finally:
        await later.close()
    resumed = _texts(endpoint.requests[-1])
    assert 'kestrel' in resumed, 'the transcript was resumed'
    assert '[Vibe Seller] Current date and time:' in resumed
    assert today in resumed

    lost = _chat('idle-date')
    lost.history = [
        {'role': 'user', 'content': 'remember the word kestrel'},
        {'role': 'assistant', 'content': 'OK'},
    ]
    mark = len(endpoint.requests)
    try:
        turn = await lost.ask(
            'and the word again?',
            profile_id='chat-test',
            on_task=_on_task,
            resume='00000000-0000-0000-0000-000000000000',
        )
        assert turn.outcome == 'ok', turn
        assert lost.session.cli_session_id
    finally:
        await lost.close()
    sent = _texts(endpoint.requests[-1])
    assert 'Earlier in this chat' in sent and 'kestrel' in sent
    assert len(endpoint.requests) > mark


async def test_headless_auto_compact_for_a_1m_model_with_a_small_window(
    cli_env, endpoint, monkeypatch
):
    """A constantly active chat never idles: on a [1m] non-Claude model
    with CLAUDE_CODE_AUTO_COMPACT_WINDOW set, the CLI compacts by itself
    when the context crosses the window, and the chat keeps answering."""
    monkeypatch.setenv('ANTHROPIC_MODEL', 'fake-model[1m]')
    monkeypatch.setenv('CLAUDE_CODE_AUTO_COMPACT_WINDOW', '100000')
    endpoint.usage = {'input_tokens': 95_000}
    chat = _chat('always-active')
    try:
        for text in ('one', 'two', 'three', 'four'):
            turn = await chat.ask(
                text, profile_id='chat-test', on_task=_on_task
            )
            assert turn.outcome == 'ok', (text, turn)
        assert chat.session._compacted, 'the CLI emitted no compact boundary'
        assert chat.last_context_tokens, 'the stream usage reached the meter'
    finally:
        await chat.close()
