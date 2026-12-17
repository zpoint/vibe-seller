"""A local stand-in for the workplace CLIs' vendor hosts, for e2e.

The product fetches every platform's version, build, checksums and
skills from vendor hosts (npm registries, GitHub releases, codeload
archives, npmmirror / Gitee mirrors). Started with
``VIBE_CLI_UPSTREAM_URL=<base>`` — the explicit environment switch in
``app/cli_integrations/download.py`` — every one of those URLs resolves
here, so the e2e suite installs a FAKE CLI (``fake_cli_stub.py``)
through the real integration path: checksum, archive unpack, the
``--version`` probe, the skills umbrella — with no outside network.

URLs arrive with the original host as their first path segment
(``/github.com/googleworkspace/cli/releases/download/...``), the
rewrite ``download.resolve_upstream`` does under the override. All
versions and content are invented placeholders.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import io
import json
from pathlib import Path
import re
import sys
import tarfile
import threading
import zipfile

#: The release each fake CLI stands in for, per binary name.
VERSIONS = {
    'gws': '0.22.5',
    'wecom-cli': '1.3.4',
    'lark-cli': '1.0.0',
    'dws': '1.0.0',
}

STUB = Path(__file__).with_name('fake_cli_stub.py')

# (os, arch, ext) as each release names its assets.
_FEISHU_PLATFORMS = (
    ('linux', 'amd64', 'tar.gz'),
    ('linux', 'arm64', 'tar.gz'),
    ('darwin', 'amd64', 'tar.gz'),
    ('darwin', 'arm64', 'tar.gz'),
    ('windows', 'amd64', 'zip'),
    ('windows', 'arm64', 'zip'),
)
_DWS_PLATFORMS = (
    ('linux', 'amd64', 'tar.gz'),
    ('linux', 'arm64', 'tar.gz'),
    ('darwin', 'amd64', 'tar.gz'),
    ('darwin', 'arm64', 'tar.gz'),
    ('windows', 'amd64', 'zip'),
    ('windows', 'arm64', 'zip'),
)


def _stub(binary: str) -> bytes:
    source = STUB.read_text(encoding='utf-8').replace(
        "VERSION = '__VERSION__'",
        f'VERSION = {VERSIONS[binary]!r}',
    )
    return f'#!{sys.executable}\n'.encode() + source.encode('utf-8')


def _tar(files: dict[str, bytes], execs: set[str] = frozenset()) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tf:
        for name, body in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(body)
            info.mode = 0o755 if name in execs else 0o644
            tf.addfile(info, io.BytesIO(body))
    return buf.getvalue()


def _zip(files: dict[str, bytes], execs: set[str] = frozenset()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, body in files.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o755 if name in execs else 0o644) << 16
            zf.writestr(info, body)
    return buf.getvalue()


def _skill(name: str) -> bytes:
    return (
        f'---\nname: {name}\ndescription: e2e stand-in skill.\n---\n\n'
        f'# {name}\n'
    ).encode()


def _binary_archive(
    filename: str, member: str, binary: str
) -> tuple[str, bytes]:
    body = _stub(binary)
    if filename.endswith('.zip'):
        return (
            'application/zip',
            _zip({member + '.exe': body}, {member + '.exe'}),
        )
    return 'application/gzip', _tar({member: body}, {member})


def _gws_asset(filename: str) -> tuple[str, bytes]:
    return _binary_archive(filename, 'gws', 'gws')


def _gws_skills() -> tuple[str, bytes]:
    top = f'gws-{VERSIONS["gws"]}'
    files = {
        f'{top}/skills/gws-shared/SKILL.md': _skill('gws-shared'),
        f'{top}/skills/gws-drive/SKILL.md': _skill('gws-drive'),
        f'{top}/skills/gws-gmail/SKILL.md': _skill('gws-gmail'),
    }
    return 'application/gzip', _tar(files)


def _wecom_tgz() -> bytes:
    stub = _stub('wecom-cli')
    return _tar({'package/bin/wecom-cli': stub}, {'package/bin/wecom-cli'})


def _wecom_skills() -> tuple[str, bytes]:
    files = {
        'wecom-cli-main/skills/wecomcli-shared/SKILL.md': _skill(
            'wecomcli-shared'
        ),
        'wecom-cli-main/skills/wecomcli-doc/SKILL.md': _skill('wecomcli-doc'),
    }
    return 'application/gzip', _tar(files)


def _lark_archive(filename: str) -> tuple[str, bytes]:
    return _binary_archive(filename, 'lark-cli', 'lark-cli')


def _lark_skills() -> tuple[str, bytes]:
    top = f'cli-{VERSIONS["lark-cli"]}'
    files = {
        f'{top}/skills/lark-shared/SKILL.md': _skill('lark-shared'),
        f'{top}/skills/lark-im/SKILL.md': _skill('lark-im'),
    }
    return 'application/gzip', _tar(files)


def _dws_archive(filename: str) -> tuple[str, bytes]:
    return _binary_archive(filename, 'dws', 'dws')


def _dws_skills() -> tuple[str, bytes]:
    # A root-level file keeps ``skills._strip_top`` from dropping
    # ``multi/`` — the layout root the dws release archive carries.
    files = {
        'README.md': b'# dws e2e stand-in skills\n',
        'multi/dingtalk-shared/SKILL.md': _skill('dingtalk-shared'),
        'multi/dingtalk-chat/SKILL.md': _skill('dingtalk-chat'),
    }
    return 'application/zip', _zip(files)


def _json(body: dict) -> tuple[str, bytes]:
    return 'application/json', json.dumps(body).encode('utf-8')


def _text(body: str) -> tuple[str, bytes]:
    return 'text/plain; charset=utf-8', body.encode('utf-8')


def _sri(data: bytes) -> str:
    return 'sha512-' + base64.b64encode(hashlib.sha512(data).digest()).decode(
        'ascii'
    )


class FakeCliUpstream(http.server.ThreadingHTTPServer):
    """The fake vendor hosts on one loopback port."""

    daemon_threads = True

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.hits: list[str] = []
        self._hit_lock = threading.Lock()
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[str, bytes]] = {}

    @property
    def base(self) -> str:
        return f'http://127.0.0.1:{self.server_address[1]}'

    def record(self, path: str) -> None:
        with self._hit_lock:
            self.hits.append(path)

    def cached(self, key: str, build) -> tuple[str, bytes]:
        """Build each artifact once, so a checksum always describes the
        exact bytes the archive route serves."""
        with self._lock:
            hit = self._cache.get(key)
            if hit is None:
                hit = build()
                self._cache[key] = hit
            return hit

    def _checksums(self, lines: list[tuple[str, str]]) -> str:
        return (
            '\n'.join(
                f'{hashlib.sha256(self.cached(key, build)[1]).hexdigest()}  '
                f'{name}'
                for key, build, name in lines
            )
            + '\n'
        )

    def _lark_checksums(self) -> str:
        ver = VERSIONS['lark-cli']
        entries = []
        for os_, arch, ext in _FEISHU_PLATFORMS:
            name = f'lark-cli-{ver}-{os_}-{arch}.{ext}'
            entries.append((
                f'lark-{name}',
                lambda n=name: _lark_archive(n),
                name,
            ))
        return self._checksums(entries)

    def _dws_checksums(self) -> str:
        entries = []
        for os_, arch, ext in _DWS_PLATFORMS:
            name = f'dws-{os_}-{arch}.{ext}'
            entries.append((
                f'dws-{name}',
                lambda n=name: _dws_archive(n),
                name,
            ))
        entries.append(('dws-skills.zip', _dws_skills, 'dws-skills.zip'))
        return self._checksums(entries)

    def respond(self, path: str) -> tuple[str, bytes] | None:
        p = path.lstrip('/')
        if p == 'registry.npmjs.org/@googleworkspace/cli/latest':
            return _json({'version': VERSIONS['gws']})
        if p == 'registry.npmjs.org/@wecom/cli/latest':
            return _json({'version': VERSIONS['wecom-cli']})
        if p == 'registry.npmjs.org/@larksuite/cli/latest':
            return _json({'version': VERSIONS['lark-cli']})
        if p == 'registry.npmjs.org/dingtalk-workspace-cli/latest':
            return _json({'version': VERSIONS['dws']})
        m = re.fullmatch(
            r'registry\.npmjs\.org/@wecom/cli-([a-z0-9-]+)/([^/]+)', p
        )
        if m:
            plat, version = m.groups()
            tgz = self.cached(
                'wecom-tgz', lambda: ('application/gzip', _wecom_tgz())
            )
            return _json({
                'name': f'@wecom/cli-{plat}',
                'version': version,
                'dist': {
                    'tarball': (
                        f'{self.base}/registry.npmjs.org/@wecom/cli/'
                        f'-/cli-{plat}-{version}.tgz'
                    ),
                    'integrity': _sri(tgz[1]),
                },
            })
        if p.startswith('registry.npmjs.org/@wecom/') and p.endswith('.tgz'):
            return self.cached(
                'wecom-tgz', lambda: ('application/gzip', _wecom_tgz())
            )

        if '/googleworkspace/cli/releases/download/' in p:
            filename = p.rsplit('/', 1)[-1]
            if filename.endswith('.sha256'):
                asset = filename[: -len('.sha256')]
                body = self.cached(
                    f'gws-{asset}', lambda a=asset: _gws_asset(a)
                )[1]
                digest = hashlib.sha256(body).hexdigest()
                return _text(f'{digest}  {asset}\n')
            return self.cached(
                f'gws-{filename}', lambda f=filename: _gws_asset(f)
            )
        if p.startswith((
            'codeload.github.com/googleworkspace/cli/tar.gz/refs/tags/v',
            'github.com/googleworkspace/cli/archive/refs/tags/v',
        )):
            return self.cached('gws-skills', _gws_skills)

        if '/larksuite/cli/releases/download/' in p or p.startswith(
            'registry.npmmirror.com/-/binary/lark-cli/'
        ):
            filename = p.rsplit('/', 1)[-1]
            if filename == 'checksums.txt':
                return _text(self._lark_checksums())
            return self.cached(
                f'lark-{filename}', lambda f=filename: _lark_archive(f)
            )
        if p.startswith('codeload.github.com/larksuite/cli/tar.gz/refs/tags/v'):
            return self.cached('lark-skills', _lark_skills)

        if '/dingtalk-workspace-cli/releases/download/' in p or p.startswith(
            'gitee.com/dingtalk-real-ai/dingtalk-workspace-cli/'
            'releases/download/'
        ):
            filename = p.rsplit('/', 1)[-1]
            if filename == 'checksums.txt':
                return _text(self._dws_checksums())
            if filename == 'dws-skills.zip':
                return self.cached('dws-skills', _dws_skills)
            return self.cached(
                f'dws-{filename}', lambda f=filename: _dws_archive(f)
            )
        if p.startswith((
            'api.github.com/repos/DingTalk-Real-AI/'
            'dingtalk-workspace-cli/releases/latest',
            'gitee.com/api/v5/repos/DingTalk-Real-AI/'
            'dingtalk-workspace-cli/releases/latest',
        )):
            return _json({'tag_name': f'v{VERSIONS["dws"]}'})

        if p.startswith(
            'codeload.github.com/WecomTeam/wecom-cli/tar.gz/refs/heads/main'
        ):
            return self.cached('wecom-skills', _wecom_skills)
        return None


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (stdlib interface)
        self.server.record(self.path)
        path = self.path.split('?', 1)[0]
        answer = self.server.respond(path)
        if answer is None:
            self.send_error(404)
            return
        ctype, body = answer
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def serve() -> FakeCliUpstream:
    """Start the fake upstream on a free loopback port."""
    server = FakeCliUpstream(('127.0.0.1', 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
