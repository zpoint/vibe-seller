"""Which package source a download takes (``app/download_sources.py``).

The probes run for real, over sockets, against local indexes that are
fast, slow, flaky, broken or down (``tests/fake_pypi_index.py``); the
installs in ``test_download_sources_install.py`` then run real ``uv``.
"""

from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from app import download_sources as ds, system_proxy
from tests.fake_pypi_index import FakeIndex, dead_url

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    """Extra sources ON (the suite turns them off), nothing the user
    configured, and a direct network: no proxy from the env or the OS
    may carry a probe to 127.0.0.1."""
    monkeypatch.setenv('VIBE_SELLER_MIRROR', '')
    for var in (
        *ds.PYPI_VARS,
        *ds.NPM_VARS,
        *ds.PYTHON_VARS,
        *system_proxy.PROXY_VARS,
        'VIBE_PYPI_INDEXES',
        'VIBE_NPM_REGISTRIES',
        'VIBE_PYTHON_BUILD_MIRRORS',
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(system_proxy.urllib.request, 'getproxies', dict)
    monkeypatch.setattr(system_proxy, '_platform_proxies', dict)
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


# ── which candidates ────────────────────────────────────


def test_the_users_own_index_is_the_only_one(monkeypatch):
    monkeypatch.setenv('PIP_INDEX_URL', 'https://corp.example/simple/')
    assert ds.candidates(ds.PYPI_KIND) == ['https://corp.example/simple/']
    assert ds.pypi_indexes() == ['https://corp.example/simple/']


def test_with_extra_sources_off_only_the_official_one(monkeypatch):
    monkeypatch.setenv('VIBE_SELLER_MIRROR', 'off')
    assert ds.candidates(ds.PYPI_KIND) == [ds.PYPI]
    assert ds.candidates(ds.NPM_KIND) == [ds.NPM]
    assert ds.candidates(ds.PYTHON_KIND) == [ds.PYTHON_BUILDS]


def test_the_default_candidates_start_with_the_official_host():
    cands = ds.candidates(ds.PYPI_KIND)
    assert cands[0] == ds.PYPI
    assert set(ds.PYPI_MIRRORS) <= set(cands)


def test_the_candidate_list_can_be_replaced(monkeypatch):
    monkeypatch.setenv(
        'VIBE_PYPI_INDEXES', 'https://a.test/s/, https://b.test/s/'
    )
    assert ds.candidates(ds.PYPI_KIND) == [
        'https://a.test/s/',
        'https://b.test/s/',
    ]


# ── the probe ───────────────────────────────────────────


def test_wheel_link_resolves_a_relative_mirror_link():
    page = '<a href="../../packages/ab/pip-1-py3-none-any.whl#sha256=x">p</a>'
    got = ds.wheel_link(page, 'https://m.test/pypi/simple/pip/')
    assert got == 'https://m.test/pypi/packages/ab/pip-1-py3-none-any.whl'


def test_wheel_link_takes_the_newest_wheel_and_skips_sdists():
    page = (
        '<a href="https://f.test/pip-1.whl">1</a>'
        '<a href="https://f.test/pip-2.tar.gz">2</a>'
        '<a href="https://f.test/pip-3.whl#sha256=y">3</a>'
    )
    assert ds.wheel_link(page, 'https://i.test/') == 'https://f.test/pip-3.whl'


def test_a_working_index_passes_the_probe(indexes):
    idx = indexes('ok')
    ds.probe_pypi(idx.url)
    assert idx.files_read(), 'the probe never read the file host'


@pytest.mark.parametrize('mode', ['broken'])
def test_an_unusable_index_fails_the_probe(indexes, mode):
    with pytest.raises(Exception):
        ds.probe_pypi(indexes(mode).url)


def test_a_dead_index_fails_the_probe():
    with pytest.raises(OSError):
        ds.probe_pypi(dead_url())


# ── the race ────────────────────────────────────────────


def test_the_fast_index_wins_over_a_slow_official_one(indexes, monkeypatch):
    slow, fast = indexes('slow', rate=50 * 1024), indexes('ok')
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{slow.url},{fast.url}')
    start = time.monotonic()
    assert ds.pypi_indexes() == [fast.url, slow.url]
    assert time.monotonic() - start < 4, 'the race waited for the slow one'


def test_a_dead_and_a_broken_index_lose_to_a_working_one(indexes, monkeypatch):
    dead, broken, ok = dead_url(), indexes('broken').url, indexes('ok').url
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{dead},{broken},{ok}')
    assert ds.pypi_indexes()[0] == ok


def test_a_flaky_index_that_fails_its_probe_is_not_first(indexes, monkeypatch):
    flaky, ok = indexes('flaky', fail_first=5), indexes('ok')
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{flaky.url},{ok.url}')
    assert ds.pypi_indexes()[0] == ok.url


def test_when_every_probe_fails_the_order_is_kept(monkeypatch):
    a, b = dead_url(), dead_url()
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{a},{b}')
    assert ds.pypi_indexes() == [a, b]


# ── the cache ───────────────────────────────────────────


def test_a_ranking_is_reused_while_fresh(indexes, monkeypatch):
    fast = indexes('ok')
    other = indexes('ok')
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{other.url},{fast.url}')
    first = ds.pypi_indexes()
    before = len(fast.requests) + len(other.requests)
    assert ds.pypi_indexes() == first
    assert len(fast.requests) + len(other.requests) == before


def test_a_stale_ranking_is_served_and_refreshed_behind(indexes, monkeypatch):
    """A network that changed is noticed without making anyone wait."""
    a, b = indexes('ok'), indexes('ok')
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{a.url},{b.url}')
    old = [b.url, a.url]
    real_race = ds.race
    # Seed the cache THROUGH the product path (never hand-build the
    # entry — its layout is the module's own business): a race that
    # picks the slow index, one order() call to store it.
    monkeypatch.setattr(ds, 'race', lambda cands, probe: list(old))
    assert ds.pypi_indexes() == old
    monkeypatch.setattr(ds, 'race', real_race)
    # The entry is now stale — NEGATIVE, not zero: the staleness
    # check is ``delta > FRESH_S``, and Windows' monotonic clock ticks
    # at ~15.6 ms, so a fresh zero delta is not ``> 0`` within one
    # tick (observed as "no background refresh" on windows-latest).
    monkeypatch.setattr(ds, 'FRESH_S', -1.0)
    refreshed = threading.Event()
    seen = []
    real = ds._rank_now

    def spy(kind, cands):
        out = real(kind, cands)
        seen.append(out)
        refreshed.set()
        return out

    monkeypatch.setattr(ds, '_rank_now', spy)
    assert ds.pypi_indexes() == old  # served at once, stale
    assert refreshed.wait(10), 'no background refresh'
    assert seen and set(seen[0]) == {a.url, b.url}


def test_a_changed_candidate_list_is_ranked_again(indexes, monkeypatch):
    a, b = indexes('ok'), indexes('ok')
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{a.url}')
    assert ds.pypi_indexes() == [a.url]
    monkeypatch.setenv('VIBE_PYPI_INDEXES', f'{dead_url()},{b.url}')
    assert ds.pypi_indexes()[0] == b.url


# ── what children get ───────────────────────────────────


def _fixed(monkeypatch, pypi=None, npm=None, python=None):
    table = {'pypi': pypi, 'npm': npm, 'python': python}

    def order(kind):
        return table[kind.name] or ds.candidates(kind)

    monkeypatch.setattr(ds, 'order', order)


def test_a_mirror_index_is_handed_to_uv_and_pip(monkeypatch):
    mirror = ds.PYPI_MIRRORS[0]
    _fixed(monkeypatch, pypi=[mirror, ds.PYPI], python=[ds.PYTHON_BUILDS])
    env = ds.source_env(mirror)
    assert env == {'UV_DEFAULT_INDEX': mirror, 'PIP_INDEX_URL': mirror}


def test_the_official_index_adds_no_var(monkeypatch):
    _fixed(monkeypatch, python=[ds.PYTHON_BUILDS])
    assert ds.source_env(ds.PYPI) == {}


def test_the_python_build_mirror_when_it_is_quicker(monkeypatch):
    _fixed(monkeypatch, python=[ds.PYTHON_BUILDS_MIRROR, ds.PYTHON_BUILDS])
    env = ds.source_env(ds.PYPI)
    assert env == {'UV_PYTHON_INSTALL_MIRROR': ds.PYTHON_BUILDS_MIRROR}


def test_a_users_own_sources_are_never_overridden(monkeypatch):
    monkeypatch.setenv('UV_DEFAULT_INDEX', 'https://corp.example/simple/')
    monkeypatch.setenv('UV_PYTHON_INSTALL_MIRROR', 'https://corp.example/py')
    _fixed(monkeypatch, python=[ds.PYTHON_BUILDS_MIRROR])
    assert ds.source_env(ds.PYPI_MIRRORS[0]) == {}


def test_the_agent_gets_the_quickest_sources_and_no_proxy(monkeypatch):
    mirror = ds.PYPI_MIRRORS[1]
    _fixed(
        monkeypatch,
        pypi=[mirror, ds.PYPI],
        npm=[ds.NPMMIRROR, ds.NPM],
        python=[ds.PYTHON_BUILDS_MIRROR, ds.PYTHON_BUILDS],
    )
    _no_os_proxy(monkeypatch)
    env = {'PATH': '/bin'}
    ds.apply_agent_sources(env)
    assert env == {
        'PATH': '/bin',
        'UV_DEFAULT_INDEX': mirror,
        'PIP_INDEX_URL': mirror,
        'UV_PYTHON_INSTALL_MIRROR': ds.PYTHON_BUILDS_MIRROR,
        'npm_config_registry': ds.NPMMIRROR,
    }


def _no_os_proxy(monkeypatch):
    """A machine whose OS has no proxy — nothing to bypass."""
    monkeypatch.setattr(system_proxy, '_platform_proxies', dict)
    monkeypatch.setattr(system_proxy.urllib.request, 'getproxies', dict)


def _os_proxy(monkeypatch, decision):
    """An OS proxy the download decision answered with *decision*."""
    monkeypatch.setattr(
        system_proxy,
        '_platform_proxies',
        lambda: {'https': 'http://os:7890'},
    )
    monkeypatch.setattr(
        system_proxy.urllib.request,
        'getproxies',
        lambda: {'https': 'http://os:7890'},
    )
    monkeypatch.setattr(system_proxy, 'decide_download_env', decision)


def test_a_direct_decision_names_the_sources_hosts_only(monkeypatch):
    """The OS proxy was rejected for the sources: the agent's own uv /
    pip (which read the OS proxy themselves) must go direct for THOSE
    hosts — named one by one, never '*' (the model endpoint keeps
    whatever path it has)."""
    mirror = ds.PYPI_MIRRORS[1]
    _fixed(
        monkeypatch,
        pypi=[mirror, ds.PYPI],
        npm=[ds.NPMMIRROR, ds.NPM],
        python=[ds.PYTHON_BUILDS_MIRROR, ds.PYTHON_BUILDS],
    )
    _os_proxy(
        monkeypatch,
        lambda targets: system_proxy.Decision(
            {}, None, (('http://os:7890', ('mirrors',)),)
        ),
    )
    env = {'PATH': '/bin'}
    ds.apply_agent_sources(env)
    assert set(env['NO_PROXY'].split(',')) == {
        'mirrors.cloud.tencent.com',
        'registry.npmmirror.com',
    }
    assert env['no_proxy'] == env['NO_PROXY']
    assert '*' not in env['NO_PROXY']


def test_pypi_orgs_file_host_is_named_too(monkeypatch):
    """pypi.org serves wheels from files.pythonhosted.org — an installer
    reading the OS proxy would reach for that host as well."""
    _fixed(
        monkeypatch,
        pypi=[ds.PYPI, ds.PYPI_MIRRORS[0]],
        npm=[ds.NPM],
        python=[ds.PYTHON_BUILDS],
    )
    _os_proxy(
        monkeypatch,
        lambda targets: system_proxy.Decision(
            {}, None, (('http://os:7890', ('pypi',)),)
        ),
    )
    env = {}
    ds.apply_agent_sources(env)
    assert 'files.pythonhosted.org' in env['NO_PROXY']
    assert 'pypi.org' in env['NO_PROXY']


def test_the_install_env_probes_the_file_host_too(monkeypatch):
    """The proxy decision for an install from pypi.org must ask about
    files.pythonhosted.org as well — a proxy that reaches the index
    but not the host the wheels live on is no path for the install.
    A mirror serves files itself: its own URL is the whole question."""
    seen = []
    monkeypatch.setattr(
        system_proxy,
        'checked_download_env',
        lambda targets: seen.append(targets) or {},
    )
    ds.pypi_install_env(ds.PYPI)
    assert seen == [(ds.PYPI, 'https://files.pythonhosted.org/')]
    ds.pypi_install_env(ds.PYPI_MIRRORS[0])
    assert seen[-1] == (ds.PYPI_MIRRORS[0],)


def test_the_agent_decision_asks_about_the_file_host(monkeypatch):
    """The OS-proxy decision behind the agent's NO_PROXY naming is
    made against the file host too, not just the index."""
    _fixed(monkeypatch, pypi=[ds.PYPI], npm=[ds.NPM], python=[ds.PYTHON_BUILDS])
    seen = []
    _os_proxy(
        monkeypatch,
        lambda targets: seen.append(targets)
        or system_proxy.Decision({}, 'http://os:7890'),
    )
    ds.apply_agent_sources({})
    assert 'https://files.pythonhosted.org/' in seen[0]


def test_no_no_proxy_when_the_sources_take_the_proxy(monkeypatch):
    mirror = ds.PYPI_MIRRORS[0]
    _fixed(monkeypatch, pypi=[mirror], npm=[ds.NPMMIRROR])
    _os_proxy(
        monkeypatch,
        lambda targets: system_proxy.Decision({}, 'http://os:7890'),
    )
    env = {'PATH': '/bin'}
    ds.apply_agent_sources(env)
    assert 'NO_PROXY' not in env and 'no_proxy' not in env


def test_an_existing_no_proxy_is_appended_to_never_replaced(monkeypatch):
    mirror = ds.PYPI_MIRRORS[0]
    _fixed(monkeypatch, pypi=[mirror], npm=[ds.NPM], python=[ds.PYTHON_BUILDS])
    _os_proxy(
        monkeypatch,
        lambda targets: system_proxy.Decision(
            {}, None, (('http://os:7890', ('mirrors',)),)
        ),
    )
    env = {'NO_PROXY': 'localhost,127.0.0.1'}
    ds.apply_agent_sources(env)
    assert env['NO_PROXY'] == (
        f'localhost,127.0.0.1,{ds.urlsplit(mirror).hostname}'
    )


def test_the_off_switch_names_the_hosts_without_probing(monkeypatch):
    """VIBE_SELLER_PROXY=off: the download decision is direct outright
    (nothing may be probed), but an OS proxy still exists for uv/pip
    to find on their own — the sources' hosts are named. getproxies()
    is patched to what it REALLY returns with the switch exported: the
    switch itself ends in `_proxy`, so it hides the OS settings behind
    a bogus entry — the OS must be asked directly."""
    monkeypatch.setenv('VIBE_SELLER_PROXY', 'off')
    mirror = ds.PYPI_MIRRORS[0]
    _fixed(monkeypatch, pypi=[mirror], npm=[ds.NPM], python=[ds.PYTHON_BUILDS])
    monkeypatch.setattr(
        system_proxy, '_platform_proxies', lambda: {'https': 'http://os:7890'}
    )
    monkeypatch.setattr(
        system_proxy.urllib.request,
        'getproxies',
        lambda: {'vibe_seller': 'off'},
    )
    monkeypatch.setattr(
        system_proxy,
        'decide_download_env',
        lambda targets: pytest.fail('probed with the proxy switched off'),
    )
    env = {}
    ds.apply_agent_sources(env)
    assert env['NO_PROXY'] == ds.urlsplit(mirror).hostname


def test_no_no_proxy_without_an_os_proxy(monkeypatch):
    """Nothing for an installer to pick up on its own machine."""
    mirror = ds.PYPI_MIRRORS[0]
    _fixed(monkeypatch, pypi=[mirror], npm=[ds.NPM], python=[ds.PYTHON_BUILDS])
    _no_os_proxy(monkeypatch)
    env = {}
    ds.apply_agent_sources(env)
    assert 'NO_PROXY' not in env and 'no_proxy' not in env


def test_the_agent_keeps_a_source_its_env_already_names(monkeypatch):
    _fixed(monkeypatch, pypi=[ds.PYPI_MIRRORS[0]], npm=[ds.NPMMIRROR])
    env = {
        'PIP_INDEX_URL': 'https://corp/s/',
        'npm_config_registry': 'https://n/',
    }
    ds.apply_agent_sources(env)
    assert env['PIP_INDEX_URL'] == 'https://corp/s/'
    assert env['npm_config_registry'] == 'https://n/'
    assert 'UV_DEFAULT_INDEX' not in env


def test_the_agent_launch_survives_a_failing_pick(monkeypatch):
    def boom(kind):
        raise RuntimeError('network gone')

    monkeypatch.setattr(ds, 'order', boom)
    env = {}
    ds.apply_agent_sources(env)
    assert env == {}


# ── install with fallback ───────────────────────────────


def test_a_failed_install_is_tried_on_the_next_index(monkeypatch):
    _fixed(
        monkeypatch,
        pypi=['https://a.test/s/', 'https://b.test/s/', 'https://c.test/s/'],
    )
    monkeypatch.setattr(system_proxy, 'checked_download_env', lambda t: {})
    ran = []

    def run(env):
        ran.append(env.get('UV_DEFAULT_INDEX'))
        return 1 if len(ran) == 1 else 0

    assert ds.run_pypi_install(run) == 0
    assert ran == ['https://a.test/s/', 'https://b.test/s/']


def test_an_install_tries_two_indexes_at_most(monkeypatch):
    _fixed(
        monkeypatch,
        pypi=['https://a.test/s/', 'https://b.test/s/', 'https://c.test/s/'],
    )
    monkeypatch.setattr(system_proxy, 'checked_download_env', lambda t: {})
    ran = []
    assert ds.run_pypi_install(lambda env: ran.append(env) or 7) == 7
    assert len(ran) == 2


def test_a_timeout_on_the_first_index_propagates_at_once(monkeypatch):
    """A hung index is the caller's timeout, not a failed install: the
    ``TimeoutExpired`` from ``subprocess.run`` propagates immediately —
    a second index would burn the same wall-clock budget again and the
    update cycle's own failure handling takes over."""
    import subprocess  # noqa: PLC0415 — mirrors the product import

    _fixed(monkeypatch, pypi=['https://a.test/s/', 'https://b.test/s/'])
    monkeypatch.setattr(system_proxy, 'checked_download_env', lambda t: {})
    ran = []

    def run(env):
        ran.append(env.get('UV_DEFAULT_INDEX'))
        raise subprocess.TimeoutExpired(cmd='uv pip install', timeout=900)

    with pytest.raises(subprocess.TimeoutExpired):
        ds.run_pypi_install(run)
    assert ran == ['https://a.test/s/']  # no second try


def test_the_proxy_is_decided_for_the_index_actually_used(monkeypatch):
    _fixed(monkeypatch, pypi=['https://a.test/s/', 'https://b.test/s/'])
    asked = []
    monkeypatch.setattr(
        system_proxy, 'checked_download_env', lambda t: asked.append(t) or {}
    )
    ds.run_pypi_install(lambda env: 1)
    assert asked == [('https://a.test/s/',), ('https://b.test/s/',)]


async def test_the_async_runner_falls_back_too(monkeypatch):
    _fixed(monkeypatch, pypi=['https://a.test/s/', 'https://b.test/s/'])
    monkeypatch.setattr(system_proxy, 'checked_download_env', lambda t: {})
    seen = []

    async def run(env):
        seen.append(env.get('UV_DEFAULT_INDEX'))
        return len(seen) == 2

    assert await ds.run_pypi_install_async(run) is True
    assert seen == ['https://a.test/s/', 'https://b.test/s/']


def test_a_losing_probe_never_holds_the_process_open():
    """A short-lived command that raced its sources (`vibe-seller
    prepare-claude-cli`) must exit when its work is done, not when the
    slowest mirror finishes answering its probe."""
    code = (
        'import time\n'
        'from app import download_sources as ds\n'
        "ds.race(['fast', 'slow'], "
        "lambda u: time.sleep(0 if u == 'fast' else 60))\n"
    )
    start = time.monotonic()
    subprocess.run(
        [sys.executable, '-c', code],
        cwd=Path(ds.__file__).resolve().parents[1],
        check=True,
        timeout=30,
    )
    assert time.monotonic() - start < 20


def test_a_trickling_source_fails_its_probe_in_bounded_time(
    indexes, monkeypatch
):
    """Every read answering within the socket timeout is not enough: a
    source that trickles is a slow source, and its probe gives up."""
    slow = indexes('slow', rate=8 * 1024)
    monkeypatch.setattr(ds, 'PROBE_TIMEOUT_S', 0.5)
    start = time.monotonic()
    with pytest.raises(TimeoutError):
        ds.probe_pypi(slow.url)
    assert time.monotonic() - start < 10
