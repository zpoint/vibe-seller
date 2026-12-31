"""A local model endpoint for tests that run the REAL Claude Code CLI.

Speaks enough of the Messages API for a text turn, records every
request, and can fail the way a provider does (``mode``).
"""

import contextlib
import http.server
import json
import re
import socket
import struct
import threading

#: What the test plants in the conversation, and what the endpoint
#: answers when a request carries it.
CODEWORD = 'PELICAN-42'
KNOWN = f'the word is {CODEWORD}'
UNKNOWN = 'no idea'

#: An attached picture named in a prompt: the endpoint opens it first.
_UPLOAD = re.compile(r'/[^"\s\\]*/uploads/photo\.png')
_PICTURE = b'"type":"image"'


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, body: bytes, ctype: str = 'application/json', status=200):
        self.send_response(status)
        self.send_header('content-type', ctype)
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, kind: str, message: str):
        error = {'type': 'error', 'error': {'type': kind, 'message': message}}
        self._send(json.dumps(error).encode(), status=status)

    def do_GET(self):
        self._send(b'{}')

    def do_HEAD(self):
        self._send(b'')

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('content-length') or 0))
        body = json.loads(raw or b'{}')
        if '/v1/messages' not in self.path:
            self._error(404, 'not_found_error', 'not a model request')
            return
        if 'count_tokens' in self.path:
            self._send(b'{"input_tokens": 1}')
            return
        endpoint: Endpoint = self.server.endpoint
        messages = body.get('messages') or []
        request = {
            'key': (self.headers.get('authorization') or '').split(' ')[-1],
            'text': raw.decode(),
            # The model's own earlier turns, replayed: a resumed session.
            'replayed': any(m.get('role') == 'assistant' for m in messages),
        }
        endpoint.requests.append(request)
        if endpoint.mode == 'refuses_history' and request['replayed']:
            self._error(
                400,
                'invalid_request_error',
                'messages.1.content.0: Invalid `signature` in `thinking` block',
            )
        elif endpoint.mode == 'refuses_images' and _PICTURE in raw:
            self._error(
                400,
                'invalid_request_error',
                'Input contains a modality not supported by this model',
            )
        elif endpoint.mode == 'refuses_all':
            self._error(400, 'invalid_request_error', 'model does not exist')
        elif endpoint.mode == 'dead':
            # A reset, which every OS reports at once; a closed port is
            # silently dropped on some (WSL's mirrored network).
            linger = struct.pack('ii', 1, 0)
            self.connection.setsockopt(
                socket.SOL_SOCKET, socket.SO_LINGER, linger
            )
            self.close_connection = True
            self.connection.close()
        elif endpoint.mode == 'no_credit':
            self._error(402, 'billing_error', 'Insufficient Balance')
        else:
            text = KNOWN if CODEWORD in request['text'] else UNKNOWN
            upload = _UPLOAD.search(request['text'])
            read = upload and not request['replayed'] and body.get('tools')
            self._answer(
                body,
                text,
                len(endpoint.requests),
                opens=upload[0] if read else '',
            )

    def _answer(self, body: dict, text: str, number: int, opens: str = ''):
        """Answer *text*, or first open the picture *opens*."""
        message = {
            'id': f'msg_fake_{number}',
            'type': 'message',
            'role': 'assistant',
            'model': body.get('model', 'fake'),
            'content': [],
            'stop_reason': None,
            'stop_sequence': None,
            'usage': {'input_tokens': 1, 'output_tokens': 1},
        }
        if not body.get('stream'):
            message['content'] = [{'type': 'text', 'text': text}]
            message['stop_reason'] = 'end_turn'
            self._send(json.dumps(message).encode())
            return
        block = {'type': 'text', 'text': ''}
        delta = {'type': 'text_delta', 'text': text}
        if opens:
            tool = {'type': 'tool_use', 'id': 'toolu_fake', 'name': 'Read'}
            block = {**tool, 'input': {}}
            path = json.dumps({'file_path': opens})
            delta = {'type': 'input_json_delta', 'partial_json': path}
        stop = 'tool_use' if opens else 'end_turn'
        events = [
            {'type': 'message_start', 'message': message},
            {
                'type': 'content_block_start',
                'index': 0,
                'content_block': block,
            },
            {
                'type': 'content_block_delta',
                'index': 0,
                'delta': delta,
            },
            {'type': 'content_block_stop', 'index': 0},
            {
                'type': 'message_delta',
                'delta': {'stop_reason': stop, 'stop_sequence': None},
                'usage': {'output_tokens': 1},
            },
            {'type': 'message_stop'},
        ]
        sse = ''.join(
            f'event: {e["type"]}\ndata: {json.dumps(e)}\n\n' for e in events
        )
        self._send(sse.encode(), 'text/event-stream')


class Endpoint:
    """One fake provider. ``mode``: ``ok``, ``refuses_history`` (400 on a
    replayed conversation only), ``refuses_images``, ``refuses_all``,
    ``no_credit``, ``dead`` (the connection is reset)."""

    def __init__(self, server: http.server.ThreadingHTTPServer):
        self.url = f'http://127.0.0.1:{server.server_port}'
        self.mode = 'ok'
        self.requests: list[dict] = []

    def profile_env(
        self, key: str = 'key-1', model: str = 'fake-model'
    ) -> dict:
        return {
            'ANTHROPIC_BASE_URL': self.url,
            'ANTHROPIC_AUTH_TOKEN': key,
            'ANTHROPIC_MODEL': model,
            'ANTHROPIC_SMALL_FAST_MODEL': model,
            'CLAUDE_CODE_AUTO_COMPACT_WINDOW': '200000',
            'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1',
            'DISABLE_AUTOUPDATER': '1',
        }

    def about(self, marker: str) -> list[dict]:
        """The requests whose text carries *marker*."""
        return [r for r in self.requests if marker in r['text']]


@contextlib.contextmanager
def serve():
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
    server.endpoint = Endpoint(server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.endpoint
    finally:
        server.shutdown()
        server.server_close()
