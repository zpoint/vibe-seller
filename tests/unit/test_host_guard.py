"""The run cannot launch or drive a real app (tests/host_guard.py).

Every case is harmless if the guard is missing: the signal goes to pid 1,
the programs do nothing, and the app named does not exist.
"""

import signal
import socket
import subprocess
import sys
import webbrowser

import pytest

from app.browser import mac_inspector
from app.browser.vendors import registered_vendor_specs
from tests import host_guard

pytestmark = pytest.mark.unit


@pytest.fixture
def refusals():
    """Lets a test provoke refusals without failing at teardown."""
    before = len(host_guard.refused())
    yield host_guard.refused()
    del host_guard.refused()[before:]


@pytest.mark.skipif(sys.platform == 'win32', reason='no SIGUSR1')
def test_the_inspector_signal_cannot_reach_a_process_of_the_machine(
    refusals,
):
    with pytest.raises(host_guard.HostAccessRefused):
        mac_inspector.send_usr1(1)


@pytest.mark.skipif(sys.platform == 'win32', reason='no SIGUSR1')
def test_the_inspector_signal_reaches_the_runs_own_process():
    child = subprocess.Popen([
        sys.executable,
        '-c',
        'import time; time.sleep(30)',
    ])
    try:
        mac_inspector.send_usr1(child.pid)
        assert child.wait(timeout=10) == -signal.SIGUSR1
    finally:
        child.kill()
        child.wait(timeout=10)


@pytest.mark.parametrize(
    'command',
    [
        ['open', '-a', 'No Such App For Tests'],
        ['/usr/bin/osascript', '-e', 'return 1'],
        ['/Applications/NoSuchApp.app/Contents/MacOS/NoSuchApp'],
        ['sh', '-c', 'true && open -a "No Such App For Tests"'],
    ],
)
def test_no_real_app_is_started(refusals, command):
    with pytest.raises(host_guard.HostAccessRefused):
        subprocess.run(command, capture_output=True, check=False)


def test_no_browser_window_is_opened(refusals):
    with pytest.raises(host_guard.HostAccessRefused):
        browser = webbrowser.GenericBrowser('no-such-browser-for-tests')
        browser.open('http://127.0.0.1:9')


@pytest.mark.parametrize('port', [7777, 9229])
def test_a_real_clients_port_is_not_connected_to(refusals, port):
    with socket.socket() as sock:
        with pytest.raises(host_guard.HostAccessRefused):
            sock.connect(('127.0.0.1', port))


def test_a_port_the_system_assigned_to_this_process_is_its_own(monkeypatch):
    """Port 0 can hand out a client's number: Windows builds every event
    loop's socket pair that way, and drew 50325 in CI."""
    with socket.socket() as server, socket.socket() as client:
        server.bind(('127.0.0.1', 0))
        server.listen()
        port = server.getsockname()[1]
        monkeypatch.setattr(host_guard, 'REAL_CLIENT_PORTS', frozenset({port}))
        client.connect(('127.0.0.1', port))


def test_a_socket_wrapped_from_a_bound_one_is_still_this_process(monkeypatch):
    """A test's HTTPS server wraps its listening socket: ``wrap_socket``
    detaches the bound socket the guard tracked and the new socket
    never passed through ``bind``. Port 0 can hand that server a
    client's number, and the connect is to its own server."""
    server = socket.socket()
    server.bind(('127.0.0.1', 0))
    server.listen()
    port = server.getsockname()[1]
    wrapped = socket.socket(fileno=server.detach())
    try:
        monkeypatch.setattr(host_guard, 'REAL_CLIENT_PORTS', frozenset({port}))
        with socket.socket() as client:
            client.connect(('127.0.0.1', port))
    finally:
        wrapped.close()


def test_a_udp_socket_does_not_serve_a_clients_port(refusals, monkeypatch):
    with (
        socket.socket(type=socket.SOCK_DGRAM) as udp,
        socket.socket() as client,
    ):
        udp.bind(('127.0.0.1', 0))
        port = udp.getsockname()[1]
        monkeypatch.setattr(host_guard, 'REAL_CLIENT_PORTS', frozenset({port}))
        with pytest.raises(host_guard.HostAccessRefused):
            client.connect(('127.0.0.1', port))


def test_a_refusal_survives_except_exception(refusals):
    with pytest.raises(host_guard.HostAccessRefused):
        try:
            subprocess.run(['osascript', '-e', 'return 1'], check=False)
        except Exception:
            pass
    assert refusals


def test_every_vendor_api_port_is_guarded():
    specs = registered_vendor_specs().values()
    ports = {port for spec in specs for port in spec.local_ports}
    assert ports
    assert ports <= host_guard.REAL_CLIENT_PORTS


def test_a_port_beside_a_fake_skips_the_reserved_ones(monkeypatch):
    """A fake server's random port can sit right below a client's own
    (50324 → 50325): the beside port steps over every reserved one."""
    for reserved in host_guard.REAL_CLIENT_PORTS:
        port = host_guard.beside_port(reserved - 1)
        assert port not in host_guard.REAL_CLIENT_PORTS
        assert port >= reserved
    assert host_guard.beside_port(12345) == 12346
    # Consecutive reserved numbers are skipped one by one.
    monkeypatch.setattr(host_guard, 'REAL_CLIENT_PORTS', frozenset({100, 101}))
    assert host_guard.beside_port(99) == 102
