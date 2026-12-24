"""The network path a MODEL connection takes, decided before the launch.

``app/system_proxy.py`` decides the path for downloads; this is the same
decision for the model endpoint a task agent, the workspace assistant,
the new-user guide (``ai_readiness``) and the profile check
(``profile_validation``) talk to. Downloads and model calls differ in
one decisive way: a model endpoint can answer DIFFERENTLY per path —
native Claude from mainland China answers 403 direct but 401 through a
proxy (both measured on this Mac), and a leftover dead proxy from an
old setup guide kills every model call (#168, and ``ALL_PROXY``/
``all_proxy`` survive the older four-key strip — the S3 follow-up).

ONE decision, used everywhere:

- :func:`decide_model_path` probes every candidate path — the proxy
  Claude Code would use (exported vars, else the user settings file's
  ``env``), the OS proxy, direct — with the SAME request the key check
  makes (a model-free ``GET <base>/v1/models`` bearing the profile's
  own auth headers; the key is never logged). Each answer is ranked by
  CLASS only: 2xx > any other HTTP answer except 403 (401/404/405 —
  reached and serving) > 403 > 5xx > no answer. The best class wins; a
  path that did not answer is never the chosen path, and when NOTHING
  answered there is no chosen path (``usable`` False, the landing keeps
  today's strip rule). No provider-, status-body- or message-specific
  branch anywhere.
- Within the best class, ``direct_first`` decides. Model connections
  pass it: DIRECT wins, and a proxy is a failover for when direct does
  worse (region block 403, 5xx, no answer) — never for being a few
  milliseconds quicker. Without it, the fastest path wins.
- The answer of the CHOSEN path ships with the decision, so the key
  checks take their verdict from it without a second request.

``VIBE_SELLER_PROXY=off`` (the download switch) forces direct without
probing. A socks proxy cannot be probed with urllib and is trusted as
set, like ``system_proxy`` trusts one. The decision is cached briefly
per (endpoint, credential) — probes run in the caller's thread, never
on the event loop (:func:`decide_model_path_async`).
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Mapping
import concurrent.futures
import dataclasses
import hashlib
import json
import logging
import os
import time
import urllib.error
from urllib.parse import urlsplit
import urllib.request

from app import system_proxy
from app.ai.claude_isolation import claude_settings_path

logger = logging.getLogger(__name__)

# Claude Code's own lookup order (``getProxyUrl``): first non-empty
# wins — and ``ALL_PROXY``/``all_proxy`` too (proven live: a dead
# ALL_PROXY with the four keys stripped still killed every model call).
PROXY_KEYS = (
    'https_proxy',
    'HTTPS_PROXY',
    'http_proxy',
    'HTTP_PROXY',
    'all_proxy',
    'ALL_PROXY',
)

# The request every probe makes — the same one the key check makes.
_ANTHROPIC_VERSION = '2023-06-01'
PROBE_TIMEOUT_S = 10.0
_CACHE_TTL_S = 180.0


@dataclasses.dataclass(frozen=True)
class AgentProxy:
    url: str
    key: str
    # 'environment', or the settings.json path that set it.
    source: str

    def display(self) -> str:
        """Scheme, host and port only: a proxy URL can carry a
        ``user:password@`` and query tokens, and this is logged and
        shown to users."""
        return system_proxy.redact_proxy_url(self.url)


def _settings_env(env: dict[str, str]) -> dict[str, str]:
    path = claude_settings_path(env)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    env = data.get('env') if isinstance(data, dict) else None
    if not isinstance(env, dict):
        return {}
    return {k: v for k, v in env.items() if isinstance(v, str)}


def user_settings_env(
    env: dict[str, str], user_settings: bool = True
) -> dict[str, str]:
    """The user settings file's ``env`` block for a launch with *env*
    (empty when the launch runs with the user setting source off) —
    the block Claude Code applies ON TOP of the spawn env."""
    return _settings_env(env) if user_settings else {}


def proxy_off(env: Mapping[str, str]) -> bool:
    """``VIBE_SELLER_PROXY=off`` — the download switch — forces the
    model path direct too, without probing."""
    return _proxy_off(env)


def _bypasses_all(no_proxy: str) -> bool:
    return any(p.strip() == '*' for p in no_proxy.split(','))


def resolve_agent_proxy(
    env: dict[str, str], user_settings: bool = True
) -> AgentProxy | None:
    """The proxy Claude Code will use when spawned with *env*, or None.

    *user_settings* False: the launch runs with the user setting
    source off (``app.ai.claude_isolation``), so the user settings
    file's ``env`` never reaches the CLI and only *env* counts.
    """
    settings_env = _settings_env(env) if user_settings else {}
    merged = {**env, **settings_env}
    no_proxy = merged.get('no_proxy') or merged.get('NO_PROXY') or ''
    if _bypasses_all(no_proxy):
        return None
    for key in PROXY_KEYS:
        url = merged.get(key)
        if url:
            source = (
                str(claude_settings_path(env))
                if settings_env.get(key)
                else 'environment'
            )
            return AgentProxy(url=url, key=key, source=source)
    return None


def auth_headers(env: Mapping[str, str]) -> dict[str, str]:
    """Claude Code's env → header mapping for the model endpoint.

    ``ANTHROPIC_AUTH_TOKEN`` becomes ``Authorization: Bearer`` and
    ``ANTHROPIC_API_KEY`` becomes ``x-api-key`` (both if both are set).
    """
    headers: dict[str, str] = {}
    token = (env.get('ANTHROPIC_AUTH_TOKEN') or '').strip()
    api_key = (env.get('ANTHROPIC_API_KEY') or '').strip()
    if token:
        headers['Authorization'] = f'Bearer {token}'
    if api_key:
        headers['x-api-key'] = api_key
    return headers


def _credential_fingerprint(headers: dict[str, str]) -> str:
    """A stable hash of the credential — the cache key's secret half.

    The values themselves (the key!) never leave this function.
    """
    blob = json.dumps(headers, sort_keys=True)
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()


@dataclasses.dataclass(frozen=True)
class PathAnswer:
    """One candidate path's answer to the key-check request."""

    label: str  # 'environment', a settings path, 'system' or 'direct'
    proxy: str | None  # None = direct
    status: int | None  # None = no answer
    elapsed: float


@dataclasses.dataclass(frozen=True)
class ModelPathDecision:
    """The chosen path, and how it was arrived at.

    ``status``/``body`` are the CHOSEN path's answer to the key-check
    request (``GET <base>/v1/models``) — what the key checks take
    their verdict from, with no second request.
    """

    proxy: str | None  # the proxy the model connection takes; None = direct
    answers: tuple[PathAnswer, ...] = ()
    status: int | None = None
    body: str = ''
    # No probe was made: VIBE_SELLER_PROXY=off, or a socks proxy
    # trusted as set (never probed, like system_proxy trusts one).
    forced: bool = False

    @property
    def usable(self) -> bool:
        """Some path answered — the endpoint is reachable somewhere."""
        return any(a.status is not None for a in self.answers) or self.forced

    def describe(self) -> str:
        """For logs and notices: which path, and why."""
        if self.forced and self.proxy is None:
            return 'direct (proxy decision switched off)'
        if self.proxy is None:
            if self.answers and not self.usable:
                return 'no path answered'
            return 'direct'
        via = f'proxy {system_proxy.redact_proxy_url(self.proxy)}'
        if self.forced:
            return f'{via} (trusted, not probed)'
        return via


# The worst class that still means the endpoint was reached and serving.
REACHED_RANK = 1


def class_rank(status: int | None) -> int:
    """Rank an answer's CLASS: lower is better.

    2xx — the endpoint is serving and the key was accepted. Any other
    HTTP answer except 403 (401/404/405 …) — reached, and serving. 403
    — the endpoint refused THIS PATH's request (a region block is a
    network verdict, not a key verdict). 5xx — the endpoint errored.
    No answer — connection refused, timeout, TLS failure.
    """
    if status is None:
        return 4
    if 200 <= status < 300:
        return 0
    if status == 403:
        return 2
    if 500 <= status < 600:
        return 3
    return 1


class _ForcedProxyHandler(urllib.request.ProxyHandler):
    """A ProxyHandler that never bypasses the proxy it was given.

    urllib consults ``proxy_bypass`` even for an explicit handler — on
    macOS with no ``no_proxy`` env var that is the SYSTEM bypass list
    (ClashX lists localhost), so probing a localhost endpoint "through
    the proxy" would silently go direct. The probe must test the path
    AS GIVEN. (The stdlib body, minus the bypass check.)"""

    def proxy_open(self, req, proxy, type):  # noqa: A003 — stdlib shape
        orig_type = req.type
        proxy_type, user, password, hostport = urllib.request._parse_proxy(
            proxy
        )
        if proxy_type is None:
            proxy_type = orig_type
        if user and password:
            creds = base64.b64encode(f'{user}:{password}'.encode()).decode(
                'ascii'
            )
            req.add_header('Proxy-authorization', f'Basic {creds}')
        req.set_proxy(urllib.request.unquote(hostport), proxy_type)
        if orig_type == proxy_type or orig_type == 'https':
            return None
        return self.parent.open(req, timeout=req.timeout)


def _probe_one(
    base_url: str, headers: dict[str, str], proxy: str | None
) -> tuple[int | None, str]:
    """``GET <base>/v1/models`` over *proxy* (None = direct).

    Direct is truly direct: an empty ProxyHandler disables both the
    env and the OS proxies. Returns the HTTP status (None when the
    path did not answer) and the (truncated) body for error messages.
    """
    url = base_url.rstrip('/') + '/v1/models'
    if proxy:
        handler: urllib.request.ProxyHandler = _ForcedProxyHandler({
            'http': proxy,
            'https': proxy,
        })
    else:
        handler = urllib.request.ProxyHandler({})
    opener = urllib.request.build_opener(handler)
    request = urllib.request.Request(
        url, headers={**headers, 'anthropic-version': _ANTHROPIC_VERSION}
    )
    try:
        with opener.open(request, timeout=PROBE_TIMEOUT_S) as resp:
            return resp.status, resp.read(4096).decode(
                'utf-8', errors='replace'
            )
    except urllib.error.HTTPError as e:
        try:
            body = e.read(4096).decode('utf-8', errors='replace')
        except OSError:
            body = ''
        return e.code, body
    except (OSError, ValueError):
        return None, ''


def _proxy_off(env: Mapping[str, str]) -> bool:
    for source in (env, os.environ):
        value = source.get('VIBE_SELLER_PROXY', '')
        if value and value.lower() == 'off':
            return True
    return False


def model_path_candidates(
    env: dict[str, str], user_settings: bool = True
) -> list[AgentProxy]:
    """The proxy paths that exist for a launch with *env*.

    The proxy Claude Code would use (exported vars, else the user
    settings file's ``env``), then the OS proxy if it differs. Empty
    when neither exists — the CLI is already going direct, and there
    is no decision to make.
    """
    candidates: list[AgentProxy] = []
    cli = resolve_agent_proxy(env, user_settings)
    if cli is not None:
        candidates.append(cli)
    system = system_proxy.os_proxy()
    if system and system != (cli.url if cli else None):
        candidates.append(AgentProxy(system, 'system', 'system'))
    return candidates


# (endpoint, credential fingerprint) -> (monotonic time, decision).
_decision_cache: dict[tuple, tuple[float, ModelPathDecision]] = {}


def decide_model_path(
    base_url: str,
    env: dict[str, str],
    *,
    user_settings: bool = True,
    direct_first: bool = False,
) -> ModelPathDecision:
    """The network path the model endpoint at *base_url* is reached on.

    Every existing proxy path plus direct is probed in parallel with
    the key-check request (the profile's own credential, never logged);
    answers are ranked by class. Within the best class *direct_first*
    takes direct (a proxy only as failover); otherwise the fastest
    wins. Cached briefly per (endpoint, credential). Blocking — it
    makes real requests; run it in a thread
    (:func:`decide_model_path_async`).
    """
    if _proxy_off(env):
        return ModelPathDecision(None, forced=True)
    headers = auth_headers(env)
    candidates = model_path_candidates(env, user_settings)
    # Keyed on the network fingerprint (``system_proxy``): a proxy
    # switched off or on while the server runs re-decides on the next
    # use. And on the candidate paths: a key check run on a form env
    # with no exported proxy must not answer for a launch that has one.
    key = (
        base_url,
        _credential_fingerprint(headers),
        system_proxy.network_fingerprint(),
        tuple(c.url for c in candidates),
        direct_first,
    )
    now = time.monotonic()
    hit = _decision_cache.get(key)
    if hit is not None and now - hit[0] < _CACHE_TTL_S:
        return hit[1]

    socks = next(
        (
            c
            for c in candidates
            if urlsplit(c.url if '://' in c.url else f'http://{c.url}').scheme
            not in ('http', 'https')
        ),
        None,
    )
    if socks is not None:
        # urllib cannot probe a socks proxy; it is trusted as set, like
        # system_proxy trusts one for a download. Direct CAN be probed,
        # so with *direct_first* the proxy is taken only if it fails.
        if direct_first:
            t0 = time.monotonic()
            status, body = _probe_one(base_url, headers, None)
            if class_rank(status) <= REACHED_RANK:
                answer = PathAnswer(
                    'direct', None, status, time.monotonic() - t0
                )
                decision = ModelPathDecision(
                    None, (answer,), status=status, body=body
                )
                _decision_cache[key] = (now, decision)
                return decision
        decision = ModelPathDecision(socks.url, forced=True)
        _decision_cache[key] = (now, decision)
        return decision

    paths: list[tuple[str, str | None]] = [
        (c.source, c.url) for c in candidates
    ]
    paths.append(('direct', None))
    # One probe per path, in parallel, each timed and each keeping its
    # own answer body — the decision's status/body is the chosen
    # probe's, with no second request.
    probes: dict[str, tuple[PathAnswer, str]] = {}

    def run_one(label: str, proxy: str | None) -> None:
        t0 = time.monotonic()
        status, body = _probe_one(base_url, headers, proxy)
        probes[label] = (
            PathAnswer(label, proxy, status, time.monotonic() - t0),
            body,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(paths)) as pool:
        for future in [
            pool.submit(run_one, label, proxy) for label, proxy in paths
        ]:
            future.result()
    answers = [probes[label][0] for label, _ in paths]
    # Only a path that ANSWERED can be the chosen path: when nothing
    # answered there is no chosen path (``usable`` False, the landing
    # keeps today's strip rule) — a no-answer proxy measured a hair
    # faster than no-answer direct must never land as the decision's
    # proxy.
    answered = [a for a in answers if a.status is not None]
    if answered:
        best = min(
            answered,
            key=lambda a: (
                class_rank(a.status),
                direct_first and a.proxy is not None,
                a.elapsed,
            ),
        )
        decision = ModelPathDecision(
            proxy=best.proxy,
            answers=tuple(answers),
            status=best.status,
            body=probes[best.label][1],
        )
    else:
        decision = ModelPathDecision(None, answers=tuple(answers))
    _decision_cache[key] = (now, decision)
    logger.info(
        'model path for %s: %s (%s)',
        urlsplit(base_url).hostname or base_url,
        decision.describe(),
        '; '.join(
            f'{a.label}: HTTP {a.status}'
            if a.status is not None
            else f'{a.label}: no answer'
            for a in answers
        ),
    )
    return decision


async def decide_model_path_async(
    base_url: str,
    env: dict[str, str],
    *,
    user_settings: bool = True,
    direct_first: bool = False,
) -> ModelPathDecision:
    """``decide_model_path`` off the event loop (it makes requests)."""
    return await asyncio.to_thread(
        decide_model_path,
        base_url,
        env,
        user_settings=user_settings,
        direct_first=direct_first,
    )
