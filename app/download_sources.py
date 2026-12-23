"""Which source a package download comes from — fastest first.

``system_proxy`` decides the network PATH a download takes (a working
proxy, or direct). This module decides the SOURCE: for each kind of
package there is the official host and mirrors that serve the same
files, and from mainland China the official one is often the slow one
by two orders of magnitude (pypi.org's files at tens of KB/s direct,
a mainland PyPI mirror at over 10 MB/s). Abroad it is the other way
round. So nothing is assumed: the sources are timed.

Every install and download asks here, never decides for itself:

* ``order(kind)`` — the sources, quickest first. Each candidate is
  timed with one small real read (for PyPI: the ``pip`` project page
  and the first 256 KB of a wheel from its file host, which is the
  slow part); the first to finish leads, the rest keep their given
  order (the official host first), which is the fallback order. The
  answer is cached and refreshed in the background once stale, so
  only the very first install of a process waits for the probes.
* ``pypi_install_env(index)`` — the ``env=`` for a ``uv``/``pip``
  child: the proxy decision for that index plus the index itself
  (``UV_DEFAULT_INDEX`` / ``PIP_INDEX_URL``) and the Python-build
  mirror ``uv`` downloads interpreters from.
* ``run_pypi_install`` / ``run_pypi_install_async`` — run an install
  against the quickest index and, if it fails, once more against the
  next one (a mirror can lag a release by minutes; a host can drop).
* ``apply_agent_sources(env)`` — the same choice for a task agent's
  own ``uv pip install`` / ``npm install`` mid-task.

What the user configured always wins and is used alone: an exported
``UV_DEFAULT_INDEX`` / ``UV_INDEX_URL`` / ``PIP_INDEX_URL`` (a company
mirror), ``npm_config_registry`` or ``UV_PYTHON_INSTALL_MIRROR``. With
extra sources switched off (``VIBE_SELLER_MIRROR=off``, as the test
suite does) every kind has its official source only and no env var is
added: the plain behaviour.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import dataclasses
import html.parser
import logging
import os
import queue
import subprocess
import threading
import time
from urllib.parse import urljoin, urlsplit
import urllib.request

from app import system_proxy, upstream
from app.env_options import Options

logger = logging.getLogger(__name__)

PYPI = 'https://pypi.org/simple/'
PYPI_MIRRORS = (
    'https://mirrors.aliyun.com/pypi/simple/',
    'https://mirrors.cloud.tencent.com/pypi/simple/',
    'https://pypi.tuna.tsinghua.edu.cn/simple/',
)
NPM = system_proxy.NPM
NPMMIRROR = 'https://registry.npmmirror.com/'
# uv downloads managed Pythons from here; UV_PYTHON_INSTALL_MIRROR
# replaces this prefix.
PYTHON_BUILDS = (
    'https://github.com/astral-sh/python-build-standalone/releases/download'
)
PYTHON_BUILDS_MIRROR = (
    'https://registry.npmmirror.com/-/binary/python-build-standalone'
)
# Any published release: the probe reads its checksum list (~100 KB+).
_PYTHON_PROBE_TAG = '20251014'

PROBE_BYTES = 256 * 1024
PROBE_TIMEOUT_S = 10.0
#: How long a ranking is used before it is refreshed in the background.
FRESH_S = 30 * 60.0
_UA = 'vibe-seller'

# The env vars a user sets to choose a source themselves.
PYPI_VARS = ('UV_DEFAULT_INDEX', 'UV_INDEX_URL', 'PIP_INDEX_URL')
NPM_VARS = ('npm_config_registry', 'NPM_CONFIG_REGISTRY')
PYTHON_VARS = ('UV_PYTHON_INSTALL_MIRROR',)


# ── probes ─────────────────────────────────────────────


def _read(url: str, *, limit: int, ranged: bool = False) -> bytes:
    """Up to *limit* bytes of *url*, over the path ``system_proxy``
    picks for its host — the path the download itself will take."""
    headers = {'User-Agent': _UA}
    if ranged:
        headers['Range'] = f'bytes=0-{limit - 1}'
    req = urllib.request.Request(url, headers=headers)
    buf = bytearray()
    # A source that answers every read but trickles is as slow as a
    # dead one: the whole probe is bounded, not only each read.
    deadline = time.monotonic() + PROBE_TIMEOUT_S * 3
    with system_proxy.urlopen(req, timeout=PROBE_TIMEOUT_S) as resp:
        # `read1`: what has arrived, so the bound is checked as bytes
        # trickle in — `read(n)` would wait for all n of them first.
        read = getattr(resp, 'read1', resp.read)
        while len(buf) < limit and (chunk := read(64 * 1024)):
            buf += chunk
            if time.monotonic() > deadline:
                raise TimeoutError(f'{url}: too slow ({len(buf)} bytes)')
    return bytes(buf)


class _Links(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        if tag == 'a':
            href = dict(attrs).get('href')
            if href:
                self.hrefs.append(href)


def wheel_link(page: str, base: str) -> str | None:
    """The last ``.whl`` link of a PEP 503 project page (the newest
    release), absolute, without its ``#sha256=`` fragment."""
    parser = _Links()
    parser.feed(page)
    wheels = [h for h in parser.hrefs if h.split('#')[0].endswith('.whl')]
    if not wheels:
        return None
    return urljoin(base, wheels[-1].split('#')[0])


def probe_pypi(index: str) -> None:
    """One install's worth of network, small: the index page of ``pip``
    and the first bytes of its newest wheel from the index's FILE host
    (for pypi.org that is files.pythonhosted.org, the slow one from
    China). Raises when either does not arrive."""
    page_url = f'{index.rstrip("/")}/pip/'
    page = _read(page_url, limit=4 * 1024 * 1024).decode('utf-8', 'replace')
    wheel = wheel_link(page, page_url)
    if wheel is None:
        raise ValueError(f'{page_url}: no wheel listed')
    got = _read(wheel, limit=PROBE_BYTES, ranged=True)
    if len(got) < min(PROBE_BYTES, 64 * 1024):
        raise ValueError(f'{wheel}: only {len(got)} bytes')


def probe_npm(registry: str) -> None:
    """A real packument read of one sizeable package."""
    _read(f'{registry.rstrip("/")}/typescript', limit=PROBE_BYTES)


def probe_python_builds(base: str) -> None:
    """A release checksum list, from GitHub or its mirror."""
    _read(f'{base.rstrip("/")}/{_PYTHON_PROBE_TAG}/SHA256SUMS', limit=64 * 1024)


# ── kinds ──────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class Kind:
    name: str
    official: str
    mirrors: tuple[str, ...]
    user_vars: tuple[str, ...]
    override: Options
    probe: Callable[[str], None]


PYPI_KIND = Kind(
    'pypi', PYPI, PYPI_MIRRORS, PYPI_VARS, Options.PYPI_INDEXES, probe_pypi
)
NPM_KIND = Kind(
    'npm', NPM, (NPMMIRROR,), NPM_VARS, Options.NPM_REGISTRIES, probe_npm
)
PYTHON_KIND = Kind(
    'python',
    PYTHON_BUILDS,
    (PYTHON_BUILDS_MIRROR,),
    PYTHON_VARS,
    Options.PYTHON_BUILD_MIRRORS,
    probe_python_builds,
)


def configured(kind: Kind, env: dict[str, str] | None = None) -> str | None:
    """The source the user chose for *kind* themselves, or None."""
    env = os.environ if env is None else env
    return next((env[v] for v in kind.user_vars if env.get(v)), None)


def candidates(kind: Kind) -> list[str]:
    """Every source of *kind* in fallback order, before timing.

    The user's own choice alone; with extra sources off the official
    one alone; else ``VIBE_*`` override (comma-separated, the first
    being the official one) or the official host then its mirrors.
    """
    mine = configured(kind)
    if mine:
        return [mine]
    if upstream.mirror_base() is None:
        return [kind.official]
    override = [u.strip() for u in kind.override.get().split(',') if u.strip()]
    return list(dict.fromkeys(override or [kind.official, *kind.mirrors]))


def race(urls: list[str], probe: Callable[[str], None]) -> list[str]:
    """*urls* with the first to pass *probe* in front, the rest in
    their given order. Nobody waits for the slow ones. When every
    probe fails the order is unchanged — the installs still try.

    Each probe runs on a DAEMON thread. A pool's worker threads are
    joined at interpreter exit, so a losing probe still trickling a
    slow mirror held a short-lived command (`vibe-seller
    prepare-claude-cli`, `install-browser`) open after its work was
    done — for as long as that mirror took, measured past six minutes
    on a CI runner far from it.
    """
    if len(urls) <= 1:
        return list(urls)
    start = time.monotonic()
    results: queue.Queue[tuple[str, BaseException | None]] = queue.Queue()

    def attempt(url: str) -> None:
        try:
            probe(url)
        except Exception as exc:  # a failed probe is a result too
            results.put((url, exc))
        else:
            results.put((url, None))

    for url in urls:
        threading.Thread(target=attempt, args=(url,), daemon=True).start()
    first = None
    deadline = start + PROBE_TIMEOUT_S * 3
    for _ in urls:
        try:
            url, exc = results.get(
                timeout=max(0.0, deadline - time.monotonic())
            )
        except queue.Empty:
            logger.info('source probes timed out: %s', urls)
            break
        if exc is None:
            first = url
            break
        logger.info('source probe %s failed: %s', url, exc)
    if first is None:
        return list(urls)
    logger.info(
        'source probe: %s first, in %.1fs', first, time.monotonic() - start
    )
    return [first, *(u for u in urls if u != first)]


# ── cached ranking ─────────────────────────────────────

# kind name -> (when ranked, candidates ranked, order)
_ranked: dict[str, tuple[float, tuple[str, ...], list[str]]] = {}
_locks: dict[str, threading.Lock] = {}
_refreshing: set[str] = set()
_guard = threading.Lock()


def reset_for_tests() -> None:
    _ranked.clear()
    _refreshing.clear()


def _lock(kind: Kind) -> threading.Lock:
    with _guard:
        return _locks.setdefault(kind.name, threading.Lock())


def _rank_now(kind: Kind, cands: list[str]) -> list[str]:
    order = race(cands, kind.probe)
    _ranked[kind.name] = (
        time.monotonic(),
        tuple(cands),
        system_proxy.network_fingerprint(),
        order,
    )
    return order


def _refresh(kind: Kind, cands: list[str]) -> None:
    try:
        with _lock(kind):
            _rank_now(kind, cands)
    except Exception:  # noqa: BLE001 — a refresh never breaks an install
        logger.warning('source refresh for %s failed', kind.name, exc_info=True)
    finally:
        _refreshing.discard(kind.name)


def order(kind: Kind) -> list[str]:
    """The sources of *kind*, quickest first. Blocking (it may probe):
    call it from a thread, or use :func:`order_async`.

    A ranking is reused while fresh; once stale it is still returned,
    and a background thread ranks again for the next caller — so a
    network that changes (a proxy switched off) is noticed without
    making an install wait on probes. A changed NETWORK FINGERPRINT
    (``system_proxy``: the effective proxy setting and whether it
    answers) is stronger than staleness: the very next call re-ranks,
    never serving a decision made on a network that no longer exists.
    """
    cands = candidates(kind)
    if len(cands) == 1:
        return cands
    fingerprint = system_proxy.network_fingerprint()
    hit = _ranked.get(kind.name)
    if hit is not None and hit[1] == tuple(cands) and hit[2] == fingerprint:
        when = hit[0]
        if time.monotonic() - when > FRESH_S and kind.name not in _refreshing:
            _refreshing.add(kind.name)
            threading.Thread(
                target=_refresh, args=(kind, cands), daemon=True
            ).start()
        return list(hit[3])
    with _lock(kind):
        hit = _ranked.get(kind.name)
        if hit is not None and hit[1] == tuple(cands) and hit[2] == fingerprint:
            return list(hit[3])
        return _rank_now(kind, cands)


async def order_async(kind: Kind) -> list[str]:
    return await asyncio.to_thread(order, kind)


def forget(kind: Kind) -> None:
    """Drop the ranking of *kind*: its winner just failed an install."""
    _ranked.pop(kind.name, None)


def pypi_indexes() -> list[str]:
    return order(PYPI_KIND)


def npm_registries() -> list[str]:
    return order(NPM_KIND)


def python_builds() -> list[str]:
    return order(PYTHON_KIND)


# ── env for children ───────────────────────────────────


def source_env(index: str | None = None) -> dict[str, str]:
    """The source vars for a ``uv``/``pip`` child — nothing the user
    set is touched, and nothing is added for an official source (the
    tools' own default)."""
    out: dict[str, str] = {}
    if index is not None and not configured(PYPI_KIND):
        if index.rstrip('/') != PYPI.rstrip('/'):
            out['UV_DEFAULT_INDEX'] = index
            out['PIP_INDEX_URL'] = index
    if not configured(PYTHON_KIND):
        best = python_builds()[0]
        if best.rstrip('/') != PYTHON_BUILDS.rstrip('/'):
            out['UV_PYTHON_INSTALL_MIRROR'] = best
    return out


def pypi_install_env(index: str) -> dict[str, str]:
    """``env=`` for a uv/pip install from *index*: the whole process
    env, the proxy decided for its index AND file hosts, and sources."""
    env = system_proxy.checked_download_env(_pypi_download_targets(index))
    env.update(source_env(index))
    return env


def python_download_env() -> dict[str, str]:
    """``env=`` for a ``uv venv`` / ``uv python install`` that may
    download an interpreter: the proxy decided for the build host
    actually used, and the mirror when that is the quicker one."""
    best = python_builds()[0] if not configured(PYTHON_KIND) else None
    target = best or os.environ.get('UV_PYTHON_INSTALL_MIRROR') or PYTHON_BUILDS
    env = system_proxy.checked_download_env((target,))
    env.update(source_env())
    return env


def apply_agent_sources(env: dict[str, str]) -> None:
    """Give a task agent's own installs the quickest sources.

    An agent that runs ``uv pip install X`` (or ``pip``/``npm``) mid-task
    starts a child of its own, outside every install path above; it
    reads its sources from the env it inherits. No proxy is added — a
    proxy in the agent env would also carry its model calls — and a
    mainland mirror needs none. But a DIRECT download decision must
    also reach the agent's installers: ``uv`` and ``pip`` read the OS
    proxy themselves, so when the decision for the chosen sources is
    direct while the OS has a proxy (or the proxy is switched off),
    those sources' HOSTS are named in ``NO_PROXY`` — scoped to them,
    never ``*``, so the model endpoint keeps whatever path it has.
    Blocking on the first call of a process (the probes); the launch
    already runs in a thread.
    """
    try:
        index = None
        if not configured(PYPI_KIND, env):
            index = pypi_indexes()[0]
            env.update(source_env(index))
        npm = None
        if not configured(NPM_KIND, env):
            best = npm_registries()[0]
            if best.rstrip('/') != NPM.rstrip('/'):
                env['npm_config_registry'] = best
                # npm (node) reads no OS proxy, so only a MIRROR we
                # pointed it at is worth naming in NO_PROXY.
                npm = best
        _keep_agent_installs_direct(env, index, npm)
    except Exception:  # noqa: BLE001 — sources are an optimisation
        logger.warning('could not pick package sources', exc_info=True)


def _file_host_of(index: str) -> str | None:
    """The host an index serves files from when it is not its own —
    pypi.org's wheels live on files.pythonhosted.org (the slow host
    from China); every mirror serves files itself."""
    if index.rstrip('/') == PYPI.rstrip('/'):
        return 'files.pythonhosted.org'
    return None


def _pypi_download_targets(index: str) -> tuple[str, ...]:
    """Both hosts an install must reach: its index and its files."""
    file_host = _file_host_of(index)
    if file_host:
        return (index, f'https://{file_host}/')
    return (index,)


def _keep_agent_installs_direct(
    env: dict[str, str], index: str | None, npm: str | None
) -> None:
    """Name the chosen sources' hosts in ``NO_PROXY`` when the proxy
    decision for them is direct while the OS has a proxy (uv and pip
    read the OS proxy themselves and would otherwise take it)."""
    # The OS settings ALONE: getproxies() reads the env first, and our
    # own VIBE_SELLER_PROXY switch ends in `_proxy`, so with it
    # exported getproxies() hides the OS settings behind a bogus
    # {'vibe_seller': 'off'} entry.
    if not system_proxy._platform_proxies():  # noqa: SLF001 — same pkg
        return  # nothing for an installer to pick up on its own
    off = os.environ.get('VIBE_SELLER_PROXY', '').lower() == 'off'
    targets = list(_pypi_download_targets(index)) if index else []
    if npm:
        targets.append(npm)
    py_mirror = env.get('UV_PYTHON_INSTALL_MIRROR')
    if py_mirror:
        targets.append(f'{py_mirror.rstrip("/")}/{_PYTHON_PROBE_TAG}/')
    if not targets:
        return
    if not off:
        decision = system_proxy.decide_download_env(tuple(targets))
        if decision.proxy is not None:
            return  # the sources go through the proxy — nothing to bypass
    hosts = {urlsplit(u).hostname for u in targets if urlsplit(u).hostname}
    for key in ('NO_PROXY', 'no_proxy'):
        current = [p for p in env.get(key, '').split(',') if p]
        env[key] = ','.join([*current, *(h for h in hosts if h not in current)])


# ── install with fallback ──────────────────────────────


def _tries() -> list[str]:
    """The indexes an install tries: the quickest, then one more."""
    return pypi_indexes()[:2]


def run_pypi_install(
    run: Callable[[dict[str, str]], subprocess.CompletedProcess | int],
) -> subprocess.CompletedProcess | int:
    """Run an install (``run(env)``) against the quickest index, and once
    more against the next when it fails. Returns the last result."""
    result = None
    tries = _tries()
    for i, index in enumerate(tries):
        result = run(pypi_install_env(index))
        rc = result if isinstance(result, int) else result.returncode
        if rc == 0:
            return result
        if i < len(tries) - 1:
            forget(PYPI_KIND)
            logger.warning(
                'install from %s failed; trying %s', index, tries[i + 1]
            )
    return result


async def run_pypi_install_async(
    run: Callable[[dict[str, str]], Awaitable[bool]],
) -> bool:
    """:func:`run_pypi_install` for an async ``run(env) -> ok``."""
    tries = await asyncio.to_thread(_tries)
    for i, index in enumerate(tries):
        env = await asyncio.to_thread(pypi_install_env, index)
        if await run(env):
            return True
        if i < len(tries) - 1:
            forget(PYPI_KIND)
            logger.warning(
                'install from %s failed; trying %s', index, tries[i + 1]
            )
    return False
