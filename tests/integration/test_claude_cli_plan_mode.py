"""The mock CLI refuses ExitPlanMode exactly when the real CLI does.

Every mock-tier plan test trusts the mock to behave like Claude Code.
Both are launched with the same permission mode here: the real binary
against a fake Anthropic endpoint whose "model" calls ExitPlanMode
(no model credits), the mock on its own script.
"""

import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

import pytest

from app.ai.claude_backend_utils import (
    permission_mode_for_agent,
    resolve_claude_binary,
)

MOCK_CLI = Path(__file__).resolve().parents[1] / 'e2e' / 'mock_cli.py'
REFUSAL = 'You are not in plan mode'


def _claude_bin() -> str | None:
    found = resolve_claude_binary()
    return found if os.path.isabs(found) or shutil.which(found) else None


CLAUDE = _claude_bin()
pytestmark = pytest.mark.skipif(sys.platform == 'win32', reason='POSIX HOME')


def _events(message: dict, block: dict, delta: dict, stop: str) -> bytes:
    events = [
        {'type': 'message_start', 'message': message},
        {'type': 'content_block_start', 'index': 0, 'content_block': block},
        {'type': 'content_block_delta', 'index': 0, 'delta': delta},
        {'type': 'content_block_stop', 'index': 0},
        {
            'type': 'message_delta',
            'delta': {'stop_reason': stop, 'stop_sequence': None},
            'usage': {'output_tokens': 1},
        },
        {'type': 'message_stop'},
    ]
    return ''.join(
        f'event: {e["type"]}\ndata: {json.dumps(e)}\n\n' for e in events
    ).encode()


class _CallsExitPlanMode(http.server.BaseHTTPRequestHandler):
    """A model that calls ExitPlanMode once, then says it is done."""

    def log_message(self, *a):
        pass

    def _send(self, body: bytes, ctype: str = 'application/json'):
        self.send_response(200)
        self.send_header('content-type', ctype)
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(b'{}')

    def do_POST(self):
        length = int(self.headers.get('content-length') or 0)
        body = json.loads(self.rfile.read(length) or b'{}')
        if 'count_tokens' in self.path:
            self._send(b'{"input_tokens": 1}')
            return
        message = {
            'id': 'msg_fake',
            'type': 'message',
            'role': 'assistant',
            'model': body.get('model', 'fake'),
            'content': [],
            'stop_reason': None,
            'stop_sequence': None,
            'usage': {'input_tokens': 1, 'output_tokens': 1},
        }
        if not body.get('stream'):
            message['content'] = [{'type': 'text', 'text': 'OK'}]
            message['stop_reason'] = 'end_turn'
            self._send(json.dumps(message).encode())
            return
        answered = 'tool_result' in json.dumps(body.get('messages', []))
        if body.get('tools') and not answered:
            sse = _events(
                message,
                {
                    'type': 'tool_use',
                    'id': 'toolu_1',
                    'name': 'ExitPlanMode',
                    'input': {},
                },
                {
                    'type': 'input_json_delta',
                    'partial_json': json.dumps({'plan': '1. Look'}),
                },
                'tool_use',
            )
        else:
            sse = _events(
                message,
                {'type': 'text', 'text': ''},
                {'type': 'text_delta', 'text': 'OK'},
                'end_turn',
            )
        self._send(sse, 'text/event-stream')


@pytest.fixture
def endpoint():
    server = http.server.ThreadingHTTPServer(
        ('127.0.0.1', 0), _CallsExitPlanMode
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{server.server_address[1]}'
    server.shutdown()


def _tool_results(argv: list[str], env: dict, cwd: Path) -> str:
    """Run one turn; every tool_result's text, as the server reads it."""
    run = subprocess.run(
        argv,
        input=json.dumps({
            'type': 'user',
            'message': {'role': 'user', 'content': 'plan it'},
        })
        + '\n',
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=90,
    )
    events = [json.loads(line) for line in run.stdout.splitlines() if line]
    assert any(e.get('type') == 'result' for e in events), run.stderr
    return json.dumps([
        e['message']['content'] for e in events if e.get('type') == 'user'
    ])


@pytest.mark.skipif(CLAUDE is None, reason='Claude Code CLI not installed')
def test_the_real_cli_refuses_outside_plan_mode(endpoint, tmp_path):
    env = {
        'PATH': os.environ['PATH'],
        'HOME': str(tmp_path),
        'ANTHROPIC_BASE_URL': endpoint,
        'ANTHROPIC_AUTH_TOKEN': 'fake',
        'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1',
        'NO_PROXY': '127.0.0.1',
    }
    results = _tool_results(
        [
            CLAUDE,
            '-p',
            '--output-format',
            'stream-json',
            '--input-format',
            'stream-json',
            '--verbose',
            '--permission-mode',
            permission_mode_for_agent('execute'),
            '--permission-prompt-tool',
            'stdio',
        ],
        env,
        tmp_path,
    )
    assert REFUSAL in results


def test_the_mock_cli_refuses_outside_plan_mode(tmp_path):
    results = _tool_results(
        [
            sys.executable,
            str(MOCK_CLI),
            # The flow that submits a plan, in a session that may not.
            '--mode=plan_then_execute',
            '--permission-mode',
            permission_mode_for_agent('execute'),
        ],
        {**os.environ, 'MOCK_CLI_SCENARIO': '{"delay": 0}'},
        tmp_path,
    )
    assert REFUSAL in results
