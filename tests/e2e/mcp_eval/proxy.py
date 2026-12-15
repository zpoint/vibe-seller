"""The recording + fault-injection proxy in front of ``/api/mcp``.

A harness-owned reverse proxy, not product code. Every JSON-RPC
request/response pair that crosses it is written to a JSONL log —
that log is the ground truth every metric is computed from — and the
R-case faults are applied here, so the SAME fault condition hits the
base and the new server.

Fault philosophy (fixed with the coordinator): cause the REAL
condition wherever possible and let each server answer in its own
native error format — the question the eval answers is "does the new
error contract make agents recover where today's prose does not", so
a synthesised payload on the base server would measure nothing.

- R1 is a real condition: the task finishes before its file exists
  (the harness drops the file in late), so ``task_files`` genuinely
  finds nothing yet on both servers.
- R2 rewrites the first ``create_task``'s ``store_id`` to an integer
  — genuinely off-schema on both servers, each answering natively.
- R4 renames ``limit`` to the removed ``messages_limit`` on the first
  ``get_task_log`` — base rejects it natively, new's grace path
  accepts it natively.
- R3 causes a real browser failure on the store; only if that proves
  un-controllable does ``ReplaceResponse`` replay a captured answer.

Each record notes whether the request was rewritten and exactly what
answer the server gave (raw text plus the parsed error ``code`` when
the text is the structured JSON), so a run report can show which
format each server answered in.
"""

from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time

import httpx


class RewriteFirst:
    """Rewrite the first *times* calls to *tool* (the R2/R4 shape).

    *rewrite* receives the call's ``arguments`` dict and mutates or
    replaces it; returning None leaves the call untouched (the fault
    does not apply, e.g. the tool was never called with the argument
    the fault targets). A rewrite is recorded, never hidden.
    """

    def __init__(
        self, tool: str, rewrite: Callable[[dict], dict | None], times: int = 1
    ):
        self.tool = tool
        self.rewrite = rewrite
        self.times = times
        self.used = 0

    def apply(self, tool: str, arguments: dict) -> dict | None:
        if tool != self.tool or self.used >= self.times:
            return None
        rewritten = self.rewrite(arguments)
        if rewritten is None:
            return None
        self.used += 1
        return rewritten


class ReplaceResponse:
    """Replace the answer for the first *times* calls to *tool*.

    *payload* receives ``(tool, arguments, server_answer)`` and returns
    the JSON-RPC ``result`` object to answer with instead, or None to
    pass the server's answer through. Used only where a real condition
    cannot be caused (R3's fallback).
    """

    def __init__(
        self,
        tool: str,
        payload: Callable[[str, dict, dict], dict | None],
        times: int = 1,
    ):
        self.tool = tool
        self.payload = payload
        self.times = times
        self.used = 0

    def apply(self, tool: str, arguments: dict, answer: dict) -> dict | None:
        if tool != self.tool or self.used >= self.times:
            return None
        replacement = self.payload(tool, arguments, answer)
        if replacement is None:
            return None
        self.used += 1
        return replacement


def parsed_error_code(text: str) -> str | None:
    """The ``code`` of a structured error text, when it is one."""
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(parsed, dict) and isinstance(parsed.get('code'), str):
        return parsed['code']
    return None


class McpProxy:
    """One proxy in front of one server's ``/api/mcp``.

    Usage::

        proxy = McpProxy(server.base_url, log_path)
        proxy.start()  # listens on 127.0.0.1:<free port>
        ...  # point the client at proxy.mcp_url()
        proxy.set_turn(2)  # the harness numbers client turns
        proxy.stop()
    """

    def __init__(self, target_base_url: str, log_path, faults=()):
        self.target = target_base_url.rstrip('/') + '/api/mcp'
        self.log_path = log_path
        self.faults = list(faults)
        self.turn = 1
        self.client_name = None
        self._lock = threading.Lock()
        self._records: list[dict] = []
        self._http = httpx.Client(timeout=300.0)
        self._server = None
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # silence the default stderr
                pass

            def _forward(self, method: str, body: bytes | None):
                headers = {}
                auth = self.headers.get('Authorization')
                if auth:
                    headers['Authorization'] = auth
                if body is not None:
                    headers['Content-Type'] = 'application/json'
                resp = proxy._http.request(
                    method, proxy.target, content=body, headers=headers
                )
                return resp

            def do_POST(self):  # noqa: N802 — BaseHTTPRequestHandler API
                length = int(self.headers.get('Content-Length') or 0)
                body = self.rfile.read(length) if length else b''
                with proxy._lock:
                    if not proxy.client_name:
                        # Hermes's handshake rides its probe POST (no
                        # initialize line lands in the log): the
                        # User-Agent still names the client.
                        agent = self.headers.get('User-Agent', '')
                        if agent:
                            proxy.client_name = agent.split('/')[0]
                answer_status, answer_body = self._exchange(body)
                self.send_response(answer_status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(answer_body)))
                self.end_headers()
                self.wfile.write(answer_body)

            def do_GET(self):  # noqa: N802 — the endpoint answers 405
                resp = self._forward('GET', None)
                self._relay(resp, with_body=True)

            def do_HEAD(self):  # noqa: N802 — the endpoint answers 404
                # Forwarded unchanged, status and headers: a client's
                # preflight probe must see exactly what the server
                # answers. Without this, BaseHTTPRequestHandler's
                # default answered 501 with an HTML body — which
                # Hermes 0.19's preflight rightly rejected, and the
                # session then ran with no MCP tools at all.
                resp = self._forward('HEAD', None)
                self._relay(resp, with_body=False)

            def _relay(self, resp, with_body: bool) -> None:
                """Answer with the server's status and headers as they
                are — a transparent proxy asserts nothing of its own."""
                self.send_response(resp.status_code)
                for name in ('Content-Type', 'Allow', 'Cache-Control'):
                    value = resp.headers.get(name)
                    if value:
                        self.send_header(name, value)
                if with_body:
                    data = resp.content
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self.send_header('Content-Length', '0')
                    self.end_headers()

            def _exchange(self, body: bytes) -> tuple[int, bytes]:
                """One request/response pair: apply faults, record."""
                started = time.time()
                try:
                    message = json.loads(body)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    message = None
                method = None
                tool = None
                arguments: dict = {}
                rewritten = False
                if isinstance(message, dict):
                    method = message.get('method')
                    if method == 'initialize':
                        name = (
                            (message.get('params') or {})
                            .get('clientInfo', {})
                            .get('name')
                        )
                        with proxy._lock:
                            if name:
                                proxy.client_name = name
                    if method == 'tools/call':
                        params = message.get('params') or {}
                        tool = params.get('name')
                        raw_args = params.get('arguments')
                        arguments = (
                            raw_args if isinstance(raw_args, dict) else {}
                        )
                        for fault in proxy.faults:
                            if isinstance(fault, RewriteFirst):
                                new_args = fault.apply(tool, dict(arguments))
                                if new_args is not None:
                                    arguments = new_args
                                    rewritten = True
                                    params['arguments'] = new_args
                        body = json.dumps(message).encode('utf-8')
                resp = self._forward('POST', body)
                answer = None
                try:
                    answer = json.loads(resp.content)
                except (json.JSONDecodeError, ValueError):
                    pass
                if (
                    method == 'tools/call'
                    and isinstance(answer, dict)
                    and isinstance(answer.get('result'), dict)
                ):
                    result = answer['result']
                    for fault in proxy.faults:
                        if isinstance(fault, ReplaceResponse):
                            replacement = fault.apply(tool, arguments, result)
                            if replacement is not None:
                                answer['result'] = replacement
                                result = replacement
                record = None
                if method in ('initialize', 'tools/list', 'tools/call'):
                    is_error = False
                    text = ''
                    code = None
                    if method == 'tools/call':
                        result = (answer or {}).get('result') or {}
                        is_error = bool(result.get('isError'))
                        content = result.get('content') or []
                        text = next(
                            (
                                block.get('text', '')
                                for block in content
                                if isinstance(block, dict)
                                and block.get('type') == 'text'
                            ),
                            '',
                        )
                        if is_error:
                            code = parsed_error_code(text)
                    record = {
                        'ts': time.time(),
                        'turn': proxy.turn,
                        'method': method,
                        'tool': tool,
                        'args': arguments,
                        'rewritten': rewritten,
                        'status': resp.status_code,
                        'isError': is_error,
                        'error_code': code,
                        # 24 KB: enough for a verbatim-echo excuse in
                        # the void check even for a large tool
                        # answer (an email-account listing runs long).
                        'text': text[:24000],
                        'latency_ms': int((time.time() - started) * 1000),
                    }
                if record is not None:
                    proxy.record(record)
                return resp.status_code, json.dumps(
                    answer if answer is not None else {}
                ).encode('utf-8')

        self._handler = Handler

    # ── lifecycle ────────────────────────────────────────────────
    def start(self) -> str:
        self._server = ThreadingHTTPServer(('127.0.0.1', 0), self._handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self.mcp_url()

    def mcp_url(self) -> str:
        return (
            f'http://127.0.0.1:{self._server.server_port}/api/mcp'
            if (self._server)
            else ''
        )

    def set_turn(self, turn: int) -> None:
        self.turn = turn

    def record(self, record: dict) -> None:
        with self._lock:
            self._records.append(record)
            with open(self.log_path, 'a', encoding='utf-8') as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + '\n')

    def records(self) -> list[dict]:
        with self._lock:
            return list(self._records)

    def calls(self) -> list[dict]:
        """The tools/call records, in order."""
        return [r for r in self.records() if r.get('method') == 'tools/call']

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        self._http.close()
