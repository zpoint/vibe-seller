"""Real ``uv`` installs take the source ``download_sources`` picked.

Every test here runs the actual installer (``uv pip install``) into a
real venv, against local indexes (``tests/fake_pypi_index.py``) that
are fast, slow, broken, down or lagging behind a release — and checks
which index the installer READ, from the index's own request log. No
network beyond 127.0.0.1.
"""

import json
from pathlib import Path
import shutil
import subprocess
from unittest.mock import patch

import pytest

from app import download_sources as ds, system_proxy, uv_tool
from app.platform import venv_python
from app.workspace import env_prepare as ep, skills_sync
from tests.fake_pypi_index import FakeIndex, dead_url

pytestmark = pytest.mark.unit

UV = shutil.which('uv')


@pytest.fixture(autouse=True)
def _direct(monkeypatch, tmp_path):
    """Sources on, nothing configured, no proxy, a private uv cache (a
    shared one would let a wheel cached by one test satisfy another's
    install without reading its index)."""
    assert UV, 'these tests run the real uv'
    monkeypatch.setenv('VIBE_SELLER_MIRROR', '')
    for var in (*ds.PYPI_VARS, *ds.PYTHON_VARS, *system_proxy.PROXY_VARS):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv('UV_CACHE_DIR', str(tmp_path / 'uv-cache'))
    monkeypatch.setattr(system_proxy.urllib.request, 'getproxies', dict)
    monkeypatch.setattr(system_proxy, '_platform_proxies', dict)
    # No Python download in these tests: keep that source off.
    monkeypatch.setenv('VIBE_PYTHON_BUILD_MIRRORS', ds.PYTHON_BUILDS)
    ds.reset_for_tests()
    yield
    ds.reset_for_tests()


@pytest.fixture
def indexes():
    started = []

    def make(mode='ok', **kw):
        idx = FakeIndex(mode=mode, **kw).start()
        started.append(idx)
        return idx

    yield make
    for idx in started:
        idx.stop()


@pytest.fixture
def venv(tmp_path):
    path = tmp_path / 'venv'
    subprocess.run([UV, 'venv', '-q', str(path)], check=True)
    return path


def installed(venv: Path) -> str | None:
    """The version of vs-probe-pkg in *venv*, or None."""
    out = subprocess.run(
        [
            str(venv_python(venv)),
            '-c',
            'import vs_probe_pkg_mod as m; print(m.VERSION)',
        ],
        capture_output=True,
        text=True,
        encoding='utf-8',
    )
    return out.stdout.strip() or None


def uv_install(venv: Path, spec: str):
    def run(env):
        return subprocess.run(
            [UV, 'pip', 'install', spec, '--python', str(venv_python(venv))],
            env=env,
            capture_output=True,
            text=True,
            encoding='utf-8',
        )

    return run


def test_the_install_reads_the_index_that_won(indexes, venv, monkeypatch):
    slow = indexes('slow', rate=30 * 1024)
    fast = indexes('ok')
    monkeypatch.setenv(
        'VIBE_PYPI_INDEXES', f'{slow.url},{dead_url()},{fast.url}'
    )
    done = ds.run_pypi_install(uv_install(venv, 'vs-probe-pkg'))
    assert done.returncode == 0, done.stderr
    assert installed(venv) == '1.1.0'
    assert any('vs_probe_pkg' in p for p in fast.files_read())
    assert not any('vs_probe_pkg' in p for p in slow.files_read())


def test_a_mirror_behind_a_release_falls_back(indexes, venv, monkeypatch):
    """The quick mirror has not caught up with 1.1.0 yet: the install
    fails there and succeeds against the next index."""
    lagging = indexes('lagging')
    official = indexes('slow', rate=200 * 1024)
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{official.url},{lagging.url}')
    assert ds.pypi_indexes()[0] == lagging.url
    done = ds.run_pypi_install(uv_install(venv, 'vs-probe-pkg==1.1.0'))
    assert done.returncode == 0, done.stderr
    assert installed(venv) == '1.1.0'
    assert any('vs_probe_pkg' in p for p in official.files_read())


def test_an_index_that_breaks_after_the_race_falls_back(
    indexes, venv, monkeypatch
):
    winner, other = indexes('ok'), indexes('ok')
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{other.url},{winner.url}')
    # Seed the cache THROUGH the product path (never hand-build the
    # entry): a race that picks the winner, one order() call to store
    # it with whatever shape and fingerprint the module uses.
    real_race = ds.race
    monkeypatch.setattr(
        ds, 'race', lambda cands, probe: [winner.url, other.url]
    )
    assert ds.pypi_indexes() == [winner.url, other.url]
    monkeypatch.setattr(ds, 'race', real_race)
    winner.mode = 'broken'  # the network changed under the cached pick
    done = ds.run_pypi_install(uv_install(venv, 'vs-probe-pkg'))
    assert done.returncode == 0, done.stderr
    assert any('vs_probe_pkg' in p for p in other.files_read())
    assert 'pypi' not in ds._ranked, 'the failed pick was kept'


def test_uv_tool_installs_take_the_shared_runner(indexes, venv, monkeypatch):
    fast = indexes('ok')
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{dead_url()},{fast.url}')
    cmd = [
        UV,
        'pip',
        'install',
        'vs-probe-pkg',
        '--python',
        str(venv_python(venv)),
    ]
    assert uv_tool.run_from_index(cmd) == 0
    assert installed(venv) == '1.1.0'


async def test_skill_requirements_install_from_the_quick_index(
    indexes, venv, monkeypatch, tmp_path
):
    """The ONE skill-dependency installer (EnvPrepare), end to end."""
    slow = indexes('slow', rate=30 * 1024)
    fast = indexes('ok')
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{slow.url},{fast.url}')
    mgr = skills_sync.SkillsSyncManager()
    mgr._dest_dir = tmp_path / '.claude' / 'skills'
    skill = mgr._dest_dir / 'a-skill'
    skill.mkdir(parents=True)
    req = skill / 'requirements.txt'
    req.write_text('vs-probe-pkg\n', encoding='utf-8')
    (mgr._dest_dir / '.sync_meta.json').write_text(json.dumps({}), 'utf-8')
    monkeypatch.setattr(ep, 'skills_sync', mgr)
    monkeypatch.setattr(
        ep, 'workspace_manager', type('W', (), {'venv_dir': venv})()
    )
    with patch('app.workspace.skills_sync.VIBE_SELLER_DIR', tmp_path):
        assert await ep.EnvPrepare()._install_one('a-skill', req) is True
        assert mgr.dep_recorded('a-skill')
    assert installed(venv) == '1.1.0'
    assert any('vs_probe_pkg' in p for p in fast.files_read())


def test_an_agents_own_install_reads_the_chosen_index(
    indexes, venv, monkeypatch
):
    """What a task agent runs mid-task — a bare ``uv pip install`` with
    no index flag — reads the index its launch env names."""
    slow = indexes('slow', rate=30 * 1024)
    fast = indexes('ok')
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{slow.url},{fast.url}')
    env = dict(ds.os.environ)
    ds.apply_agent_sources(env)
    assert env['UV_DEFAULT_INDEX'] == fast.url
    done = subprocess.run(
        [
            UV,
            'pip',
            'install',
            'vs-probe-pkg',
            '--python',
            str(venv_python(venv)),
        ],
        env=env,
        capture_output=True,
        text=True,
        encoding='utf-8',
    )
    assert done.returncode == 0, done.stderr
    assert any('vs_probe_pkg' in p for p in fast.files_read())
    assert not any('vs_probe_pkg' in p for p in slow.files_read())


def test_an_agents_pip_install_reads_it_too(indexes, venv, monkeypatch):
    """An agent that reaches for plain ``pip`` gets the same index."""
    fast = indexes('ok')
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{dead_url()},{fast.url}')
    # pip from the interpreter's own bundle — no network.
    subprocess.run(
        [str(venv_python(venv)), '-m', 'ensurepip'],
        check=True,
        capture_output=True,
    )
    env = dict(ds.os.environ)
    ds.apply_agent_sources(env)
    done = subprocess.run(
        [str(venv_python(venv)), '-m', 'pip', 'install', '-q', 'vs-probe-pkg'],
        env=env,
        capture_output=True,
        text=True,
        encoding='utf-8',
    )
    assert done.returncode == 0, done.stderr
    assert installed(venv) == '1.1.0'
    assert any('vs_probe_pkg' in p for p in fast.files_read())
