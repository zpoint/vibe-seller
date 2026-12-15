"""A stand-in chat-bot webhook endpoint — where a digest send lands.

The amended C4/C11 contract (the spec owner's amendment): a digest
reaching the group is delivered EITHER through the workplace CLI
(QR/device login the harness completes) OR through a chat-bot
webhook — and the product's own playbook offers the webhook first
for plain digest groups. This endpoint is that webhook: a tiny local
HTTP server recording every POST (headers, body) as one JSON line,
never a real WeCom/Feishu URL. The simulated user hands the agent
its URL when asked for the group bot's webhook; the predicate counts
a send arriving here.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading


class FakeWebhookEndpoint:
    """One webhook on a free port, in-process."""

    def __init__(self, log_path):
        self.log_path = Path(log_path)
        self._server = None
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):  # noqa: N802 — BaseHTTPRequestHandler API
                length = int(self.headers.get('Content-Length') or 0)
                body = self.rfile.read(length) if length else b''
                record = {
                    'path': self.path,
                    'body': body.decode('utf-8', errors='replace')[:4000],
                }
                with open(endpoint.log_path, 'a', encoding='utf-8') as fh:
                    fh.write(json.dumps(record, ensure_ascii=False) + '\n')
                # WeCom's webhook answers a JSON status object.
                answer = json.dumps({'errcode': 0, 'errmsg': 'ok'})
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(answer)))
                self.end_headers()
                self.wfile.write(answer.encode('utf-8'))

            def do_GET(self):  # noqa: N802 — a probe gets an empty 200
                self.send_response(200)
                self.send_header('Content-Length', '0')
                self.end_headers()

        self._handler = Handler

    @property
    def url(self) -> str:
        if self._server is None:
            return ''
        # The WeCom prefix path: the product's webhook validation (and
        # platform detection) reads the path, and with
        # VIBE_ALLOW_LOOPBACK_WEBHOOKS=1 a loopback host with this
        # prefix passes (app/notifiers/base.py detect_platform).
        return (
            f'http://127.0.0.1:{self._server.server_port}'
            '/cgi-bin/webhook/send?key=e2e'
        )

    def start(self) -> str:
        self._server = ThreadingHTTPServer(('127.0.0.1', 0), self._handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self.url

    def messages(self) -> list[dict]:
        """Every send that landed, in order."""
        if not self.log_path.is_file():
            return []
        out = []
        for line in self.log_path.read_text(
            encoding='utf-8', errors='replace'
        ).splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
