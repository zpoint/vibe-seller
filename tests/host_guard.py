"""A test run never launches or drives a real app on this machine.

A test that fakes one platform's layer and runs on another gets the real
one: client tests faking only the Windows layers started the developer's
desktop client on a Mac and sent it SIGUSR1, which ends an app that has
only just started. So the rule is enforced here, not left to each test.

An audit hook sees the real call however it was imported, cannot be
removed, and never fires for a faked one. It refuses:

* starting a program that opens or controls other apps, or an app
  installed in ``/Applications``;
* SIGUSR1 (opens an Electron app's inspector) to a process this one did
  not create;
* connecting to a port a real client, or the developer's own server,
  listens on, unless this process listens there itself (a fake).

It does not see inside child processes.
"""

import os
import re
import shlex
import signal
import socket
import sys
import weakref

import psutil

__all__ = [
    'REAL_CLIENT_PORTS',
    'HostAccessRefused',
    'beside_port',
    'install',
    'refused',
]

# The app server's default, the Electron inspector, then each browser
# vendor's local API (test_host_guard.py pins the vendor ports against
# the registry).
REAL_CLIENT_PORTS = frozenset({
    3980,
    6873,
    7777,
    9229,
    10039,
    16851,
    17801,
    50325,
    54345,
})


def beside_port(port: int) -> int:
    """The first port after *port* that is not reserved for a real client.

    A fake server bound to port 0 gets whatever number the system hands
    out, including the one just below a client's own (50324 → 50325,
    the AdsPower default). A test that needs an address nothing listens
    on asks for it here rather than adding 1 itself: the guard would
    refuse a connect to a reserved port.
    """
    candidate = port + 1
    while candidate in REAL_CLIENT_PORTS:
        candidate += 1
    return candidate


_LAUNCHERS = frozenset({
    'killall',
    'launchctl',
    'open',
    'osascript',
    'xdg-open',
})
_SHELLS = frozenset({'bash', 'cmd.exe', 'sh', 'zsh'})
_IN_SHELL = re.compile(
    r'(?:^|[;&|(])\s*(?:exec\s+)?(?:/\S*/)?'
    rf'(?:{"|".join(map(re.escape, sorted(_LAUNCHERS)))})(?=\s|$)'
)
_INSTALLED_APP = re.compile(r'^(?:/Users/[^/]+)?/Applications/.*\.app/')
_LOOPBACK = ('127.', '::1', 'localhost', '0.0.0.0')
_SIGUSR1 = getattr(signal, 'SIGUSR1', None)

_refused: list[str] = []
# Every socket this process binds. Most ask for port 0, so which port one
# holds is only known afterwards: read it at connect time.
_bound: 'weakref.WeakSet[socket.socket]' = weakref.WeakSet()
_installed = False


class HostAccessRefused(BaseException):
    """A BaseException so the code under test cannot swallow it with
    ``except Exception``."""


def refused() -> list[str]:
    return _refused


def _refuse(what: str) -> None:
    _refused.append(what)
    raise HostAccessRefused(
        f'a test reached the real machine: {what}. Fake the layer that '
        'does this (tests/host_guard.py).'
    )


def _check_command(argv) -> None:
    if isinstance(argv, str | bytes):
        argv = [argv]
    argv = [os.fsdecode(a) for a in argv]
    if not argv:
        return
    name = os.path.basename(argv[0]).lower()
    if name in _LAUNCHERS or _INSTALLED_APP.match(argv[0]):
        _refuse(f'run {argv[:4]}')
    if name in _SHELLS and len(argv) > 2 and argv[1] in ('-c', '/c'):
        if _IN_SHELL.search(argv[2]):
            _refuse(f'run {argv[:3]}')


def _is_own(pid: int) -> bool:
    try:
        return pid == os.getpid() or any(
            p.pid == os.getpid() for p in psutil.Process(pid).parents()
        )
    except psutil.NoSuchProcess:
        return True  # nothing to protect: let the call report it
    except psutil.Error:
        return False


def _on_subprocess(args) -> None:
    executable, argv = args[0], args[1]
    if isinstance(argv, str | bytes):  # Windows: one command line
        words = shlex.split(os.fsdecode(argv), posix=False)
        argv = [word.strip('"') for word in words]
    _check_command(argv or [executable])


def _on_kill(args) -> None:
    pid, sig = args
    if sig == _SIGUSR1 and not (pid > 0 and _is_own(pid)):
        _refuse(f'kill({pid}, SIGUSR1)')


def _serves(port: int) -> bool:
    for sock in list(_bound):
        if sock.type != socket.SOCK_STREAM or sock.fileno() < 0:
            continue
        try:
            if sock.getsockname()[1] == port:
                return True
        except OSError:  # its bind failed
            continue
    # A socket a wrapper took over (``SSLContext.wrap_socket`` detaches
    # the bound socket it wrapped) no longer shows its port above: ask
    # the OS what this process itself listens on.
    try:
        return any(
            conn.status == psutil.CONN_LISTEN and conn.laddr.port == port
            for conn in psutil.Process().net_connections(kind='tcp')
        )
    except psutil.Error:
        return False


def _on_connect(args) -> None:
    address = args[1]
    if not isinstance(address, tuple) or address[1] not in REAL_CLIENT_PORTS:
        return
    if not str(address[0]).startswith(_LOOPBACK):
        return
    if _serves(address[1]):
        return
    _refuse(f'connect to {address[0]}:{address[1]}')


def _on_bind(args) -> None:
    sock, address = args
    if isinstance(address, tuple):
        _bound.add(sock)


_HANDLERS = {
    'subprocess.Popen': _on_subprocess,
    'os.posix_spawn': lambda args: _check_command(args[1]),
    'os.exec': lambda args: _check_command(args[1]),
    'os.system': lambda args: _check_command(['sh', '-c', args[0]]),
    'os.startfile': lambda args: _refuse(f'startfile {args[0]}'),
    'webbrowser.open': lambda args: _refuse(f'open a browser at {args[0]}'),
    'os.kill': _on_kill,
    'socket.bind': _on_bind,
    'socket.connect': _on_connect,
}


def _hook(event: str, args: tuple) -> None:
    handler = _HANDLERS.get(event)
    if handler is not None:
        handler(args)


def install() -> None:
    """Guard this process for the rest of its life."""
    global _installed
    if not _installed:
        _installed = True
        sys.addaudithook(_hook)
