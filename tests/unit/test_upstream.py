"""Racing the sources of the project's GitHub/PyPI URLs (app/upstream.py).

The contract: the preferred source is asked first, a slow or failing
one hands the race to the next, the first good answer wins and is
remembered, and when no extra source can answer the origin's own
answer is the caller's — an install never depends on the mirror.
"""

import asyncio
import io
from pathlib import Path
import threading
import time
import urllib.error

import httpx
import pytest

from app import upstream, windows_update as wu

pytestmark = pytest.mark.unit

MIRROR = 'https://mirror.test'
RAW = 'https://raw.githubusercontent.com/zpoint/vibe-seller/main/app/knowledge'
API = 'https://api.github.com/repos/zpoint/vibe-seller/releases/latest'
SHA = 'a' * 40


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    upstream.reset_for_tests()
    monkeypatch.setattr(upstream, 'HEDGE_DELAY_S', 0.2)
    yield
    upstream.reset_for_tests()


@pytest.fixture
def mirror_on(monkeypatch):
    monkeypatch.setenv('VIBE_SELLER_MIRROR', MIRROR)


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _source(request) -> str:
    host = request.url.host
    return {'mirror.test': 'mirror'}.get(host, 'origin')


# ── which sources, in which order ────────────────────────────────


def test_each_origin_maps_to_its_mirror_path(mirror_on):
    cases = {
        f'{RAW}/MANIFEST.txt': f'{MIRROR}/raw/main/app/knowledge/MANIFEST.txt',
        API: f'{MIRROR}/api/releases/latest',
        'https://github.com/zpoint/vibe-seller/releases/download/v1.2.3/'
        'VibeSeller-Setup.exe': (
            f'{MIRROR}/release/v1.2.3/VibeSeller-Setup.exe'
        ),
        upstream.PYPI_JSON: f'{MIRROR}/pypi/json',
    }
    for origin, mirror in cases.items():
        assert upstream.mirrored(origin) == mirror
        assert origin in upstream.candidates(origin)


def test_pypi_json_also_has_a_mainland_mirror(mirror_on):
    assert upstream.CN_PYPI_JSON in upstream.candidates(upstream.PYPI_JSON)


def test_with_no_history_the_origin_goes_first(mirror_on):
    assert upstream.candidates(f'{RAW}/x')[0] == f'{RAW}/x'


def test_the_github_api_always_asks_the_mirror_first(mirror_on):
    """The origin's per-IP limit is what the mirror is there to avoid."""
    upstream._won(API, 'origin')
    assert upstream.candidates(API)[0].startswith(MIRROR)


def test_a_url_no_route_covers_is_read_as_is(mirror_on):
    for url in (
        'http://127.0.0.1:9/fake/releases/latest',  # a test fake
        'https://api.github.com/repos/someone/else/releases',
        'https://models.dev/api.json',
    ):
        assert upstream.candidates(url) == [url]


def test_off_reads_only_the_origin(monkeypatch):
    monkeypatch.setenv('VIBE_SELLER_MIRROR', 'off')
    assert upstream.candidates(upstream.PYPI_JSON) == [upstream.PYPI_JSON]


def test_unset_uses_the_published_mirror(monkeypatch):
    monkeypatch.delenv('VIBE_SELLER_MIRROR', raising=False)
    assert upstream.mirror_base() == upstream.DEFAULT_MIRROR


def test_a_tree_is_read_at_the_probed_commit():
    assert upstream.at_commit(RAW, SHA) == (
        f'https://raw.githubusercontent.com/zpoint/vibe-seller/{SHA}'
        '/app/knowledge'
    )
    assert upstream.at_commit(RAW, None) == RAW
    assert upstream.at_commit(RAW, 'not-a-sha') == RAW
    fake = 'http://127.0.0.1:8123/app/knowledge'
    assert upstream.at_commit(fake, SHA) == fake


# ── the race ─────────────────────────────────────────────────────


async def test_a_fast_preferred_source_is_the_only_request(mirror_on):
    seen = []

    def handler(request):
        seen.append(_source(request))
        return httpx.Response(200, text='origin')

    async with _client(handler) as client:
        resp = await upstream.get(client, f'{RAW}/MANIFEST.txt')
    assert resp.text == 'origin' and seen == ['origin']


async def test_a_slow_source_is_overtaken_and_the_winner_remembered(mirror_on):
    async def handler(request):
        if _source(request) == 'origin':
            await asyncio.sleep(5)  # crawling, not failed
        return httpx.Response(200, text=_source(request))

    async with _client(handler) as client:
        start = time.monotonic()
        resp = await upstream.get(client, f'{RAW}/MANIFEST.txt')
    assert resp.text == 'mirror'
    assert time.monotonic() - start < 2  # never waited out the origin
    assert upstream.candidates(f'{RAW}/x')[0].startswith(MIRROR)


@pytest.mark.parametrize('failure', ['refused', 403, 404, 502])
async def test_a_failing_source_hands_over_at_once(mirror_on, failure):
    def handler(request):
        if _source(request) == 'origin':
            if failure == 'refused':
                raise httpx.ConnectError('refused', request=request)
            return httpx.Response(failure)
        return httpx.Response(200, text='mirror')

    async with _client(handler) as client:
        start = time.monotonic()
        resp = await upstream.get(client, f'{RAW}/MANIFEST.txt')
    assert resp.text == 'mirror'
    assert time.monotonic() - start < upstream.HEDGE_DELAY_S


async def test_a_304_is_a_win(mirror_on):
    def handler(request):
        return httpx.Response(304)

    async with _client(handler) as client:
        resp = await upstream.get(
            client, f'{RAW}/MANIFEST.txt', headers={'If-None-Match': '"x"'}
        )
    assert resp.status_code == 304


async def test_when_nobody_wins_the_origins_answer_is_the_callers(mirror_on):
    def handler(request):
        return httpx.Response(503 if _source(request) == 'mirror' else 403)

    async with _client(handler) as client:
        resp = await upstream.get(client, API)
    assert resp.status_code == 403


async def test_when_every_source_is_unreachable_the_origins_error_is_raised(
    mirror_on,
):
    def handler(request):
        raise httpx.ConnectError(_source(request), request=request)

    async with _client(handler) as client:
        with pytest.raises(httpx.ConnectError, match='origin'):
            await upstream.get(client, f'{RAW}/MANIFEST.txt')


async def test_stream_races_and_closes_the_loser(mirror_on):
    closed = []

    class _Body(httpx.AsyncByteStream):
        def __init__(self, name):
            self.name = name

        async def __aiter__(self):
            yield self.name.encode()

        async def aclose(self):
            closed.append(self.name)

    def handler(request):
        src = _source(request)
        return httpx.Response(
            500 if src == 'origin' else 200, stream=_Body(src)
        )

    async with _client(handler) as client:
        async with upstream.stream(client, 'GET', f'{RAW}/x.py') as resp:
            assert await resp.aread() == b'mirror'
    assert sorted(closed) == ['mirror', 'origin']


async def test_a_raced_stream_still_stops_at_the_callers_cap(mirror_on):
    """Reading inside the race must not buffer a huge body: it stops
    just past the cap, and the caller still sees too many bytes."""
    produced = []

    async def body():
        for i in range(10):
            produced.append(i)
            yield b'x' * 1024

    def handler(request):
        if _source(request) == 'origin':
            return httpx.Response(500)
        return httpx.Response(200, content=body())

    async with _client(handler) as client:
        async with upstream.stream(
            client, 'GET', f'{RAW}/x.py', max_bytes=3000
        ) as resp:
            got = b''.join([c async for c in resp.aiter_bytes()])
    assert len(got) > 3000
    assert len(produced) < 10


async def test_a_trickling_body_loses_to_a_complete_one(mirror_on):
    """Headers fast, body slow: the race is on the whole body."""

    async def trickle():
        yield b'a'
        await asyncio.sleep(5)
        yield b'b'

    def handler(request):
        if _source(request) == 'origin':
            return httpx.Response(200, content=trickle())
        return httpx.Response(200, content=b'whole')

    async with _client(handler) as client:
        start = time.monotonic()
        async with upstream.stream(client, 'GET', f'{RAW}/x.py') as resp:
            assert await resp.aread() == b'whole'
    assert time.monotonic() - start < 2


def test_fetch_races_the_whole_body(mirror_on, monkeypatch):
    """The Windows timeout seen live: a source whose headers came fast
    but whose body crawled won a header race and then timed out."""

    class _Trickle(io.BytesIO):
        def read(self, n=-1):
            time.sleep(5)
            return super().read(n)

    def fake_urlopen(req, timeout):
        if req.full_url.startswith(MIRROR):
            return io.BytesIO(b'{"tag_name": "v1"}')
        return _Trickle(b'{"tag_name": "v1"}')

    monkeypatch.setattr(upstream.system_proxy, 'urlopen', fake_urlopen)
    start = time.monotonic()
    assert upstream.fetch(f'{RAW}/x', timeout=10) == b'{"tag_name": "v1"}'
    assert time.monotonic() - start < 2


def test_urlopen_races_too(mirror_on, monkeypatch):
    release = threading.Event()

    def fake_urlopen(req, timeout):
        if req.full_url.startswith(MIRROR):
            return io.BytesIO(b'mirror')
        release.wait(5)  # the origin crawls
        return io.BytesIO(b'origin')

    monkeypatch.setattr(upstream.system_proxy, 'urlopen', fake_urlopen)
    start = time.monotonic()
    resp = upstream.urlopen(f'{RAW}/x', timeout=10)
    release.set()
    assert resp.read() == b'mirror'
    assert time.monotonic() - start < 2


def test_urlopen_raises_the_origins_error_when_all_fail(mirror_on, monkeypatch):
    def fake_urlopen(req, timeout):
        src = 'mirror' if req.full_url.startswith(MIRROR) else 'origin'
        raise urllib.error.URLError(src)

    monkeypatch.setattr(upstream.system_proxy, 'urlopen', fake_urlopen)
    with pytest.raises(urllib.error.URLError, match='origin'):
        upstream.urlopen(f'{RAW}/x', timeout=10)


def test_the_windows_release_check_reads_github_when_the_mirror_is_down(
    mirror_on, monkeypatch
):
    opened = []

    def fake_urlopen(req, timeout):
        opened.append(req.full_url)
        if req.full_url.startswith(MIRROR):
            raise urllib.error.URLError('unreachable')
        return io.BytesIO(b'{"tag_name": "v1.0.0"}')

    monkeypatch.setattr(upstream.system_proxy, 'urlopen', fake_urlopen)
    monkeypatch.delenv('VIBE_SELLER_RELEASES_URL', raising=False)
    assert wu._fetch_release()['tag_name'] == 'v1.0.0'
    assert opened == [f'{MIRROR}/api/releases/latest', API]


# ── the installer: fastest source, resume on another ─────────────


def test_the_fastest_source_is_downloaded_from(mirror_on, monkeypatch):
    origin = (
        'https://github.com/zpoint/vibe-seller/releases/download/'
        'v9.9.9/VibeSeller-Setup.exe'
    )

    def fake_urlopen(req, timeout):
        if not req.full_url.startswith(MIRROR):
            time.sleep(0.3)  # the slower one today
        return io.BytesIO(b'x' * 2048)

    monkeypatch.setattr(upstream.system_proxy, 'urlopen', fake_urlopen)
    ranked = upstream.fastest(origin, probe_bytes=1024)
    assert ranked[0].startswith(MIRROR) and ranked[1] == origin


def test_the_installer_resumes_from_another_source_after_a_drop(
    mirror_on, monkeypatch, tmp_path: Path
):
    """A source that dies midway leaves its bytes in the .part; the
    next continues from there with a Range request."""
    blob = bytes(range(256)) * 400
    origin = (
        'https://github.com/zpoint/vibe-seller/releases/download/'
        'v9.9.9/VibeSeller-Setup.exe'
    )
    ranges = []

    class _Broken(io.BytesIO):
        status = 200
        headers = {'Content-Length': str(len(blob))}

        def read(self, n=-1):
            if self.tell() >= 30000:
                raise ConnectionResetError('mirror dropped')
            return super().read(min(n, 10000))

    class _Rest(io.BytesIO):
        status = 206

    def fake_urlopen(req, timeout):
        if req.full_url.startswith(MIRROR):
            return _Broken(blob)
        start = int(req.headers['Range'].split('=')[1].rstrip('-'))
        ranges.append(start)
        rest = _Rest(blob[start:])
        rest.headers = {
            'Content-Range': f'bytes {start}-{len(blob) - 1}/{len(blob)}',
            'Content-Length': str(len(blob) - start),
        }
        return rest

    monkeypatch.setattr(wu.system_proxy, 'urlopen', fake_urlopen)
    monkeypatch.setattr(
        upstream, 'fastest', lambda url: [upstream.mirrored(url), url]
    )
    part = tmp_path / 'x.part'
    wu._download_from_candidates(origin, part, None, len(blob))
    assert ranges == [30000]
    assert part.read_bytes() == blob


def test_rank_puts_the_first_to_deliver_first_without_waiting(monkeypatch):
    """A source that would take its whole timeout costs nothing once
    another has delivered."""

    def fake_urlopen(req, timeout):
        if 'slow' in req.full_url:
            time.sleep(3)
        return io.BytesIO(b'x' * 100)

    monkeypatch.setattr(upstream.system_proxy, 'urlopen', fake_urlopen)
    start = time.monotonic()
    ranked = upstream.rank(['https://slow.test/', 'https://quick.test/'])
    assert ranked == ['https://quick.test/', 'https://slow.test/']
    assert time.monotonic() - start < 1.5


def test_rank_keeps_the_order_when_every_probe_fails(monkeypatch):
    def fake_urlopen(req, timeout):
        raise urllib.error.URLError('down')

    monkeypatch.setattr(upstream.system_proxy, 'urlopen', fake_urlopen)
    assert upstream.rank(['https://a.test/', 'https://b.test/']) == [
        'https://a.test/',
        'https://b.test/',
    ]
