"""Where an install reads the project's own published content.

Everything this project publishes for a running install lives on
GitHub or PyPI: the skills and knowledge trees and the provider and
vision catalogs on ``main``, the commit probe and the release metadata
on the GitHub API, the Windows installer as a release asset, the
version on PyPI's JSON API. From mainland China every one of those
hosts is sometimes fast and sometimes crawling, with or without a
proxy, and the unauthenticated GitHub API allows 60 requests an hour
per IP, which a shared exit IP spends for everyone behind it.

So each URL has more than one source, and a request races them:

* ``dl.vibe-sellers.com`` (``infra/cloudflare/dl``), a Cloudflare
  Worker that caches those URLs, asks the GitHub API with a token, and
  serves release assets from R2. A cache, not a second source of
  truth: nothing is pushed to it by hand, and old releases that know
  nothing of it keep reading GitHub.
* the origin itself (GitHub, PyPI).
* for PyPI's JSON, a mainland mirror of PyPI.

A request goes to the source that won last time; if it has not
answered within ``HEDGE_DELAY_S`` (or failed), the next one is asked
too, and the first good answer wins — the rest are cancelled. The
winner is remembered per kind of URL, so a machine that switches its
proxy on or off settles on the faster source within a request or two.
The GitHub API is the exception to "last winner first": the mirror is
always asked first, because the origin's per-IP limit is the one thing
the mirror exists to avoid.

Callers keep the origin URL they always had and call ``get`` /
``stream`` / ``urlopen`` here. A URL no route covers (a test fake, a
user override, a third-party host) has one source, itself, so every
``*_URL`` override keeps meaning "read exactly this".
``VIBE_SELLER_MIRROR`` overrides the mirror base; ``off`` turns every
extra source off (the test suite does, so a test reads only the URL it
names).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
import concurrent.futures
import contextlib
import dataclasses
import logging
import re
import time
from typing import Any
import urllib.error
import urllib.request

import httpx

from app import system_proxy
from app.env_options import Options

logger = logging.getLogger(__name__)

DEFAULT_MIRROR = 'https://dl.vibe-sellers.com'

REPO = 'zpoint/vibe-seller'
RAW_PREFIX = f'https://raw.githubusercontent.com/{REPO}/'
PYPI_JSON = 'https://pypi.org/pypi/vibe-seller/json'
# A mainland PyPI mirror that carries the JSON API and keeps up with
# pypi.org (checked against it: same version, same release list).
CN_PYPI_JSON = 'https://mirrors.cloud.tencent.com/pypi/json/vibe-seller'

#: How long the preferred source has before the next one is asked too.
HEDGE_DELAY_S = 2.0


@dataclasses.dataclass(frozen=True)
class Route:
    """One kind of URL: the origin prefix and what else serves it."""

    kind: str
    prefix: str
    mirror_path: str
    mirror_first: bool = False  # the GitHub API: avoid its IP limit


#: Keep in step with the routes in ``infra/cloudflare/dl/src/index.js``.
ROUTES: tuple[Route, ...] = (
    Route('raw', RAW_PREFIX, 'raw/'),
    Route('api', f'https://api.github.com/repos/{REPO}/', 'api/', True),
    Route(
        'release', f'https://github.com/{REPO}/releases/download/', 'release/'
    ),
    Route('pypi', 'https://pypi.org/pypi/vibe-seller/', 'pypi/'),
)

_OFF = {'off', '0', 'false', 'no'}
_SHA = re.compile(r'[0-9a-f]{40}')

# An answer outside these is not a win: the race goes on. If nothing
# wins, the origin's own answer is the caller's, whatever it is.
_GOOD = {200, 206, 304}

# kind -> the source label that answered first last time.
_winners: dict[str, str] = {}


@dataclasses.dataclass(frozen=True)
class Source:
    label: str  # 'mirror', 'origin', 'cn'
    url: str


def mirror_base() -> str | None:
    """The mirror's base URL, or None when it is switched off."""
    value = Options.UPSTREAM_MIRROR.get().strip()
    if value.lower() in _OFF:
        return None
    return (value or DEFAULT_MIRROR).rstrip('/')


def _route(url: str) -> Route | None:
    return next((r for r in ROUTES if url.startswith(r.prefix)), None)


def sources(url: str) -> list[Source]:
    """Every source of *url*, in the order a race asks them."""
    origin = Source('origin', url)
    base = mirror_base()
    route = _route(url)
    if base is None or route is None:
        return [origin]
    found = [
        Source(
            'mirror', f'{base}/{route.mirror_path}{url[len(route.prefix) :]}'
        ),
        origin,
    ]
    if url == PYPI_JSON:
        found.append(Source('cn', CN_PYPI_JSON))
    if route.mirror_first:
        return found
    # Last winner first; with no history the origin, which is where
    # every install read from before the mirror existed.
    first = _winners.get(route.kind, 'origin')
    return sorted(found, key=lambda s: s.label != first)


def candidates(url: str) -> list[str]:
    """The URLs a race for *url* asks, in order."""
    return [s.url for s in sources(url)]


def mirrored(url: str) -> str | None:
    """The mirror URL serving *url*, or None if the mirror does not."""
    return next((s.url for s in sources(url) if s.label == 'mirror'), None)


def _won(url: str, label: str) -> None:
    route = _route(url)
    if route is not None and _winners.get(route.kind) != label:
        _winners[route.kind] = label
        logger.info('upstream: %s now prefers %s', route.kind, label)


def reset_for_tests() -> None:
    _winners.clear()


def at_commit(url: str, commit: str | None) -> str:
    """*url* read at *commit* instead of ``main``.

    For a raw URL on this repo's ``main`` only; anything else (a test
    fake, an override, no commit) comes back unchanged. A tree fetched
    by commit is consistent — the manifest and every file it lists are
    the same snapshot, however stale any cache in between — and a
    commit-addressed URL never changes, so the mirror keeps it.
    """
    main = RAW_PREFIX + 'main/'
    if commit and _SHA.fullmatch(commit) and url.startswith(main):
        return f'{RAW_PREFIX}{commit}/{url[len(main) :]}'
    return url


# ── the race (async) ─────────────────────────────────────────────


async def _race(
    url: str,
    attempt: Callable[[str], Awaitable[Any]],
    status: Callable[[Any], int],
    discard: Callable[[Any], Awaitable[None]],
) -> Any:
    """Run *attempt* over the sources of *url*, hedged; see module doc.

    Returns the first result whose status is good. If none is, the
    origin's result (or, failing that, any result) — and if every
    source raised, the origin's exception. Results that lose are
    passed to *discard*.
    """
    srcs = sources(url)
    if len(srcs) == 1:
        return await attempt(url)
    pending: dict[asyncio.Task, Source] = {}
    done_bad: list[tuple[Source, Any]] = []
    errors: list[tuple[Source, BaseException]] = []
    queue = list(srcs)

    def launch() -> None:
        src = queue.pop(0)
        pending[asyncio.ensure_future(attempt(src.url))] = src

    launch()
    try:
        while pending:
            timeout = HEDGE_DELAY_S if queue else None
            finished, _ = await asyncio.wait(
                pending, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
            )
            if not finished:
                launch()  # the preferred source is slow: ask the next
                continue
            for task in finished:
                src = pending.pop(task)
                if task.exception() is not None:
                    errors.append((src, task.exception()))
                    logger.info(
                        'upstream %s failed: %s', src.url, task.exception()
                    )
                    continue
                result = task.result()
                if status(result) in _GOOD:
                    for _src, lost in done_bad:
                        await discard(lost)
                    _won(url, src.label)
                    return result
                logger.info('upstream %s answered %d', src.url, status(result))
                done_bad.append((src, result))
            if not pending and queue:
                launch()  # everything asked so far failed: next
    finally:
        for task in pending:
            task.cancel()
        for task in pending:
            with contextlib.suppress(BaseException):
                late = await task
                await discard(late)
    # Nobody won. The origin's answer is authoritative.
    for src, result in done_bad:
        if src.label == 'origin':
            for _src, res in done_bad:
                if res is not result:
                    await discard(res)
            return result
    if done_bad:
        for _, res in done_bad[1:]:
            await discard(res)
        return done_bad[0][1]
    origin_err = next((e for s, e in errors if s.label == 'origin'), None)
    raise origin_err or errors[-1][1]


async def _noop(_resp: Any) -> None:
    return None


async def get(client: httpx.AsyncClient, url: str, **kw) -> httpx.Response:
    """``client.get`` raced over the sources of *url*."""
    return await _race(
        url,
        lambda u: client.get(u, **kw),
        lambda r: r.status_code,
        _noop,
    )


async def get_many(
    client: httpx.AsyncClient,
    urls: dict[str, str],
    *,
    concurrency: int = 8,
    **kw,
) -> dict[str, httpx.Response | Exception]:
    """:func:`get` for many URLs at once (*key* → URL), *concurrency* at
    a time. Each value is the response, or the exception that ended its
    race — one file's failure never stops the others. A tree of ~100
    small files over a slow link takes the time of its slowest few,
    not the sum of all of them."""
    gate = asyncio.Semaphore(concurrency)

    async def one(key: str, url: str):
        async with gate:
            try:
                return key, await get(client, url, **kw)
            except Exception as exc:  # noqa: BLE001 — reported per file
                return key, exc

    return dict(await asyncio.gather(*(one(k, u) for k, u in urls.items())))


@contextlib.asynccontextmanager
async def stream(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    max_bytes: int = 8 << 20,
    **kw,
) -> AsyncIterator[httpx.Response]:
    """``client.stream`` raced over the sources of *url*.

    When there is more than one source the race takes the whole body,
    not just the status line: a source can answer at once and then
    trickle, and the one that delivers first is the one wanted. The
    body is read inside the race up to the caller's own cap
    *max_bytes* — never at all when the declared length is already
    over it, and stopping as soon as it is passed — and handed over
    already read, so the caller's streaming read and size checks run
    unchanged and still refuse what is too big. With one source
    nothing is read early: it is the plain ``client.stream``.
    """
    racing = len(sources(url)) > 1

    async def attempt(u: str):
        cm = client.stream(method, u, **kw)
        resp = await cm.__aenter__()
        resp._upstream_cm = cm  # closed with the response
        declared = resp.headers.get('content-length', '')
        oversize = declared.isdigit() and int(declared) > max_bytes
        if racing and resp.status_code in _GOOD and not oversize:
            try:
                chunks, size = [], 0
                async for chunk in resp.aiter_bytes():
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > max_bytes:
                        break  # enough for the caller to refuse it
            except BaseException:
                await cm.__aexit__(None, None, None)
                raise
            resp._content = b''.join(chunks)
        return resp

    async def close(resp: httpx.Response) -> None:
        await resp._upstream_cm.__aexit__(None, None, None)

    resp = await _race(url, attempt, lambda r: r.status_code, close)
    try:
        yield resp
    finally:
        await close(resp)


# ── the race (blocking, for urllib callers) ──────────────────────


def _status(resp: Any) -> int:
    return int(getattr(resp, 'status', None) or 200)


def _open_one(u: str, headers: dict[str, str] | None, timeout: float):
    req = urllib.request.Request(u, headers=dict(headers or {}))
    return system_proxy.urlopen(req, timeout=timeout)


def urlopen(url: str, *, headers: dict[str, str] | None = None, timeout: float):
    """``system_proxy.urlopen`` raced over the sources of *url*, decided
    on the response headers — for a body too large to hold in memory
    (an installer). For anything small use :func:`fetch`, which races
    the whole body: a source can answer fast and then trickle.
    """
    return _race_blocking(url, lambda u: _open_one(u, headers, timeout))


def fetch(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float,
    max_bytes: int = 8 << 20,
) -> bytes:
    """The body of *url*, raced over its sources; the first source to
    deliver ALL of it wins. Blocking, for the urllib callers (the
    Windows updater, the CLI). Each source gets the network path
    decided for its own host; an HTTP error is an exception in urllib,
    so a source that answers 4xx/5xx loses, and when every source fails
    the origin's error is raised. A body over *max_bytes* is an error.
    """

    def attempt(u: str) -> bytes:
        with _open_one(u, headers, timeout) as resp:
            body = resp.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise ValueError(f'{u}: body over {max_bytes} bytes')
        return body

    return _race_blocking(url, attempt)


def _race_blocking(url: str, attempt: Callable[[str], Any]) -> Any:
    """The blocking twin of :func:`_race`: success is "did not raise"."""
    srcs = sources(url)
    if len(srcs) == 1:
        return attempt(url)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(srcs))
    futures: dict[concurrent.futures.Future, Source] = {}
    errors: list[tuple[Source, BaseException]] = []
    queue = list(srcs)
    winner = None
    try:
        src = queue.pop(0)
        futures[pool.submit(attempt, src.url)] = src
        while futures:
            done, _ = concurrent.futures.wait(
                futures,
                timeout=HEDGE_DELAY_S if queue else None,
                return_when=concurrent.futures.FIRST_COMPLETED,
            )
            if not done:
                src = queue.pop(0)
                futures[pool.submit(attempt, src.url)] = src
                continue
            for fut in done:
                src = futures.pop(fut)
                exc = fut.exception()
                if exc is not None:
                    errors.append((src, exc))
                    logger.info('upstream %s failed: %s', src.url, exc)
                    continue
                winner = fut.result()
                _won(url, src.label)
                break
            if winner is not None:
                break
            if not futures and queue:
                src = queue.pop(0)
                futures[pool.submit(attempt, src.url)] = src
    finally:
        # Losers still in flight close their response when they land.
        for fut in futures:
            fut.add_done_callback(_close_late)
        pool.shutdown(wait=False)
    if winner is not None:
        return winner
    origin_err = next((e for s, e in errors if s.label == 'origin'), None)
    raise origin_err or errors[-1][1]


def _close_late(fut: concurrent.futures.Future) -> None:
    if fut.exception() is None:
        with contextlib.suppress(Exception):
            fut.result().close()  # bytes have no close: suppressed


def rank(
    urls: list[str],
    *,
    probe_bytes: int = 1 << 20,
    timeout: float = 15,
) -> list[str]:
    """*urls* with the quickest first, by a timed read of each.

    Every URL is asked for its first *probe_bytes* (a ``Range``
    request; a server that ignores it is read only that far) at once;
    the first to deliver them leads, the rest follow in their given
    order. No waiting for the slow ones: a source that would take the
    whole *timeout* to answer costs nothing once another has. If every
    probe fails the order is unchanged — the downloads themselves still
    get their chance.
    """
    if len(urls) <= 1:
        return list(urls)

    def probe(u: str) -> None:
        req = urllib.request.Request(
            u,
            headers={
                'User-Agent': 'vibe-seller',
                'Range': f'bytes=0-{probe_bytes - 1}',
            },
        )
        with system_proxy.urlopen(req, timeout=timeout) as resp:
            got = 0
            while chunk := resp.read(64 * 1024):
                got += len(chunk)
                if got >= probe_bytes:
                    break

    start = time.monotonic()
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(urls))
    futures = {pool.submit(probe, u): u for u in urls}
    first = None
    try:
        for fut in concurrent.futures.as_completed(futures):
            if fut.exception() is None:
                first = futures[fut]
                break
            logger.info('probe %s failed: %s', futures[fut], fut.exception())
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if first is None:
        return list(urls)
    logger.info('probe: %s first, in %.1fs', first, time.monotonic() - start)
    return [first, *(u for u in urls if u != first)]


def fastest(url: str, *, probe_bytes: int = 1 << 20, timeout: float = 15):
    """The sources of *url*, quickest first (:func:`rank`) — for a large
    download, where one megabyte per source decides 700."""
    srcs = sources(url)
    ranked = rank(
        [s.url for s in srcs], probe_bytes=probe_bytes, timeout=timeout
    )
    if len(srcs) > 1:
        _won(url, next(s.label for s in srcs if s.url == ranked[0]))
    return ranked
