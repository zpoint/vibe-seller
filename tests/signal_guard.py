"""A test run may signal only the processes it created.

The suite drives real stop scripts and reapers. One that selected too
widely killed the developer's proxy: ``lsof`` matched a test's random
port against the proxy's outgoing connections. So the rule is enforced
here, not left to each test: an audit hook on ``os.kill`` /
``os.killpg`` (which psutil, ``subprocess`` and asyncio go through) in
the pytest process, and ``kill`` / ``pgrep`` / ``pkill`` in every bash
script it starts
(``signal_guard.sh``). A refused signal fails the test that sent it.

A process is the run's when it descends from the sender or carries the
run's marker. ``subprocess`` adds the marker to any environment a test
builds, so a daemon that detaches from such a child stays owned.

A net, not a sandbox. NOT covered: ``sh`` / ``zsh`` scripts, other child
processes (a Python subprocess included), ``command kill`` / ``xargs
kill``, a child given an environment without ``BASH_ENV``, ``--e2e``
runs and Windows. On a developer's machine the protection that matters is
the scripts' own selection (``stop.sh`` spares proxies and browsers).
"""

import atexit
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

import psutil

GUARD_SH = Path(__file__).with_name('signal_guard.sh')

_popen_init = subprocess.Popen.__init__


def _owns(pid: int) -> bool:
    try:
        proc = psutil.Process(pid)
        if pid == os.getpid() or any(
            p.pid == os.getpid() for p in proc.parents()
        ):
            return True
        return proc.environ().get('VIBE_TEST_RUN') == os.environ.get(
            'VIBE_TEST_RUN'
        )
    except psutil.NoSuchProcess:
        return True  # nothing to protect: let the call report it
    except (psutil.Error, OSError):
        return False


def _group(pgid: int) -> list[int]:
    members = []
    for pid in psutil.pids():
        try:
            if os.getpgid(pid) == pgid:
                members.append(pid)
        except OSError:
            continue
    return members


def _refuse(what: str) -> None:
    with open(os.environ['VIBE_TEST_SIGNAL_LOG'], 'a', encoding='utf-8') as f:
        f.write(what + '\n')
    raise PermissionError(f'test signalled a process it did not create: {what}')


def _on_signal(event: str, args: tuple) -> None:
    if event == 'os.kill':
        pid, sig = args
        if sig == 0:
            return
        if pid in (0, -1):
            _refuse(f'kill({pid}, {sig})')
        targets = [pid] if pid > 0 else _group(-pid)
    elif event == 'os.killpg':
        pid, sig = args
        if sig == 0:
            return
        targets = _group(pid)
    else:
        return
    if not all(_owns(p) for p in targets):
        _refuse(f'{event}({pid}, {sig})')


def _marked_popen_init(self, *args, **kwargs):
    if kwargs.get('env') is not None:
        marker = os.environ.get('VIBE_TEST_RUN', '')
        kwargs['env'] = {'VIBE_TEST_RUN': marker, **kwargs['env']}
    _popen_init(self, *args, **kwargs)


def install() -> None:
    """Guard this process and everything it starts. POSIX only."""
    # Once per process: conftest is imported under two module names.
    if os.name == 'nt' or os.environ.get('VIBE_TEST_PID') == str(os.getpid()):
        return
    # An xdist worker inherits the run's marker, but logs its own
    # refusals: a shared log would fail whichever tests ran alongside.
    os.environ.setdefault('VIBE_TEST_RUN', uuid.uuid4().hex)
    fd, log = tempfile.mkstemp(prefix='vibe-seller-test-signals-')
    os.close(fd)
    os.environ['VIBE_TEST_SIGNAL_LOG'] = log
    atexit.register(Path(log).unlink, missing_ok=True)
    os.environ['VIBE_TEST_PID'] = str(os.getpid())
    subprocess.Popen.__init__ = _marked_popen_init
    os.environ['BASH_ENV'] = str(GUARD_SH)
    sys.addaudithook(_on_signal)


def refused() -> list[str]:
    log = os.environ.get('VIBE_TEST_SIGNAL_LOG')
    if not log:
        return []
    # Not ``Path``: a test may have patched ``os.name`` to ``nt``, and a
    # fixture teardown runs before that patch is undone.
    with open(log, encoding='utf-8') as f:
        return f.read().splitlines()
