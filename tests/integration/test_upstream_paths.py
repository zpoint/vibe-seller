"""Every update/sync path works whichever of its sources is up.

Each path the app reads the project's published content through
(app/upstream.py) is run for real — its own code, real HTTP on
localhost — against two stand-in servers serving the same content:

* the ORIGIN, laid out like GitHub/PyPI (raw files, the repo API,
  release downloads, PyPI's JSON);
* the MIRROR, laid out like dl.vibe-sellers.com (/raw, /api,
  /release, /pypi — infra/cloudflare/dl).

and in four states: both up; the mirror unreachable (refused, as a
dead domain would be); the origin refusing every request with 403
(GitHub's rate limit); both down. A path must succeed in the first
three, from the source that is up, and in the last must fail as a
reported failure — never hang, never claim success.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.server
import json
from pathlib import Path
import threading

import httpx
import pytest

from app import (
    cli,
    system_proxy,
    update_check,
    upstream,
    vision_catalog_sync,
    windows_update,
)
from app.ai import provider_presets_sync
from app.sync import github as github_probe
from app.workspace import knowledge_sync, skills_sync

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
SHA = 'c' * 40
TAG = 'v9.9.9'
API = '/repos/zpoint/vibe-seller/'
INSTALLER = bytes(range(256)) * 8192  # 2 MiB
BUNDLE = json.dumps({'format': 1, 'fingerprint': 'f' * 64}).encode()

SCENARIOS = [
    'both_up',
    'mirror_down',
    'origin_down',
    'both_down',
    'mirror_redirects',
]


class _Site:
    """One stand-in host: the shared content, its own layout and state."""

    def __init__(self, layout: str) -> None:
        self.layout = layout  # 'origin' | 'mirror'
        self.state = 'up'  # 'up' | '403'
        self.hits = 0
        # A release asset this site lacks → 302 here (the mirror's R2 miss).
        self.redirect_releases_to: str | None = None
        self.content: dict[str, tuple[bytes, str]] = {}
        self._server: http.server.ThreadingHTTPServer | None = None

    def start(self) -> str:
        site = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 — stdlib naming
                site.hits += 1
                if site.state == '403':
                    self.send_response(403)
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                key = site.key(self.path)
                hit = site.content.get(key)
                if (
                    hit is None
                    and site.redirect_releases_to
                    and key.startswith('release/')
                ):
                    self.send_response(302)
                    self.send_header(
                        'Location', f'{site.redirect_releases_to}/{key}'
                    )
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                if hit is None:
                    self.send_response(404)
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                body, ctype = hit
                self.send_response(200)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(body)))
                self.send_header('ETag', f'"{hashlib.md5(body).hexdigest()}"')  # noqa: S324
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass

        self._server = http.server.ThreadingHTTPServer(
            ('127.0.0.1', 0), Handler
        )
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self._server.server_port}'
        return self.base

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def key(self, target: str) -> str:
        """The request as a layout-free key, e.g. ``api/releases/latest``."""
        path, _, query = target.partition('?')
        if self.layout == 'origin' and path.startswith(API):
            path = '/api/' + path[len(API) :]
        if path.startswith('/api/commits'):
            # The probe names a tree; answer the same commit for any.
            return 'api/commits'
        if path.startswith('/api/releases') and query:
            return path.lstrip('/')  # releases?per_page=10
        return path.lstrip('/')


@pytest.fixture
def sites(monkeypatch, tmp_path):
    origin, mirror = _Site('origin'), _Site('mirror')
    o, m = origin.start(), mirror.start()
    content = _content(o)
    origin.content = mirror.content = content

    # Point every path's origin URL at ORIGIN, and the router at both.
    monkeypatch.setattr(upstream, 'RAW_PREFIX', f'{o}/raw/')
    monkeypatch.setattr(
        upstream,
        'ROUTES',
        (
            upstream.Route('raw', f'{o}/raw/', 'raw/'),
            upstream.Route('api', f'{o}{API}', 'api/', True),
            upstream.Route('release', f'{o}/release/', 'release/'),
            upstream.Route('pypi', f'{o}/pypi/', 'pypi/'),
        ),
    )
    monkeypatch.setattr(upstream, 'PYPI_JSON', f'{o}/pypi/json')
    monkeypatch.setattr(upstream, 'CN_PYPI_JSON', 'http://127.0.0.1:9/pypi')
    monkeypatch.setattr(upstream, 'HEDGE_DELAY_S', 0.3)
    monkeypatch.setenv('VIBE_SELLER_MIRROR', m)
    upstream.reset_for_tests()

    monkeypatch.setattr(github_probe, 'GITHUB_API_BASE', o)
    monkeypatch.setattr(
        knowledge_sync, 'KNOWLEDGE_REPO_URL', f'{o}/raw/main/app/knowledge'
    )
    monkeypatch.setattr(
        skills_sync, 'SKILLS_REPO_URL', f'{o}/raw/main/app/skills_v2'
    )
    monkeypatch.setattr(
        provider_presets_sync,
        'DEFAULT_PRESETS_URL',
        f'{o}/raw/main/app/ai/provider_presets.py',
    )
    monkeypatch.delenv('PROVIDER_PRESETS_URL', raising=False)
    monkeypatch.setattr(
        vision_catalog_sync,
        'DEFAULT_CATALOG_URL',
        f'{o}/raw/main/app/vision_models.py',
    )
    monkeypatch.delenv('VISION_CATALOG_URL', raising=False)
    monkeypatch.setattr(update_check, 'PYPI_JSON_URL', f'{o}/pypi/json')
    monkeypatch.setattr(
        update_check, 'GITHUB_RELEASES_URL', f'{o}{API}releases'
    )
    monkeypatch.delenv('VIBE_SELLER_PYPI_JSON_URL', raising=False)
    monkeypatch.delenv('VIBE_SELLER_GITHUB_RELEASES_URL', raising=False)
    monkeypatch.setattr(cli, '_PYPI_JSON_URL', f'{o}/pypi/json')
    monkeypatch.setattr(
        windows_update, '_DEFAULT_API', f'{o}{API}releases/latest'
    )
    monkeypatch.delenv('VIBE_SELLER_RELEASES_URL', raising=False)
    monkeypatch.setattr(windows_update, 'get_version', lambda: '9.9.8')
    monkeypatch.setattr(windows_update, 'updates_root', lambda: tmp_path / 'u')

    # Loopback, never a proxy: this test is about sources, not paths.
    for var in system_proxy.PROXY_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv('NO_PROXY', '127.0.0.1,localhost')
    monkeypatch.setattr(system_proxy, '_system_proxy', lambda: None)

    yield origin, mirror
    origin.stop()
    mirror.stop()
    upstream.reset_for_tests()


def _content(o: str) -> dict[str, tuple[bytes, str]]:
    text = 'text/plain'
    tree = {}
    for t, files in (
        ('knowledge', {'common/widget-006.md': b'# widget\n'}),
        ('skills_v2', {'widget-006/SKILL.md': b'---\nname: w\n---\n'}),
    ):
        manifest = '\n'.join(files).encode() + b'\n'
        for ref in ('main', SHA):
            tree[f'raw/{ref}/app/{t}/MANIFEST.txt'] = (manifest, text)
            for rel, body in files.items():
                tree[f'raw/{ref}/app/{t}/{rel}'] = (body, text)
    tree['raw/main/app/ai/provider_presets.py'] = (
        (REPO_ROOT / 'app/ai/provider_presets.py').read_bytes(),
        text,
    )
    tree['raw/main/app/vision_models.py'] = (
        (REPO_ROOT / 'app/vision_models.py').read_bytes(),
        text,
    )
    js = 'application/json'
    tree['api/commits'] = (json.dumps([{'sha': SHA}]).encode(), js)
    release = {
        'tag_name': TAG,
        'name': TAG,
        'html_url': f'{o}/releases/{TAG}',
        'body': '- a fix',
        'draft': False,
        'prerelease': False,
        'assets': [
            {
                'name': 'VibeSeller-Setup.exe',
                'browser_download_url': f'{o}/release/{TAG}/VibeSeller-Setup.exe',
                'size': len(INSTALLER),
                'digest': 'sha256:' + hashlib.sha256(INSTALLER).hexdigest(),
            },
            {
                'name': 'bundle.json',
                'browser_download_url': f'{o}/release/{TAG}/bundle.json',
                'size': len(BUNDLE),
                'digest': 'sha256:' + hashlib.sha256(BUNDLE).hexdigest(),
            },
        ],
    }
    tree['api/releases/latest'] = (json.dumps(release).encode(), js)
    tree['api/releases?per_page=10'] = (json.dumps([release]).encode(), js)
    tree['api/releases'] = (json.dumps([release]).encode(), js)
    tree[f'release/{TAG}/VibeSeller-Setup.exe'] = (
        INSTALLER,
        'application/octet-stream',
    )
    tree[f'release/{TAG}/bundle.json'] = (BUNDLE, js)
    pypi = {
        'info': {'version': '9.9.9'},
        'releases': {'9.9.8': [{}], '9.9.9': [{}]},
    }
    tree['pypi/json'] = (json.dumps(pypi).encode(), js)
    return tree


def _apply(scenario: str, origin: _Site, mirror: _Site) -> None:
    if scenario == 'mirror_redirects':
        # The mirror holds no installer (R2 keeps only the newest stable
        # and the nightly): it answers with GitHub's download instead.
        mirror.content = {
            k: v
            for k, v in origin.content.items()
            if not k.startswith('release/')
        }
        mirror.redirect_releases_to = origin.base
    if scenario in ('mirror_down', 'both_down'):
        mirror.stop()  # refused: a dead domain
    if scenario in ('origin_down', 'both_down'):
        origin.state = '403'  # GitHub's rate limit


# ── the paths ────────────────────────────────────────────────────


async def _tree(manager_cls, dest: Path) -> None:
    m = manager_cls()
    m._dest_dir = dest
    m._get_local_source = lambda: None  # read everything from upstream
    async with httpx.AsyncClient() as client:
        probe = await m.probe_remote(client)
        assert probe['ok'], probe
        assert probe['commit'] == SHA
        out = await m.do_remote_sync(client, commit=probe['commit'])
    assert out['status'] == 'success', out
    assert out['copied'] == 1


async def _knowledge(tmp_path):
    await _tree(knowledge_sync.KnowledgeSyncManager, tmp_path / 'k')


async def _skills(tmp_path):
    await _tree(skills_sync.SkillsSyncManager, tmp_path / 's')


async def _presets(tmp_path, monkeypatch=None):
    async with httpx.AsyncClient() as client:
        result = await provider_presets_sync.fetch_once(client, force=True)
    assert result['status'] in ('updated', 'unchanged'), result


async def _vision(tmp_path):
    async with httpx.AsyncClient() as client:
        result = await vision_catalog_sync._fetch_catalog(client, True)
    assert result.get('status') != 'failed', result


async def _pypi_version(tmp_path):
    async with await update_check.release_client(
        update_check.pypi_json_source()
    ) as client:
        assert await update_check.fetch_latest_pypi_version(client) == '9.9.9'


async def _release_notes(tmp_path):
    async with await update_check.release_client(
        update_check.github_releases_source()
    ) as client:
        notes = await update_check.fetch_release_notes(client, '9.9.8')
    assert [n['version'] for n in notes] == ['9.9.9']


async def _cli_versions(tmp_path):
    import asyncio  # noqa: PLC0415

    assert '9.9.9' in await asyncio.to_thread(cli._pypi_versions)


async def _windows_update(tmp_path):
    import asyncio  # noqa: PLC0415

    offer = await asyncio.to_thread(windows_update.check_for_update)
    assert offer and offer['version'] == '9.9.9'
    assert await asyncio.to_thread(windows_update.fetch_bundle, offer)
    staged = await asyncio.to_thread(windows_update.stage_installer, offer)
    assert staged.read_bytes() == INSTALLER  # size + sha256 verified


PATHS = {
    'knowledge sync': _knowledge,
    'skills sync': _skills,
    'AI presets': _presets,
    'vision catalog': _vision,
    'version check (PyPI)': _pypi_version,
    'release notes': _release_notes,
    'CLI upgrade list': _cli_versions,
    'Windows update + installer': _windows_update,
}


@pytest.fixture(autouse=True)
def _inert_env_prepare(monkeypatch):
    """A remote skills sync fires ``env_prepare.run_once()`` in the
    background (real ``uv venv`` / ``uv pip install``, and a lock bound
    to this test's event loop). That is not what this test is about,
    and left running it never finishes inside the test's loop, so the
    loop's teardown waits on it for ever (seen in CI). Same inert
    singleton as the unit tier's ``tests/unit/conftest.py``."""
    from app.workspace import env_prepare  # noqa: PLC0415

    inert = env_prepare.EnvPrepare()

    async def _no_run_once(*_a, **_kw):
        return {'status': 'inert'}

    monkeypatch.setattr(inert, 'run_once', _no_run_once)
    monkeypatch.setattr(env_prepare, 'env_prepare', inert)


@pytest.fixture(autouse=True)
def _presets_bookkeeping(monkeypatch):
    """The presets sync's fetch bookkeeping, in memory (no database)."""
    store: dict = {}

    async def load():
        return dict(store)

    async def save(**fields):
        store.update({k: v for k, v in fields.items() if v is not None})
        return dict(store)

    monkeypatch.setattr(provider_presets_sync, '_load_bookkeeping', load)
    monkeypatch.setattr(provider_presets_sync, '_save_bookkeeping', save)


@pytest.mark.parametrize('scenario', SCENARIOS)
@pytest.mark.parametrize('path', list(PATHS))
async def test_every_path_succeeds_from_whichever_source_is_up(
    sites, tmp_path, path, scenario
):
    origin, mirror = sites
    _apply(scenario, origin, mirror)
    run = PATHS[path]
    if scenario == 'both_down':
        with contextlib.suppress(AssertionError, Exception):
            await run(tmp_path)
            pytest.fail(f'{path} claimed success with every source down')
        return
    await run(tmp_path)
    if scenario == 'mirror_down':
        assert origin.hits, f'{path}: the origin was never asked'
    if scenario == 'origin_down':
        assert mirror.hits, f'{path}: the mirror was never asked'


# ── the Windows one-line install (installer/windows/install.ps1) ──

INSTALL_PS1 = REPO_ROOT / 'installer' / 'windows' / 'install.ps1'


def _pwsh() -> str | None:
    import shutil  # noqa: PLC0415

    return shutil.which('pwsh') or shutil.which('powershell')


@pytest.mark.skipif(_pwsh() is None, reason='no PowerShell on this machine')
@pytest.mark.parametrize('scenario', SCENARIOS)
def test_install_ps1_gets_the_installer_from_whichever_source_is_up(
    sites, tmp_path, monkeypatch, scenario
):
    """Run on a real PowerShell, with Start-Process stubbed: the
    installer it would launch must be the release's, byte for byte."""
    import subprocess  # noqa: PLC0415

    origin, mirror = sites
    o = upstream.ROUTES[0].prefix.removesuffix('/raw/')
    _apply(scenario, origin, mirror)
    temp = tmp_path / 'temp'
    temp.mkdir()
    launch = (
        'function Start-Process { param($FilePath) '
        'Write-Output "LAUNCH $FilePath" }; '
        f". '{INSTALL_PS1}'"
    )
    env = {
        **__import__('os').environ,
        'TEMP': str(temp),
        'VIBE_SELLER_GITHUB_API': o,
    }
    done = subprocess.run(
        [_pwsh(), '-NoProfile', '-NonInteractive', '-Command', launch],
        env=env,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=120,
        check=False,
    )
    staged = temp / 'VibeSeller-Setup.exe'
    if scenario == 'both_down':
        assert done.returncode != 0 and 'LAUNCH' not in done.stdout
        return
    assert done.returncode == 0, done.stdout + done.stderr
    assert 'LAUNCH' in done.stdout
    assert staged.read_bytes() == INSTALLER
