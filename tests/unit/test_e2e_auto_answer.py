"""The e2e auto-answer thread outlives no server it listens to."""

import socket
import struct
import threading

import pytest

from tests.e2e.e2e_helpers import _auto_answer_listener

pytestmark = pytest.mark.unit


def test_a_server_stopped_during_login_ends_the_thread_quietly():
    """A stopping server resets the login request instead of refusing
    the connection; the error must not escape the thread, where pytest
    charges it to whichever test runs next."""
    server = socket.create_server(('127.0.0.1', 0))
    hits = []

    def reset_one_request():
        conn, _ = server.accept()
        hits.append(conn.recv(65536))
        # Linger 0: close() sends RST, as a killed process does.
        conn.setsockopt(
            socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0)
        )
        conn.close()

    peer = threading.Thread(target=reset_one_request, daemon=True)
    peer.start()
    port = server.getsockname()[1]
    try:
        _auto_answer_listener(f'http://127.0.0.1:{port}', threading.Event(), {})
    finally:
        server.close()
    peer.join(timeout=5)
    assert hits, 'the login request never reached the server'
