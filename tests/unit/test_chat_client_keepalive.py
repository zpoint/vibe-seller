"""The chat e2e client drops idle connections before the server does."""

import pytest
import uvicorn

from tests.e2e import chat_harness

pytestmark = pytest.mark.unit


def test_the_chat_client_drops_idle_connections_before_the_server():
    """httpx's default keepalive_expiry (5 s) equals uvicorn's default
    keep-alive timeout, so the client can reuse a pooled connection at
    the moment the server closes it ("Connection reset by peer")."""
    limit = chat_harness.CLIENT_LIMITS.keepalive_expiry
    server = uvicorn.Config(
        lambda scope, receive, send: None
    ).timeout_keep_alive
    assert 0 < limit < server
    with chat_harness.new_client() as client:
        assert client.timeout.read == 30
