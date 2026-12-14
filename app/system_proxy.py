"""The proxy a download should take, decided before the download starts.

A user behind the GFW runs Clash / V2Ray and switches on the OS "system
proxy". Browsers follow that setting; ``git``, ``uv``, ``pip``, ``npm``
and Playwright's downloader do not, they read only the ``*_proxy`` env
vars. Spawned bare, such a command goes out over the direct network and
sits on its first connection with no output. The opposite failure is
as common: a ``HTTPS_PROXY`` left in the env by an old install guide
long after the proxy stopped, so every download dies on it.

``install.sh`` settles this once for the installer (``setup_proxy``);
this is the Python side, for the downloads the server and the CLI start
themselves:

- ``download_env()`` translates the proxy (exported vars win, else the
  OS setting) into env vars. No check.
- ``checked_download_env(targets)`` first asks whether that proxy is
  alive and reaches every target (GitHub, PyPI, ...). It does: the env
  carries the proxy. It does not: the env carries NO proxy var at all
  and the download goes direct — a proxy that cannot serve the download
  is never forced on it. Direct also sets ``NO_PROXY='*'`` when the OS
  has a proxy: children like ``uv`` and ``pip`` read the OS proxy
  themselves and would otherwise quietly take the proxy the decision
  just rejected.

Use the checked one for a download whose targets you know; a yes is
cached for a minute (a no for seconds), so the next download in a
burst does not pay for the probes again. ``decide_download_env`` also
says what was decided, for an error message that tells the truth. A
proxy that is not http(s) (``socks5://``) cannot be probed with urllib
and is trusted as set.

A download made in-process (urllib, httpx) has the same two failures
the other way round: it does follow the OS proxy, but never asks whether
it, or an exported one, works. ``Decision.client_proxies`` is the same
answer for such a client, and ``urlopen`` applies it.
"""

import asyncio
import dataclasses
import http.client
import logging
import os
import socket
import ssl
import sys
import time
import urllib.error
from urllib.parse import urlsplit
import urllib.request

logger = logging.getLogger(__name__)

PROXY_VARS = (
    'https_proxy',
    'HTTPS_PROXY',
    'http_proxy',
    'HTTP_PROXY',
    'all_proxy',
    'ALL_PROXY',
)

GITHUB = 'https://github.com'
PYPI = 'https://pypi.org/simple/'
NPM = 'https://registry.npmjs.org/'

PROBE_TIMEOUT_S = 6.0
_PROBE_CHUNK = 64 * 1024
_PROBE_SMALL = 64 * 1024
_PROBE_BLOCK = 256 * 1024
_PROBE_MIN_BPS = 16 * 1024
_CACHE_TTL_S = 60.0
_NEGATIVE_TTL_S = 10.0

# (proxy or None, url) -> (when, reached). Process-wide, small.
_reach_cache: dict[tuple[str | None, str], tuple[float, bool]] = {}

# A proxy host:port -> (when, answers TCP). For the network
# fingerprint below; process-wide, small.
_alive_cache: dict[str, tuple[float, bool]] = {}
_ALIVE_TTL_S = 10.0
_ALIVE_TIMEOUT_S = 2.0


def _answers_tcp(url: str) -> bool:
    """Whether the proxy's port accepts a TCP connection — a fast
    liveness check, not a reachability probe (see :func:`reaches` for
    that). Never raises: an unparseable or unconnectable proxy is
    simply not answering."""
    parts = urlsplit(url if '://' in url else f'http://{url}')
    host = parts.hostname
    if not host:
        return False
    try:
        port = parts.port or {'http': 80, 'https': 443}.get(parts.scheme, 80)
    except ValueError:
        return False
    try:
        with socket.create_connection((host, port), timeout=_ALIVE_TIMEOUT_S):
            return True
    except OSError:
        return False


def network_fingerprint() -> str:
    """The effective proxy setting AND whether it is alive, as one key
    piece — no credentials.

    Both the package-source ranking (``app/download_sources.py``) and
    the model-path decision (``app/ai/model_path.py``) cache on this:
    a proxy switched off (or on) while the server runs changes the
    fingerprint, and the very next use re-decides instead of serving
    the cached answer until its window expires. The liveness answer is
    remembered for ~10 s, so keying on it stays cheap. Blocking (one
    TCP connect at most per 10 s): both callers already run in a
    thread."""
    proxy = _env_proxy() or _system_proxy()
    if not proxy:
        return 'direct'
    key = redact_proxy_url(proxy)
    now = time.monotonic()
    hit = _alive_cache.get(key)
    if hit is None or now - hit[0] > _ALIVE_TTL_S:
        hit = (now, _answers_tcp(proxy))
        _alive_cache[key] = hit
    return f'{key}:{"up" if hit[1] else "down"}'


def redact_proxy_url(url: str) -> str:
    """Scheme, host and port only: a proxy URL can carry a
    ``user:password@``, and this is logged and shown to users."""
    parts = urlsplit(url if '://' in url else f'http://{url}')
    host = parts.hostname or '?'
    if ':' in host:
        host = f'[{host}]'
    try:
        port = parts.port
    except ValueError:
        port = None
    return f'{parts.scheme}://{host}' + (f':{port}' if port else '')


def proxy_env() -> dict[str, str]:
    """Proxy vars to add on top of ``os.environ``, or ``{}``.

    Empty when the user already exported one (theirs wins) or the OS
    has no proxy. ``urllib.request.getproxies`` reads the env first and
    falls back to the OS settings (Windows Internet Settings, macOS
    network preferences), so with the env empty it is the OS proxy.
    """
    if any(os.environ.get(v) for v in PROXY_VARS):
        return {}
    proxy = _system_proxy()
    if not proxy:
        return {}
    return {'HTTPS_PROXY': proxy, 'HTTP_PROXY': proxy}


def _platform_proxies() -> dict[str, str]:
    """The OS proxy settings alone, whatever the env says."""
    if sys.platform == 'darwin':
        return urllib.request.getproxies_macosx_sysconf()
    if os.name == 'nt':
        return urllib.request.getproxies_registry()  # type: ignore[attr-defined]
    return {}


def _system_proxy() -> str | None:
    """The OS's proxy as a URL, or None. With no proxy var exported,
    ``getproxies`` IS the OS setting; with one exported it would echo
    the env back, so the OS is asked directly."""
    if any(os.environ.get(v) for v in PROXY_VARS):
        system = _platform_proxies()
    else:
        system = urllib.request.getproxies()
    proxy = system.get('https') or system.get('http')
    if not proxy:
        return None
    return proxy if '://' in proxy else 'http://' + proxy


def os_proxy() -> str | None:
    """``_system_proxy`` for the model-path decision
    (``app/ai/model_path.py``): the OS proxy is a candidate path for a
    model endpoint even when the CLI itself would never read it."""
    return _system_proxy()


def download_env() -> dict[str, str]:
    """``os.environ`` plus the system proxy, unchecked."""
    return {**os.environ, **proxy_env()}


# The vars an https download reads, in curl's order. ``http_proxy`` is
# not one: curl, git, uv and pip use it for plain-http URLs only.
_HTTPS_PROXY_VARS = ('https_proxy', 'HTTPS_PROXY', 'all_proxy', 'ALL_PROXY')


def _env_proxy() -> str | None:
    for var in _HTTPS_PROXY_VARS:
        if os.environ.get(var):
            return os.environ[var]
    return None


def _origin(url: str) -> str:
    """``scheme://host[:port]/`` of *url*: no credentials, no path.

    A mirror URL can carry ``user:token@`` (which urllib rejects as a
    bad port) and a path that needs auth; reaching the host is the
    question.
    """
    parts = urlsplit(url)
    host = parts.hostname or ''
    if ':' in host:
        host = f'[{host}]'
    try:
        port = parts.port
    except ValueError:
        port = None
    return f'{parts.scheme}://{host}' + (f':{port}' if port else '') + '/'


# What a proxy answers when IT could not reach the target, for a
# plain-http URL (an https URL gets these as a failed CONNECT instead).
_PROXY_GATEWAY_ERRORS = (502, 503, 504)


def _probe(url: str, proxy: str | None) -> bool:
    """Whether *url* answers through *proxy* (None = direct).

    A small complete answer from the server counts, a 403 or 404
    included: its speed measures round-trip, not throughput. A larger
    read must move at least 16 KB/s; a route that answers but crawls is
    not a path for an MB-scale download. The read itself is bounded and
    must finish inside PROBE_TIMEOUT_S. Not reached: a connection that
    fails or stalls, or a proxy saying it could not get there. Reached
    although urllib fails: a proxy asking for auth (407; the download's
    own client may do NTLM/Kerberos) and a certificate this Python does
    not trust (a TLS-inspecting corporate proxy — the download has its
    own CA store). A handshake that is cut off is NOT a certificate
    problem; that is what a blocked connection looks like.
    """
    handlers = {'http': proxy, 'https': proxy} if proxy else {}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(handlers))
    headers = {'Range': f'bytes=0-{_PROBE_BLOCK - 1}'}
    request = urllib.request.Request(url, headers=headers)
    started = time.monotonic()
    try:
        response = opener.open(request, timeout=PROBE_TIMEOUT_S)
    except urllib.error.HTTPError as e:
        if proxy and e.code in _PROXY_GATEWAY_ERRORS:
            return False
        response = e
    except urllib.error.URLError as e:
        return isinstance(e.reason, ssl.SSLCertVerificationError) or (
            bool(proxy) and ' 407' in str(e.reason)
        )
    except ssl.SSLCertVerificationError:
        return True
    except OSError as e:
        # A refused CONNECT: "Tunnel connection failed: 407 ...".
        return bool(proxy) and ' 407' in str(e)
    except (http.client.HTTPException, ValueError):
        return False
    try:
        with response:
            size = 0
            while size < _PROBE_BLOCK:
                chunk = response.read(min(_PROBE_CHUNK, _PROBE_BLOCK - size))
                if not chunk:
                    break
                size += len(chunk)
    except (OSError, http.client.HTTPException, ValueError):
        return False
    elapsed = time.monotonic() - started
    if elapsed > PROBE_TIMEOUT_S:
        return False
    return size < _PROBE_SMALL or size / max(elapsed, 0.001) >= _PROBE_MIN_BPS


def reaches(url: str, proxy: str | None) -> bool:
    """``_probe`` of *url*'s host, remembered.

    A yes for a minute; a no only briefly, so a retry after the proxy
    came up (or a one-off stall) asks again. Keyed on the network
    fingerprint too: a proxy that DIED (or came back) changes it, and
    a yes the dead proxy earned is not served past that moment.
    """
    key = (proxy, _origin(url), network_fingerprint())
    hit = _reach_cache.get(key)
    now = time.monotonic()
    if hit is not None and now - hit[0] < (
        _CACHE_TTL_S if hit[1] else _NEGATIVE_TTL_S
    ):
        return hit[1]
    ok = _probe(_origin(url), proxy)
    _reach_cache[key] = (now, ok)
    return ok


def _direct_env(force: bool = False) -> dict[str, str]:
    """The env with every proxy var removed. *force* also sets
    ``NO_PROXY='*'``: a child that reads the OS proxy itself (uv does,
    pip does) must not quietly take the proxy this decision rejected
    — with only the vars removed it would still go through the OS
    proxy (measured against ClashX: a bare ``uv pip install`` with no
    env proxy appeared in the proxy's live connections)."""
    out = {k: v for k, v in os.environ.items() if k not in PROXY_VARS}
    if force:
        out['NO_PROXY'] = '*'
        out['no_proxy'] = '*'
    return out


def _probeable(proxy: str) -> bool:
    return urlsplit(proxy if '://' in proxy else f'http://{proxy}').scheme in (
        'http',
        'https',
    )


@dataclasses.dataclass(frozen=True)
class Decision:
    """The ``env=`` for a download, and how it was arrived at."""

    env: dict[str, str]
    proxy: str | None = None  # the proxy the download takes, if any
    # Proxies tried and passed over, each with the hosts it missed.
    failed: tuple[tuple[str, tuple[str, ...]], ...] = ()
    # The same decision for an in-process client (urllib, httpx), as a
    # ``{'http': ..., 'https': ...}`` map; ``{}`` is direct. None when
    # the client's own reading of the env already lands on it (the
    # exported proxy won, or there was nothing to decide) — so a run
    # with no proxy anywhere is exactly what it was before.
    client_proxies: dict[str, str] | None = None

    @property
    def dropped(self) -> bool:
        """A proxy was found and none was used: the download goes direct."""
        return self.proxy is None and bool(self.failed)

    def describe(self) -> str:
        """For an error message: which path the download took."""
        misses = '; '.join(
            f'proxy {redact_proxy_url(p)} could not reach {", ".join(h)}'
            for p, h in self.failed
        )
        if self.dropped:
            return f'{misses}, so the direct network was used'
        if self.proxy:
            via = f'through proxy {redact_proxy_url(self.proxy)}'
            return f'{via} ({misses})' if misses else via
        return 'no proxy configured'


def decide_download_env(
    targets: tuple[str, ...] = (GITHUB, PYPI),
) -> Decision:
    """``env=`` for a download from *targets*, proxy decided by probing.

    Candidates in order: the exported proxy, then the OS's. The first
    one that is alive and reaches every target is used; the exported
    one as set, the OS one as ``HTTPS_PROXY``/``HTTP_PROXY`` (with any
    other proxy var removed). A stale export therefore no longer hides
    a working system proxy. None works: the env with every proxy var
    removed, so the download goes direct — plus ``NO_PROXY='*'`` when
    an OS proxy exists, so a child that reads the OS proxy itself (uv,
    pip) really goes direct instead of through the rejected proxy. No
    proxy anywhere, or no http(s) target (a ``file://`` source in a
    test): the env as is. ``VIBE_SELLER_PROXY=off`` skips the probing
    and forces that direct env outright.
    """
    if os.environ.get('VIBE_SELLER_PROXY', '').lower() == 'off':
        return Decision(_direct_env(force=True), None, (), {})
    targets = tuple(
        t for t in targets if urlsplit(t).scheme in ('http', 'https')
    )
    if not targets:
        return Decision(dict(os.environ))
    exported = _env_proxy()
    candidates = [p for p in (exported, _system_proxy()) if p]
    failed: list[tuple[str, tuple[str, ...]]] = []
    for proxy in dict.fromkeys(candidates):
        if _probeable(proxy):
            blocked = tuple(
                urlsplit(t).hostname or t
                for t in targets
                if not reaches(t, proxy)
            )
            if blocked:
                failed.append((proxy, blocked))
                continue
        client: dict[str, str] | None = None
        if proxy == exported:
            env = download_env()
        else:
            env = {**_direct_env(), 'HTTPS_PROXY': proxy, 'HTTP_PROXY': proxy}
            client = {'http': proxy, 'https': proxy}
        if failed:
            logger.warning(
                'Proxy %s does not reach %s — using %s',
                redact_proxy_url(failed[0][0]),
                ', '.join(failed[0][1]),
                redact_proxy_url(proxy),
            )
        return Decision(env, proxy, tuple(failed), client)
    if not failed:
        return Decision(dict(os.environ))
    logger.warning(
        'No proxy reaches %s (%s) — downloading over the direct network',
        ', '.join(failed[-1][1]),
        ', '.join(redact_proxy_url(p) for p, _ in failed),
    )
    # An OS proxy is there for a child that reads it itself (uv, pip):
    # say "no proxy for anything" so the direct decision is the one
    # the download actually takes.
    return Decision(
        _direct_env(force=bool(_system_proxy())), None, tuple(failed), {}
    )


def urlopen(request: str | urllib.request.Request, timeout: float):
    """``urllib.request.urlopen`` over the network path
    ``decide_download_env`` picks for the request's host.

    The plain ``urlopen`` reads the env first and the OS proxy only when
    the env has none, and never asks whether either works: a stale
    ``HTTPS_PROXY`` sinks the request, and so does a system proxy that
    cannot reach the host. When there is nothing to correct this IS
    the plain ``urlopen`` (same opener, same handlers). When the
    DECIDED proxy is the one the env already names, it is still named
    EXPLICITLY: plain ``urlopen`` would use the process-global opener,
    built once from whatever ``getproxies()`` said at an arbitrary
    earlier moment — an in-process read after that must not silently
    bypass the proxy the decision just made (proven on CI: the global
    opener was cached proxyless under a hermetic test, and the next
    download went direct over a live exported proxy).
    """
    url = request if isinstance(request, str) else request.full_url
    decision = decide_download_env((url,))
    proxies = decision.client_proxies
    if proxies is None:
        if decision.proxy is None:
            return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310
        proxies = {'http': decision.proxy, 'https': decision.proxy}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
    return opener.open(request, timeout=timeout)


def checked_download_env(
    targets: tuple[str, ...] = (GITHUB, PYPI),
) -> dict[str, str]:
    """``decide_download_env(targets).env``."""
    return decide_download_env(targets).env


async def decide_download_env_async(
    targets: tuple[str, ...] = (GITHUB, PYPI),
) -> Decision:
    """``decide_download_env`` off the event loop (it makes requests)."""
    return await asyncio.to_thread(decide_download_env, targets)


async def checked_download_env_async(
    targets: tuple[str, ...] = (GITHUB, PYPI),
) -> dict[str, str]:
    """``checked_download_env`` off the event loop (it makes requests)."""
    return (await decide_download_env_async(targets)).env


def pypi_target(env: dict[str, str] | None = None) -> str:
    """The Python package index a ``pip``/``uv`` install will ask.

    The index the user configured (a mirror), else PyPI: probing
    pypi.org for someone who installs from a mirror would blame the
    proxy for a site the install never visits.
    """
    env = os.environ if env is None else env
    for var in ('UV_DEFAULT_INDEX', 'UV_INDEX_URL', 'PIP_INDEX_URL'):
        if env.get(var):
            return env[var]
    return PYPI


def npm_target(env: dict[str, str] | None = None) -> str:
    """The registry ``npm install`` will ask: configured, else npmjs."""
    env = os.environ if env is None else env
    return (
        env.get('npm_config_registry') or env.get('NPM_CONFIG_REGISTRY') or NPM
    )
