"""Gate tests for the bare-HTTP-client checker.

The analyzer itself lives in ``scripts/check_bare_http_clients.py`` —
runnable standalone (``python scripts/check_bare_http_clients.py``) and
imported here. This file is the CI gate plus the analyzer's own
self-tests, run on inline source snippets.
"""

import textwrap

import pytest

from scripts.check_bare_http_clients import (
    HATCH_MARKER,
    BareClientChecker,
    Violation,
    load_app_sources,
)

pytestmark = pytest.mark.unit


# -- the gate ----------------------------------------------------


def test_every_outbound_request_takes_a_decided_path() -> None:
    sources, paths = load_app_sources()
    violations = BareClientChecker(sources, paths).violations()
    report = '\n'.join(v.format() for v in violations)
    assert not violations, f'{len(violations)} bare HTTP client(s):\n{report}'


def test_bare_client_ok_comments_require_a_reason() -> None:
    sources, paths = load_app_sources()
    bad = []
    for dotted, source in sorted(sources.items()):
        for lineno, line in enumerate(source.splitlines(), 1):
            match = HATCH_MARKER.search(line)
            if match is not None and not match.group('reason').strip():
                bad.append(f'{paths[dotted]}:{lineno}')
    assert not bad, f'bare-client-ok without a reason: {", ".join(bad)}'


# -- self-tests for the checker ----------------------------------


def _src(text: str) -> str:
    """Snippet with stable line numbers (no leading blank line)."""
    return textwrap.dedent(text).strip('\n') + '\n'


def _check(**sources: str) -> list[Violation]:
    paths = {name: f'{name.replace(".", "/")}.py' for name in sources}
    return BareClientChecker(sources, paths).violations()


def test_bare_async_client_is_flagged() -> None:
    source = _src(
        """
        import httpx

        async def fetch(url):
            async with httpx.AsyncClient() as client:
                return await client.get(url)
        """
    )
    violations = _check(**{'app.fetcher': source})
    assert len(violations) == 1
    assert 'httpx.AsyncClient' in violations[0].format()


def test_client_alias_assignment_is_flagged() -> None:
    source = _src(
        """
        import httpx

        _client_factory = httpx.AsyncClient
        """
    )
    violations = _check(**{'app.fetcher': source})
    assert len(violations) == 1
    assert 'client alias' in violations[0].format()


def test_from_httpx_import_construction_is_flagged() -> None:
    source = _src(
        """
        from httpx import AsyncClient

        async def fetch(url):
            async with AsyncClient() as client:
                return await client.get(url)
        """
    )
    violations = _check(**{'app.fetcher': source})
    assert len(violations) == 1
    assert 'AsyncClient(...)' in violations[0].format()


def test_local_class_named_client_is_not_flagged() -> None:
    source = _src(
        """
        class Client:
            pass

        def build():
            return Client()
        """
    )
    assert not _check(**{'app.fetcher': source})


def test_urllib_urlopen_is_flagged() -> None:
    source = _src(
        """
        import urllib.request

        def fetch(url):
            return urllib.request.urlopen(url)
        """
    )
    violations = _check(**{'app.fetcher': source})
    assert len(violations) == 1
    assert 'urllib.request.urlopen' in violations[0].format()


def test_urlopen_imported_from_urllib_request_is_flagged() -> None:
    source = _src(
        """
        from urllib.request import urlopen

        def fetch(url):
            return urlopen(url)
        """
    )
    violations = _check(**{'app.fetcher': source})
    assert len(violations) == 1


def test_local_urlopen_function_is_not_flagged() -> None:
    source = _src(
        """
        def urlopen(url):
            return None

        def fetch(url):
            return urlopen(url)
        """
    )
    assert not _check(**{'app.fetcher': source})


def test_requests_use_is_flagged() -> None:
    source = _src(
        """
        import requests

        def fetch(url):
            return requests.get(url)
        """
    )
    violations = _check(**{'app.fetcher': source})
    assert len(violations) == 1
    assert 'requests.get' in violations[0].format()


def test_decided_path_modules_are_exempt() -> None:
    source = _src(
        """
        import httpx

        async def release_client(url):
            return httpx.AsyncClient()
        """
    )
    assert not _check(**{'app.update_check': source})


def test_loopback_only_modules_are_exempt() -> None:
    source = _src(
        """
        import httpx

        async def call_local(port):
            async with httpx.AsyncClient(trust_env=False) as client:
                return await client.get(f'http://127.0.0.1:{port}')
        """
    )
    assert not _check(**{'app.mcp_server': source})


def test_bare_client_ok_with_reason_is_honored() -> None:
    source = _src(
        """
        import httpx

        async def fetch(url):
            async with httpx.AsyncClient() as client:  # bare-client-ok: one-shot loopback health check
                return await client.get(url)
        """
    )
    assert not _check(**{'app.fetcher': source})


# -- websocket clients name their proxy --------------------------


def test_websocket_connect_without_proxy_is_flagged() -> None:
    source = _src(
        """
        import websockets

        async def attach(ws_url):
            return await websockets.connect(ws_url, max_size=2**20)
        """
    )
    violations = _check(**{'app.attacher': source})
    assert len(violations) == 1
    assert 'websockets.connect(...) no proxy=' in violations[0].format()


def test_websocket_connect_naming_its_proxy_is_not_flagged() -> None:
    source = _src(
        """
        import websockets

        async def attach(ws_url):
            return await websockets.connect(ws_url, proxy=None)
        """
    )
    assert not _check(**{'app.attacher': source})


def test_websocket_connect_spellings_are_all_flagged() -> None:
    source = _src(
        """
        import websockets
        import websockets.sync.client
        from websockets.asyncio.client import connect

        async def attach(ws_url):
            await websockets.asyncio.client.connect(ws_url)
            websockets.sync.client.connect(ws_url)
            return await connect(ws_url)
        """
    )
    violations = _check(**{'app.attacher': source})
    assert sorted(v.line for v in violations) == [6, 7, 8]


def test_websocket_rule_applies_to_loopback_only_modules() -> None:
    # A loopback-only module may use an env-free HTTP client, but a
    # websocket connect without proxy= still reads the env and OS proxy.
    source = _src(
        """
        import websockets

        async def attach(port):
            return await websockets.connect(f'ws://127.0.0.1:{port}')
        """
    )
    violations = _check(**{'app.mcp_server': source})
    assert len(violations) == 1
