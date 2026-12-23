"""Every download the server or CLI starts takes the checked proxy.

``app.system_proxy`` decides (tested there); these pin that each place
that spawns a download actually hands it that env, and asks about the
site that download visits — not just that the helper exists. Each is
run twice: a proxy that reaches the target (the child gets it) and one
that does not (the child gets no proxy var at all).
"""

import asyncio
import io
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

import pytest

from app import (
    claude_cli_install,
    cli,
    download_sources,
    pip_update,
    system_proxy,
    uv_tool,
)
from app.platform import venv_bin_dir, venv_python
from app.workspace import env_prepare as ep, skills_sync, venv_bootstrap

pytestmark = pytest.mark.unit

_PROXY = 'http://127.0.0.1:7890'
_PYPI_INSTALL = [system_proxy.PYPI, 'https://files.pythonhosted.org/']


class _Asked(list):
    """The (url, proxy) pairs probed, and whether the answer was yes."""

    proxied = False


@pytest.fixture(params=['reaches', 'blocked'])
def network(request, monkeypatch):
    """A system proxy whose answer to every probe is fixed; returns the
    list of (url, proxy) asked."""
    monkeypatch.setattr(
        system_proxy.urllib.request,
        'getproxies',
        lambda: {'https': '127.0.0.1:7890'},
    )
    asked = _Asked()
    ok = request.param == 'reaches'

    def reaches(url, proxy):
        asked.append((url, proxy))
        return ok

    monkeypatch.setattr(system_proxy, 'reaches', reaches)

    def pypi_download_env(targets):
        for target in targets:
            reaches(target, _PROXY)
        if ok:
            return {'HTTPS_PROXY': _PROXY, 'HTTP_PROXY': _PROXY}
        return {'NO_PROXY': '*', 'no_proxy': '*'}

    # Fake the source dispatcher's own boundary. The tests still assert
    # exactly which sites each install visits and which env the child gets.
    monkeypatch.setattr(
        download_sources.system_proxy, 'checked_download_env', pypi_download_env
    )
    asked.proxied = ok
    return asked


def _proxy_of(env):
    return env.get('HTTPS_PROXY')


def _assert_env(env, network):
    assert _proxy_of(env) == (_PROXY if network.proxied else None)
    assert 'HTTP_PROXY' in env or not network.proxied


class _Done:
    returncode = 0

    async def communicate(self):
        return b'', b''


def _capture_async(monkeypatch):
    seen = {}

    async def fake_exec(*cmd, **kw):
        seen['cmd'] = cmd
        seen['env'] = kw.get('env')
        return _Done()

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', fake_exec)
    return seen


def _capture_run(monkeypatch, module):
    seen = {}

    def fake_run(cmd, *a, **kw):
        seen['cmd'] = cmd
        seen['env'] = kw.get('env')
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(module.subprocess, 'run', fake_run)
    return seen


async def test_venv_tool_bootstrap_asks_about_the_index(network, monkeypatch):
    seen = _capture_async(monkeypatch)
    await venv_bootstrap.bootstrap_venv_tools(Path('/venv'))
    _assert_env(seen['env'], network)
    assert [u for u, _ in network] == _PYPI_INSTALL


async def test_venv_tool_bootstrap_probes_a_configured_mirror(
    network, monkeypatch
):
    monkeypatch.setenv('PIP_INDEX_URL', 'https://mirror.test/simple')
    _capture_async(monkeypatch)
    await venv_bootstrap.bootstrap_venv_tools(Path('/venv'))
    assert [u for u, _ in network] == ['https://mirror.test/simple']


async def test_skill_requirements_install(network, monkeypatch, tmp_path):
    """The ONE installer (EnvPrepare) asks about the index like every
    other download: no child may inherit the server env."""
    mgr = skills_sync.SkillsSyncManager()
    mgr._dest_dir = tmp_path / '.claude' / 'skills'
    skill = mgr._dest_dir / 'a-skill'
    skill.mkdir(parents=True)
    req = skill / 'requirements.txt'
    req.write_text('reportlab==4.2.5\n', encoding='utf-8')
    venv = tmp_path / '.venv'
    venv_bin_dir(venv).mkdir(parents=True)
    venv_python(venv).write_text('fake', encoding='utf-8')
    (mgr._dest_dir / '.sync_meta.json').write_text(
        json.dumps({}), encoding='utf-8'
    )
    seen = _capture_async(monkeypatch)
    monkeypatch.setattr(ep, 'skills_sync', mgr)
    monkeypatch.setattr(
        ep,
        'workspace_manager',
        type(
            'W',
            (),
            {
                'venv_dir': venv,
            },
        )(),
    )
    with patch('app.workspace.skills_sync.VIBE_SELLER_DIR', tmp_path):
        preparer = ep.EnvPrepare()
        ok = await preparer._install_one('a-skill', req)
    assert ok is True
    assert 'pip' in seen['cmd'], 'the install did not run'
    _assert_env(seen['env'], network)
    assert [u for u, _ in network] == _PYPI_INSTALL


def test_claude_cli_install_step_asks_no_network(monkeypatch, tmp_path):
    """``install.cjs`` only links the binary npm already fetched: no
    probe (it would cost up to a probe timeout for nothing)."""
    package = tmp_path.joinpath('node_modules', *claude_cli_install.PACKAGE)
    package.mkdir(parents=True)
    (package / 'install.cjs').write_text('//\n', encoding='utf-8')
    monkeypatch.setattr(claude_cli_install, 'runs', lambda cli_path: False)
    monkeypatch.setattr(
        claude_cli_install.shutil, 'which', lambda name: '/usr/bin/node'
    )
    # A proxy that a download WOULD have to probe.
    monkeypatch.setenv('HTTPS_PROXY', 'http://127.0.0.1:7890')
    probed = []
    monkeypatch.setattr(
        system_proxy, 'reaches', lambda u, p: probed.append(u) or True
    )
    seen = _capture_run(monkeypatch, claude_cli_install)
    claude_cli_install.finish(tmp_path)
    assert seen['cmd'][-1] == 'install.cjs'
    assert probed == []


def test_upgrade_of_the_claude_cli_through_npm(network, monkeypatch, tmp_path):
    """The prepare of the next release's CLI is the npm download now."""
    monkeypatch.setattr(
        claude_cli_install,
        'npm_install_argv',
        lambda prefix, spec: ['npm', 'install', 'x'],
    )
    monkeypatch.setattr(claude_cli_install, 'finish', lambda home: 0)
    seen = _capture_run(monkeypatch, claude_cli_install)
    assert claude_cli_install.prepare(tmp_path / 'stage') == 0
    assert seen['cmd'][0] == 'npm'
    _assert_env(seen['env'], network)
    assert [u for u, _ in network] == [system_proxy.NPM]


# -- updates ------------------------------------------------------------


@pytest.fixture
def uv_tool_install(monkeypatch):
    """A uv-tool install of 1.0.0 whose uv and base python exist."""
    monkeypatch.setattr(pip_update.shutil, 'which', lambda name: '/usr/bin/uv')
    monkeypatch.setattr(pip_update, 'prefetch_python', lambda: '/usr/bin/py')
    monkeypatch.setattr(pip_update, 'is_windows_bundle', lambda: False)
    monkeypatch.setattr(pip_update, 'get_version', lambda: '1.0.0')
    monkeypatch.setattr(
        pip_update.upgrade_restart, 'installed_version', lambda: '1.0.0'
    )


@pytest.mark.parametrize(
    'step',
    [
        lambda: pip_update.warm('9.9.9'),
        lambda: pip_update.pre_install_browser('9.9.9'),
        lambda: pip_update.prepare_claude_cli('9.9.9', Path('/home')),
        pip_update.keep_rollback_warm,
    ],
    ids=[
        'the release',
        'its browser',
        'its Claude Code CLI',
        'the rollback copy',
    ],
)
def test_the_update_prefetch_asks_about_the_index(
    network, monkeypatch, uv_tool_install, step
):
    seen = _capture_run(monkeypatch, pip_update)
    step()
    assert seen['cmd'][:3] == ['/usr/bin/uv', 'tool', 'run']
    _assert_env(seen['env'], network)
    assert [u for u, _ in network] == _PYPI_INSTALL


def test_the_offline_check_asks_no_network(monkeypatch, uv_tool_install):
    """``--offline`` reads nothing from the network: no probe, and the
    env as it is."""
    monkeypatch.setenv('HTTPS_PROXY', 'http://127.0.0.1:7890')
    monkeypatch.setattr(pip_update, 'find_links', lambda: [])
    monkeypatch.setattr(
        system_proxy, 'reaches', lambda u, p: pytest.fail('probed')
    )
    seen = _capture_run(monkeypatch, pip_update)
    assert pip_update.offline_apply_proven('9.9.9') is None
    assert '--offline' in seen['cmd']
    assert seen['env'] is None


def test_the_switch_asks_no_network(monkeypatch, tmp_path):
    """``vibe-seller upgrade --prepared`` (what the apply helper runs)
    installs from the cache the prepare filled: ``--offline``, no probe,
    the env as it is."""
    monkeypatch.setenv('HTTPS_PROXY', 'http://127.0.0.1:7890')
    monkeypatch.setattr(uv_tool.shutil, 'which', lambda name: '/usr/bin/uv')
    monkeypatch.setattr(uv_tool, 'receipt_path', lambda: tmp_path / 'r.toml')
    monkeypatch.setattr(
        system_proxy, 'reaches', lambda u, p: pytest.fail('probed')
    )
    seen = _capture_run(monkeypatch, uv_tool)
    assert uv_tool.install_exactly('9.9.9', offline=True, python='/py') == 0
    assert seen['cmd'] == [
        'uv',
        'tool',
        'install',
        '--force',
        '--offline',
        '--python',
        '/py',
        'vibe-seller==9.9.9',
    ]
    assert seen['env'] is None


def test_the_apply_asks_about_the_index(network, monkeypatch, tmp_path):
    """``vibe-seller upgrade --version``, what the apply helper runs."""
    monkeypatch.setattr(uv_tool.shutil, 'which', lambda name: '/usr/bin/uv')
    monkeypatch.setattr(uv_tool, 'receipt_path', lambda: tmp_path / 'r.toml')
    seen = _capture_run(monkeypatch, uv_tool)
    assert uv_tool.install_exactly('9.9.9') == 0
    assert seen['cmd'][-1] == 'vibe-seller==9.9.9'
    _assert_env(seen['env'], network)
    assert [u for u, _ in network] == _PYPI_INSTALL


def test_a_plain_upgrade_asks_about_the_index(
    network, monkeypatch, uv_tool_install
):
    """A plain ``vibe-seller upgrade`` learns its target from the index,
    through uv, on the decided path."""
    seen = {}

    def fake_run(cmd, *a, **kw):
        seen['cmd'] = cmd
        seen['env'] = kw.get('env')
        return subprocess.CompletedProcess(cmd, 0, 'vibe-seller 9.9.9\n', '')

    monkeypatch.setattr(pip_update.subprocess, 'run', fake_run)
    assert pip_update.latest_on_index() == '9.9.9'
    assert seen['cmd'][:5] == [
        '/usr/bin/uv',
        'tool',
        'run',
        '--from',
        'vibe-seller@latest',
    ]
    _assert_env(seen['env'], network)
    assert [u for u, _ in network] == _PYPI_INSTALL


def test_the_pypi_release_list_takes_the_decided_path(network, monkeypatch):
    """``upgrade --nightly`` reads every release from PyPI in-process."""
    opened = []

    class _Opener:
        def open(self, req, timeout):
            opened.append(req)
            return io.BytesIO(b'{"releases": {"9.9.9": [{}]}}')

    monkeypatch.setattr(
        system_proxy.urllib.request, 'build_opener', lambda *h: _Opener()
    )
    monkeypatch.setattr(
        system_proxy.urllib.request,
        'urlopen',
        lambda req, timeout: _Opener().open(req, timeout),
    )
    assert cli._pypi_versions() == ['9.9.9']
    assert [u for u, _ in network] == [cli._PYPI_JSON_URL]
