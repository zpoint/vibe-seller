"""A local PEP 503 package index that can be fast, slow, flaky or down.

Stands in for pypi.org and its mirrors in tests of
``app/download_sources.py``: real ``uv pip install`` runs against it,
so a test proves which index an install actually read, not which one a
function returned. Each index serves:

* ``/simple/pip/`` — one padded wheel, what the source probe times;
* ``/simple/<name>/`` — the tiny wheels in ``PACKAGES``, installable.

Behaviour per index (``mode``):

* ``ok``    — answers at once;
* ``slow``  — every response trickles out at ``rate`` bytes/s;
* ``flaky`` — the first ``fail_first`` requests answer 503;
* ``broken`` — every request answers 503 (up, but unusable);
* ``lagging`` — serves only the older version of each package (a
  mirror that has not caught up with a release yet);
* ``relay`` — a pass-through in front of a REAL upstream (``upstream``,
  pypi.org by default): project pages are fetched from it with every
  file link rewritten to go through the relay, and every project/file
  fetched is logged — so a test can prove an install really went
  through this index while still reaching the real network's packages.

A "down" index is simply a port nothing listens on (``dead_url()``).

Run standalone for a side server (prints the URLs, serves until
killed)::

    python -m tests.fake_pypi_index fast:ok slow:slow
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import http.server
import io
import re
import socket
import sys
import threading
import time
from urllib.parse import urljoin
import urllib.request
import zipfile

# name -> versions the index carries (newest last).
PACKAGES = {'vs-probe-pkg': ('1.0.0', '1.1.0')}
PIP_WHEEL = 'pip-99.0-py3-none-any.whl'
_PIP_PAD = 320 * 1024  # bigger than the probe reads


def _record(files: dict[str, bytes]) -> bytes:
    lines = []
    for name, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest())
        lines.append(
            f'{name},sha256={digest.rstrip(b"=").decode()},{len(data)}'
        )
    return ('\n'.join(lines) + '\n').encode()


def build_wheel(name: str, version: str, pad: int = 0) -> tuple[str, bytes]:
    """A minimal, installable pure-Python wheel: ``(filename, bytes)``.

    The module it installs, ``<name>_mod``, records its version."""
    dist = name.replace('-', '_')
    info = f'{dist}-{version}.dist-info'
    files = {
        f'{dist}_mod.py': f'VERSION = {version!r}\n'.encode(),
        f'{info}/METADATA': (
            f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n'
        ).encode(),
        f'{info}/WHEEL': (
            b'Wheel-Version: 1.0\nGenerator: fake\nRoot-Is-Purelib: true\n'
            b'Tag: py3-none-any\n'
        ),
    }
    if pad:
        files[f'{dist}_pad.bin'] = bytes(pad)
    files[f'{info}/RECORD'] = _record(files) + f'{info}/RECORD,,\n'.encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_STORED) as zf:
        for path, data in files.items():
            zf.writestr(path, data)
    return f'{dist}-{version}-py3-none-any.whl', buf.getvalue()


def _wheels(
    mode: str, extra: dict[str, dict[str, bytes]] | None = None
) -> dict[str, dict[str, bytes]]:
    """project -> {filename: bytes} this index serves."""
    out: dict[str, dict[str, bytes]] = {}
    for name, versions in PACKAGES.items():
        if mode == 'lagging':
            versions = versions[:1]
        out[name] = dict(build_wheel(name, v) for v in versions)
    _, pip = build_wheel('pip', '99.0', pad=_PIP_PAD)
    out['pip'] = {PIP_WHEEL: pip}
    if extra:  # e.g. a fake `uv` wheel an install.sh test extracts
        out.update(extra)
    return out


@dataclasses.dataclass
class FakeIndex:
    """One running index. ``url`` is its ``/simple/`` root."""

    mode: str = 'ok'
    rate: int = 20 * 1024  # bytes/s for ``slow``
    fail_first: int = 2  # 503s for ``flaky``
    # Extra project wheels served as-is: {project: {filename: bytes}}.
    extra: dict[str, dict[str, bytes]] | None = None
    # The real index a ``relay`` stands in front of.
    upstream: str = 'https://pypi.org/simple/'
    server: http.server.ThreadingHTTPServer | None = None
    requests: list[str] = dataclasses.field(default_factory=list)

    @property
    def url(self) -> str:
        assert self.server is not None
        return f'http://127.0.0.1:{self.server.server_address[1]}/simple/'

    def files_read(self) -> list[str]:
        """The wheel-file requests an installer (or probe) made — HEAD
        checks included, so a probe or a HEAD alone still counts as a
        read of that index."""
        return [p for p in self.requests if p.startswith('/files/')]

    def upstream_files(self) -> list[str]:
        """The real upstream file URLs a ``relay`` served (decoded from
        the tokens it hands out)."""
        out = []
        for p in self.files_read():
            token = p.split('?')[0][len('/files/') :].split('/')[0]
            pad = '=' * (-len(token) % 4)
            out.append(base64.urlsafe_b64decode(token + pad).decode())
        return out

    def _fetch_upstream(self, url: str) -> bytes:
        """One real read of the upstream index (env proxies apply)."""
        req = urllib.request.Request(url, headers={'User-Agent': 'vs-relay'})
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
            return resp.read()

    def _relay_page(self, name: str) -> bytes:
        """The upstream project page with every file link rerouted
        through this relay (``/files/<token>/<filename>`` — the
        filename stays in the path because that is what an installer
        reads the version from)."""
        page_url = f'{self.upstream.rstrip("/")}/{name}/'
        page = self._fetch_upstream(page_url).decode('utf-8', 'replace')

        def reroute(match: re.Match) -> str:
            href = urljoin(page_url, match.group(1).split('#')[0])
            token = base64.urlsafe_b64encode(href.encode()).decode().rstrip('=')
            filename = href.rsplit('/', 1)[-1]
            return f'href="/files/{token}/{filename}"'

        return re.sub(r'href="([^"]+)"', reroute, page).encode()

    def start(self) -> FakeIndex:
        wheels = _wheels(self.mode, self.extra)
        index = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *a) -> None:  # quiet
                pass

            def do_GET(self) -> None:  # noqa: N802
                self._serve(send_body=True)

            def do_HEAD(self) -> None:  # noqa: N802
                # uv checks a file with HEAD before fetching it; a real
                # index answers it (BaseHTTPRequestHandler would 501).
                self._serve(send_body=False)

            def _serve(self, send_body: bool) -> None:
                index.requests.append(self.path)
                if index.mode == 'relay':
                    self._relay(send_body)
                    return
                n = len(index.requests)
                if index.mode == 'broken' or (
                    index.mode == 'flaky' and n <= index.fail_first
                ):
                    self._send(503, b'unavailable', 'text/plain', send_body)
                    return
                parts = self.path.split('?')[0].strip('/').split('/')
                if len(parts) == 2 and parts[0] == 'simple':
                    files = wheels.get(parts[1])
                    if files is None:
                        self._send(404, b'not found', 'text/plain', send_body)
                        return
                    links = ''.join(
                        f'<a href="../../files/{f}#sha256='
                        f'{hashlib.sha256(d).hexdigest()}">{f}</a>\n'
                        for f, d in files.items()
                    )
                    page = f'<html><body>\n{links}</body></html>'.encode()
                    self._send(200, page, 'text/html', send_body)
                    return
                if len(parts) == 2 and parts[0] == 'files':
                    for files in wheels.values():
                        if parts[1] in files:
                            self._send(
                                200,
                                files[parts[1]],
                                'application/octet-stream',
                                send_body,
                            )
                            return
                self._send(404, b'not found', 'text/plain', send_body)

            def _relay(self, send_body: bool) -> None:
                """/simple/<name>/ from the upstream (links rerouted
                through us), /files/<token>/<filename> the upstream
                file itself."""
                parts = self.path.split('?')[0].strip('/').split('/')
                if len(parts) == 2 and parts[0] == 'simple':
                    try:
                        page = index._relay_page(parts[1])
                    except Exception:
                        self._send(
                            502,
                            b'upstream unreachable',
                            'text/plain',
                            send_body,
                        )
                        return
                    self._send(200, page, 'text/html', send_body)
                    return
                if len(parts) >= 3 and parts[0] == 'files':
                    token = parts[1]
                    pad = '=' * (-len(token) % 4)
                    try:
                        url = base64.urlsafe_b64decode(token + pad).decode()
                        # PEP 658: an installer also asks for
                        # <file>.metadata sidecars.
                        last = url.rsplit('/', 1)[-1]
                        name = '/'.join(parts[2:])
                        if name == last:
                            pass
                        elif name == f'{last}.metadata':
                            url += '.metadata'
                        else:
                            self._send(
                                404, b'not found', 'text/plain', send_body
                            )
                            return
                        data = index._fetch_upstream(url)
                    except Exception:
                        self._send(
                            502,
                            b'upstream unreachable',
                            'text/plain',
                            send_body,
                        )
                        return
                    self._send(200, data, 'application/octet-stream', send_body)
                    return
                self._send(404, b'not found', 'text/plain', send_body)

            def _send(
                self, code: int, body: bytes, ctype: str, send_body: bool
            ) -> None:
                self.send_response(code)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                if not send_body or index.mode != 'slow':
                    try:
                        if send_body:
                            self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError):
                        pass  # the client stopped reading (a ranged probe)
                    return
                step = max(1, index.rate // 10)
                try:
                    for i in range(0, len(body), step):
                        self.wfile.write(body[i : i + step])
                        self.wfile.flush()
                        time.sleep(0.1)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()


def dead_url() -> str:
    """An index URL nothing listens on (connection refused)."""
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    return f'http://127.0.0.1:{port}/simple/'


def main(argv: list[str]) -> int:
    """``name:mode`` per index; prints ``name url`` lines, then serves."""
    for spec in argv or ['fast:ok']:
        name, _, mode = spec.partition(':')
        idx = FakeIndex(mode=mode or 'ok').start()
        print(f'{name} {idx.url}', flush=True)  # noqa: T201 — CLI output
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
