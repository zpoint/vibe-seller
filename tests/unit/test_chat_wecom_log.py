"""At DEBUG the socket library logs frames; the WeCom subscribe frame
ends with the bot's secret."""

import asyncio
import logging

import pytest
import websockets

from app.chat_channels import wecom

pytestmark = pytest.mark.unit

SECRET = 'fake-secret-' + 'x' * 30 + 'THE-SECRET-TAIL'


async def test_the_secret_is_in_no_log_line_at_debug(monkeypatch, caplog):
    subscribed = asyncio.Event()

    async def serve(socket):
        await socket.recv()
        subscribed.set()

    async with websockets.serve(serve, '127.0.0.1', 0) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(
            wecom, 'api_url', lambda *_: f'ws://127.0.0.1:{port}'
        )
        caplog.set_level(logging.DEBUG)
        adapter = wecom.WeComAdapter({'bot_id': 'bot', 'secret': SECRET})
        running = asyncio.create_task(adapter.run(lambda: None, None))
        await subscribed.wait()
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
    # The server here is the platform's side, not ours.
    ours = [r for r in caplog.records if r.name != 'websockets.server']
    assert not [r for r in ours if 'THE-SECRET-TAIL' in r.getMessage()]
