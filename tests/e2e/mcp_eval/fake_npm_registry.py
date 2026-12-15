"""A local npm registry serving the fake workplace CLI.

The eval's after-runs need the agent-driven ``integration install`` to
install the FAKE wecom-cli, not the vendor's — the login flow that
follows must be completable by the harness. The real install path
fetches ``<registry>/@wecom/cli/latest`` and the per-platform
tarball, honouring ``NPM_CONFIG_REGISTRY`` (the user's own source
choice, ``download_sources.configured``), so a server started with
``NPM_CONFIG_REGISTRY`` pointed here installs the fake through the
REAL route — checksum and all.

Serves:

* ``GET /@wecom/cli/latest`` — the version document;
* ``GET /@wecom/cli-<plat>/<version>`` — the metadata with a
  ``dist.tarball`` URL and ``dist.integrity`` (sha512 SRI, computed
  from the bytes actually served);
* the tarball itself — an npm-layout archive whose
  ``package/bin/wecom-cli`` is ``fake_workplace_cli.py``.

The WeCom SKILLS bundle enable fetches stays on its real (public
GitHub) URL — content, not credentials; the only network the fake
covers is the one that must be fake.
"""

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import tarfile
import threading

from tests.e2e.mcp_eval import fake_workplace_cli

VERSION = '1.3.4-e2e'
PACKAGE = '@wecom/cli'
PLATFORMS = (
    'linux-x64',
    'linux-arm64',
    'darwin-x64',
    'darwin-arm64',
    'win32-x64',
)


def _tarball_bytes() -> bytes:
    """The npm-layout tarball carrying the fake CLI."""
    source = Path(fake_workplace_cli.__file__).read_bytes()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tar:
        info = tarfile.TarInfo('package/bin/wecom-cli')
        info.size = len(source)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(source))
    return buf.getvalue()


class FakeNpmRegistry:
    """One registry on a free port, in-process."""

    def __init__(self):
        self._tarball = _tarball_bytes()
        digest = hashlib.sha512(self._tarball).digest()
        self._integrity = 'sha512-' + base64.b64encode(digest).decode('ascii')
        self._server = None

    def start(self) -> str:
        registry = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):  # noqa: N802 — BaseHTTPRequestHandler API
                path = self.path.split('?')[0].rstrip('/')
                if path == '/@wecom/cli/latest':
                    registry._json(self, {'version': VERSION})
                    return
                if path.startswith('/@wecom/cli-'):
                    parts = path.split('/')
                    version = parts[-1]
                    plat = parts[2].removeprefix('cli-')
                    registry._json(
                        self,
                        {
                            'name': f'@wecom/cli-{plat}',
                            'version': version,
                            'dist': {
                                'tarball': (
                                    f'http://127.0.0.1:'
                                    f'{registry._server.server_port}'
                                    f'/@wecom/cli/-/cli-{plat}-{version}.tgz'
                                ),
                                'integrity': registry._integrity,
                            },
                        },
                    )
                    return
                if path.endswith('.tgz'):
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/gzip')
                    self.send_header(
                        'Content-Length', str(len(registry._tarball))
                    )
                    self.end_headers()
                    self.wfile.write(registry._tarball)
                    return
                self.send_response(404)
                self.end_headers()

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self.url

    def _json(self, handler, body: dict) -> None:
        data = json.dumps(body).encode('utf-8')
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Content-Length', str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    @property
    def url(self) -> str:
        return (
            f'http://127.0.0.1:{self._server.server_port}'
            if self._server
            else ''
        )

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
