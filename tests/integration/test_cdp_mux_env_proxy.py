"""The CDP mux reaches its browser directly, whatever proxy the env names.

The env here is what a proxy client's "copy terminal proxy command"
exports — ``https_proxy`` / ``http_proxy`` / ``all_proxy``, no
``no_proxy`` — pointing at a proxy that hands every connection to a
remote node. Such a proxy answers a CONNECT with 200 and then closes,
because the remote node cannot reach the local host's loopback. The mux's
upstream websocket must never be sent there.
"""

import asyncio
import json
import socket

import pytest
import websockets

from app.browser.cdp_mux_proxy import CDPMuxProxy
from tests.integration.conftest import cleanup_browser_tabs

_PROXY_VARS = (
    'http_proxy',
    'https_proxy',
    'all_proxy',
    'HTTP_PROXY',
    'HTTPS_PROXY',
    'ALL_PROXY',
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


async def _remote_only_proxy(
    seen: list[bytes],
) -> tuple[asyncio.Server, str]:
    """A proxy whose every CONNECT is accepted, then dropped."""

    async def handle(reader, writer):
        request = await reader.readuntil(b'\r\n\r\n')
        seen.append(request.split(b'\r\n', 1)[0])
        writer.write(b'HTTP/1.1 200 Connection established\r\n\r\n')
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, '127.0.0.1', 0)
    port = server.sockets[0].getsockname()[1]
    return server, f'http://127.0.0.1:{port}'


@pytest.mark.integration
@pytest.mark.asyncio
async def test_upstream_goes_direct_with_a_proxy_in_the_env(
    _browser, monkeypatch
):
    seen: list[bytes] = []
    server, proxy_url = await _remote_only_proxy(seen)
    for var in _PROXY_VARS:
        monkeypatch.setenv(var, proxy_url)
    for var in ('no_proxy', 'NO_PROXY'):
        monkeypatch.delenv(var, raising=False)

    listen_port = _free_port()
    mux = CDPMuxProxy(
        listen_port=listen_port,
        target_port=_browser,
        max_clients=2,
        cleanup_grace=0,
    )
    try:
        await mux.start()
        async with websockets.connect(
            f'ws://127.0.0.1:{listen_port}/client-env-proxy', proxy=None
        ) as ws:
            await ws.send(json.dumps({'id': 1, 'method': 'Target.getTargets'}))
            while True:
                reply = json.loads(await asyncio.wait_for(ws.recv(), 10))
                if reply.get('id') == 1:
                    break
        assert 'targetInfos' in reply.get('result', {}), reply
    finally:
        await mux.stop()
        server.close()
        await server.wait_closed()
        await cleanup_browser_tabs(_browser)
    assert seen == [], f'the mux sent its upstream to the proxy: {seen}'
