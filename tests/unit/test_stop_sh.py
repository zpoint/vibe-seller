"""What ``stop.sh`` kills, and what it must leave running.

The invariant --scoped pins (stop.sh <port> --scoped, for test/demo
servers on shared machines):

* S1 — selection is LISTEN-state + command-line based: only this
  project's ``uvicorn app.main:app`` listening on the port is a stop
  target. A process with merely a *client* connection to the port (a
  local proxy relaying to it is the real-world case) and any foreign
  listener are out of bounds;
* S2 — the selected server's own descendants are reaped from a
  pre-stop snapshot, and an unrelated process (even one that looks
  like a vibe-seller task agent) is never signalled;
* D1 — the default (non-scoped) path kills everything with a socket on
  the port, the server's process tree, browsers running its profiles,
  and runs the agent reap. It spares a proxy and the user's own browser
  (recognised by executable) unless they are the server's own, and a
  stranger a stale PID file names.

Every run goes through ``tests/signal_guard.sh``, so the script's
machine-wide reap sees only this run's processes.
"""

import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid

import pytest

from tests.signal_guard import GUARD_SH

REPO = Path(__file__).resolve().parents[2]
STOP_SH = REPO / 'stop.sh'
STOP_LIB = REPO / 'scripts' / 'stop_lib.sh'

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _own_marker(monkeypatch):
    """The reap these tests run is machine-wide: give each test its own
    ownership marker, or it takes the look-alikes another xdist worker
    of this run is using."""
    monkeypatch.setenv('VIBE_TEST_RUN', uuid.uuid4().hex)


# The agent pattern reap_agents scans for machine-wide (kept in sync
# with stop.sh).
AGENT_PATTERN = 'output-format stream-json --input-format stream-json'


def _free_port() -> int:
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _child_env() -> dict:
    """No proxy for loopback traffic: a local proxy (ClashX) relaying
    to our port would hold a socket on it — the very thing S1 exists
    to protect."""
    env = dict(os.environ)
    for key in ('http_proxy', 'HTTP_PROXY', 'https_proxy', 'HTTPS_PROXY'):
        env.pop(key, None)
    env['no_proxy'] = '127.0.0.1,localhost'
    env['NO_PROXY'] = '127.0.0.1,localhost'
    # A narrow terminal (xdist workers export COLUMNS too): ``ps`` cuts
    # command lines to it unless told not to, hiding a profile path.
    env['COLUMNS'] = '80'
    return env


def _faked_argv0_env() -> dict:
    """``_child_env`` plus where the interpreter's stdlib lives.

    The children below run with argv0 replaced by a server-shaped
    command line, which is what ``stop.sh`` must recognise. A
    relocatable CPython (uv's, on Linux) finds its own stdlib from
    argv0, so with argv0 faked it cannot start at all — measured: exit 1
    with the inherited env, exit 0 with ``PYTHONHOME`` set to
    ``sys.base_prefix``. The children import only the stdlib, so naming
    the base installation is all they need, on any interpreter.
    """
    return {**_child_env(), 'PYTHONHOME': sys.base_prefix}


def _fake_server_script(dir_: Path) -> Path:
    script = dir_ / 'fake_server.py'
    script.write_text(
        'import socket, subprocess, sys, time\n'
        'port = int(sys.argv[1])\n'
        'child_file = sys.argv[2]\n'
        # argv0 is faked, so sys.executable is unreliable in here (empty
        # on Linux) — the parent hands over the real interpreter.
        'python = sys.argv[3]\n'
        'srv = socket.socket()\n'
        'srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n'
        "srv.bind(('127.0.0.1', port))\n"
        "child = subprocess.Popen([python, '-c',\n"
        "                          'import time; time.sleep(300)'])\n"
        "open(child_file, 'w').write(str(child.pid))\n"
        # Listening is what the test waits for, so it comes last: the
        # pid file is whole by then.
        'srv.listen(8)\n'
        'time.sleep(300)\n',
        encoding='utf-8',
    )
    return script


def _spawn_uvicorn(script: Path, port: int, child_file: Path):
    """The project's server command line (argv0 faked) — what
    ``is_project_uvicorn`` matches on."""
    return subprocess.Popen(
        [
            'uvicorn app.main:app',
            str(script),
            str(port),
            str(child_file),
            sys.executable,
        ],
        executable=sys.executable,
        env=_faked_argv0_env(),
    )


def _spawn_sleeping_uvicorn():
    """Looks like the server but listens on nothing (PID-file path)."""
    return subprocess.Popen(
        ['uvicorn app.main:app', '-c', 'import time; time.sleep(300)'],
        executable=sys.executable,
        env=_faked_argv0_env(),
    )


def _spawn_client(port: int):
    # Keep the socket referenced — an unreferenced one is closed by
    # CPython the moment create_connection returns, and there would be
    # no client connection left to protect.
    return subprocess.Popen(
        [
            sys.executable,
            '-c',
            'import socket, time\n'
            f"sock = socket.create_connection(('127.0.0.1', {port}))\n"
            'time.sleep(300)\n',
        ],
        env=_child_env(),
    )


def _spawn_foreign_listener(port: int):
    return subprocess.Popen(
        [
            sys.executable,
            '-m',
            'http.server',
            str(port),
            '--bind',
            '127.0.0.1',
        ],
        env=_child_env(),
    )


def _spawn_agent_decoy():
    """Command line identical to a vibe-seller task agent — the thing
    reap_agents machine-reaps. Must survive every scoped stop."""
    return subprocess.Popen(
        ['claude -p ' + AGENT_PATTERN, '-c', 'import time; time.sleep(300)'],
        executable=sys.executable,
        env=_faked_argv0_env(),
    )


def _wait_port_listening(port: int, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            socket.create_connection(('127.0.0.1', port), 0.2).close()
            return
        except OSError:
            time.sleep(0.05)
    raise AssertionError(f'nothing listening on {port}')


def _wait_dead(procs, timeout: float = 8.0) -> None:
    deadline = time.time() + timeout
    for proc in procs:
        while proc.poll() is None and time.time() < deadline:
            time.sleep(0.05)
        assert proc.poll() is not None, f'{proc.args} survived'


def _kill(*procs) -> None:
    for proc in procs:
        if proc is None or proc.poll() is not None:
            continue
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)


class _Scene:
    """Throwaway processes for one test, all killed on exit."""

    def __init__(self):
        self.procs = []

    def add(self, proc):
        # Reap promptly in the background: a dead fake that stays a
        # zombie of the test process still answers `kill -0`, which
        # would make stop_pid_graceful burn its full SIGTERM wait.
        # Real servers are orphaned and reaped by launchd/init, so
        # this models reality rather than papering over a bug.
        threading.Thread(target=proc.wait, daemon=True).start()
        self.procs.append(proc)
        return proc

    def close(self):
        _kill(*self.procs)


def _run_stop(*args, timeout=90):
    env = _child_env()
    # Never run the real script unguarded (e.g. under --noconftest).
    assert env.get('BASH_ENV') == str(GUARD_SH), 'signal guard not installed'
    return subprocess.run(
        ['bash', str(STOP_SH), *[str(a) for a in args]],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding='utf-8',
    )


def test_scoped_stops_server_and_its_children_only(tmp_path):
    scene = _Scene()
    try:
        port = _free_port()
        child_file = tmp_path / 'child.pid'
        server = scene.add(
            _spawn_uvicorn(_fake_server_script(tmp_path), port, child_file)
        )
        _wait_port_listening(port)
        client = scene.add(_spawn_client(port))
        decoy = scene.add(_spawn_agent_decoy())
        time.sleep(0.2)
        assert client.poll() is None and decoy.poll() is None

        result = _run_stop(port, '--scoped')
        assert result.returncode == 0, result.stderr

        child_pid = int(child_file.read_text(encoding='utf-8'))
        _wait_dead([server])
        deadline = time.time() + 8
        while _pid_alive(child_pid) and time.time() < deadline:
            time.sleep(0.05)
        assert not _pid_alive(child_pid), 'server child was not reaped'
        # Nothing outside the server tree may be touched.
        assert client.poll() is None, 'client of the port was killed'
        assert decoy.poll() is None, 'unrelated agent-like proc killed'
    finally:
        scene.close()


def test_scoped_leaves_foreign_listener_and_client_alone():
    scene = _Scene()
    try:
        port = _free_port()
        listener = scene.add(_spawn_foreign_listener(port))
        _wait_port_listening(port)
        client = scene.add(_spawn_client(port))
        time.sleep(0.2)

        result = _run_stop(port, '--scoped')
        assert result.returncode == 0, result.stderr

        assert listener.poll() is None, 'foreign listener was killed'
        assert client.poll() is None, 'client of the port was killed'
    finally:
        scene.close()


def test_scoped_selection_picks_only_project_uvicorn(tmp_path):
    scene = _Scene()
    port_file = _free_port()
    pid_file = REPO / f'.pids_{port_file}'
    try:
        # A listener that is not this project's uvicorn is not selected.
        port_foreign = _free_port()
        scene.add(_spawn_foreign_listener(port_foreign))
        _wait_port_listening(port_foreign)
        scene.add(_spawn_client(port_foreign))
        assert _select(port_foreign) == ''

        # Our server listening on a port IS selected.
        port = _free_port()
        child_file = tmp_path / 'child.pid'
        server = scene.add(
            _spawn_uvicorn(_fake_server_script(tmp_path), port, child_file)
        )
        _wait_port_listening(port)
        assert _select(port) == str(server.pid)

        # A .pids file entry counts only when the command line still
        # matches (a reused PID must never be signalled)...
        plain = scene.add(_spawn_agent_decoy())
        pid_file.write_text(f'{plain.pid}\n', encoding='utf-8')
        assert _select(port_file) == ''

        # ...and a sleeping server-shaped PID from the file is picked.
        sleeping = scene.add(_spawn_sleeping_uvicorn())
        pid_file.write_text(f'{sleeping.pid}\n', encoding='utf-8')
        assert _select(port_file) == str(sleeping.pid)
    finally:
        pid_file.unlink(missing_ok=True)
        scene.close()


def _stand_in(dir_: Path, name: str, *args: str, code: str = ''):
    """(argv, env) for a process whose real executable is *name*: a copy
    of the interpreter, sleeping."""
    exe = dir_ / name
    if not exe.exists():
        shutil.copy(os.path.realpath(sys.executable), exe)
    env = _faked_argv0_env()
    env['LD_LIBRARY_PATH'] = str(Path(sys.base_prefix) / 'lib')
    return [str(exe), '-c', code or 'import time; time.sleep(300)', *args], env


def _connected(scene, dir_: Path, name: str, port: int):
    """A process called *name* holding a connection to the port."""
    argv, env = _stand_in(
        dir_,
        name,
        code='import socket, time\n'
        f"sock = socket.create_connection(('127.0.0.1', {port}))\n"
        'time.sleep(300)\n',
    )
    return scene.add(subprocess.Popen(argv, env=env))


def _server_with_children(dir_: Path, port: int, home: Path):
    """The server, with a forked child, a detached browser it spawned
    and a child that is merely NAMED like a proxy. Returns the server
    and the file listing those three PIDs."""
    sleeper = [sys.executable, '-c', 'import time; time.sleep(300)']
    spawns = [
        (sleeper, None, False),
        (*_stand_in(dir_, 'chrome'), True),
        (*_stand_in(dir_, 'mihomo'), False),
    ]
    pids_file = dir_ / 'children.pids'
    script = dir_ / 'server.py'
    script.write_text(
        'import socket, subprocess, time\n'
        'srv = socket.socket()\n'
        'srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n'
        f"srv.bind(('127.0.0.1', {port}))\n"
        'pids = [subprocess.Popen(a, env=e, start_new_session=d).pid\n'
        f'        for a, e, d in {spawns!r}]\n'
        f"open({str(pids_file)!r}, 'w').write(' '.join(map(str, pids)))\n"
        'srv.listen(8)\n'
        'time.sleep(300)\n',
        encoding='utf-8',
    )
    env = _faked_argv0_env()
    env['VIBE_HOME'] = str(home)
    server = subprocess.Popen(
        ['uvicorn app.main:app', str(script)],
        executable=sys.executable,
        env=env,
    )
    return server, pids_file


def _orphan_browser(dir_: Path, profile: Path) -> int:
    """A browser on *profile* whose launcher has exited."""
    argv, env = _stand_in(dir_, 'chrome', f'--user-data-dir={profile}')
    launcher = (
        'import subprocess\n'
        f'p = subprocess.Popen({argv!r}, env={env!r},\n'
        '    start_new_session=True, stdout=subprocess.DEVNULL,\n'
        '    stderr=subprocess.DEVNULL)\n'
        'print(p.pid)\n'
    )
    done = subprocess.run(
        [sys.executable, '-c', launcher],
        env=_child_env(),
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
        encoding='utf-8',
    )
    return int(done.stdout)


def _wait_pids_dead(pids: dict, timeout: float = 8.0) -> None:
    deadline = time.time() + timeout
    for name, pid in pids.items():
        while _pid_alive(pid) and time.time() < deadline:
            time.sleep(0.05)
        assert not _pid_alive(pid), f'{name} ({pid}) survived'


def test_default_path_kills_broadly_and_spares_proxy_and_browser(
    tmp_path, monkeypatch
):
    monkeypatch.setenv('VIBE_STOP_KEEP', 'acme-v*')
    scene = _Scene()
    port = _free_port()
    home = tmp_path / 'home'
    strays = []
    try:
        server, pids_file = _server_with_children(tmp_path, port, home)
        scene.add(server)
        _wait_port_listening(port)
        children = [
            int(p) for p in pids_file.read_text(encoding='utf-8').split()
        ]
        ours = _orphan_browser(tmp_path, home / 'browser_profiles' / 'acme')
        theirs = _orphan_browser(tmp_path, tmp_path / 'their-profile')
        strays = [*children, ours, theirs]
        client = scene.add(_spawn_client(port))
        proxy = _connected(scene, tmp_path, 'mihomo', port)
        browser = _connected(scene, tmp_path, 'firefox', port)
        extra = _connected(scene, tmp_path, 'acme-vpn', port)
        decoy = scene.add(_spawn_agent_decoy())
        time.sleep(0.5)
        kept = [proxy, browser, extra]
        assert all(p.poll() is None for p in [client, decoy, *kept])
        assert all(_pid_alive(p) for p in strays)

        result = _run_stop(port)
        assert result.returncode == 0, result.stderr

        _wait_dead([server, client, decoy])
        forked, detached, proxy_named = children
        _wait_pids_dead({
            'forked child': forked,
            'detached browser': detached,
            'own child named like a proxy': proxy_named,
            'orphan browser on our profile': ours,
        })
        assert all(p.poll() is None for p in kept), result.stderr
        assert _pid_alive(theirs), 'a browser on another profile was killed'
    finally:
        for pid in strays:
            if _pid_alive(pid):
                os.kill(pid, 9)
        scene.close()


def test_default_path_ignores_a_stale_pid_file():
    scene = _Scene()
    port = _free_port()
    pid_file = REPO / f'.pids_{port}'
    try:
        # A PID file left behind, its PID since reused by a stranger.
        stranger = scene.add(
            subprocess.Popen(
                [sys.executable, '-c', 'import time; time.sleep(300)'],
                env=_child_env(),
            )
        )
        recorded = scene.add(_spawn_sleeping_uvicorn())
        pid_file.write_text(f'{stranger.pid}\n', encoding='utf-8')

        result = _run_stop(port)
        assert result.returncode == 0, result.stderr
        assert stranger.poll() is None, 'stale PID file killed a stranger'
        assert not pid_file.exists()

        # A recorded server that no longer listens is still stopped.
        pid_file.write_text(f'{recorded.pid}\n', encoding='utf-8')
        result = _run_stop(port)
        assert result.returncode == 0, result.stderr
        _wait_dead([recorded])
    finally:
        pid_file.unlink(missing_ok=True)
        scene.close()


def _select(port: int) -> str:
    """Call the factored selection exactly as stop.sh --scoped does."""
    out = subprocess.run(
        [
            'bash',
            '-c',
            f'. "{STOP_LIB}"; scoped_server_pids_for_port {port}',
        ],
        capture_output=True,
        text=True,
        timeout=30,
        encoding='utf-8',
    )
    return out.stdout.strip()


def _pid_alive(pid: int) -> bool:
    """True when PID is a live process. A zombie (dead, not yet
    reaped) counts as dead — the kernel keeps its PID until the
    reaper collects it, so a naive kill -0 would lie."""
    out = subprocess.run(
        ['ps', '-o', 'state=', '-p', str(pid)],
        capture_output=True,
        text=True,
        timeout=10,
        encoding='utf-8',
    ).stdout.strip()
    return bool(out) and not out.startswith('Z')


def _spawn_home_leftover(home: str, task_id: str, setup: str = ''):
    """A detached leftover of an instance: its own session (escapes
    the group, like the incident's nohup/ssh -f children) carrying its
    instance's VIBE_HOME and a task marker. A Python child, not
    ``sleep``: macOS hides the environment of Apple's own binaries."""
    return subprocess.Popen(
        [sys.executable, '-c', f'{setup}import time; time.sleep(300)'],
        env={**_child_env(), 'VIBE_HOME': home, 'VIBE_TASK_ID': task_id},
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def test_scoped_reaps_its_own_homes_leftovers_only(tmp_path):
    """The Mac addendum: a detached browser-use daemon / agent leftover
    carrying this instance's VIBE_HOME survives the server stop on the
    tree snapshot alone — --scoped must reap it by environment, and
    never another instance's."""
    scene = _Scene()
    try:
        port = _free_port()
        home_a = tmp_path / 'home-a'
        home_b = tmp_path / 'home-b'
        home_a.mkdir()
        home_b.mkdir()
        child_file = tmp_path / 'child.pid'
        env = _faked_argv0_env()
        env['VIBE_HOME'] = str(home_a)
        server = scene.add(
            subprocess.Popen(
                [
                    'uvicorn app.main:app',
                    str(_fake_server_script(tmp_path)),
                    str(port),
                    str(child_file),
                    sys.executable,
                ],
                executable=sys.executable,
                env=env,
            )
        )
        _wait_port_listening(port)

        mine = scene.add(_spawn_home_leftover(str(home_a), 'task-a-123'))
        other = scene.add(_spawn_home_leftover(str(home_b), 'task-b-456'))
        time.sleep(0.3)
        assert _pid_alive(mine.pid) and _pid_alive(other.pid)

        result = _run_stop(port, '--scoped')
        assert result.returncode == 0, result.stderr

        _wait_dead([server])
        deadline = time.time() + 10
        while _pid_alive(mine.pid) and time.time() < deadline:
            time.sleep(0.05)
        assert not _pid_alive(mine.pid), (
            'a leftover of THIS home survived the scoped stop'
        )
        assert _pid_alive(other.pid), (
            "another instance's leftover was reaped by this stop"
        )
    finally:
        scene.close()


def test_scoped_kills_a_leftover_that_ignores_sigterm(tmp_path):
    """The reap escalates to SIGKILL on every platform."""
    scene = _Scene()
    try:
        port = _free_port()
        home = tmp_path / 'home'
        home.mkdir()
        env = _faked_argv0_env()
        env['VIBE_HOME'] = str(home)
        server = scene.add(
            subprocess.Popen(
                [
                    'uvicorn app.main:app',
                    str(_fake_server_script(tmp_path)),
                    str(port),
                    str(tmp_path / 'child.pid'),
                    sys.executable,
                ],
                executable=sys.executable,
                env=env,
            )
        )
        _wait_port_listening(port)
        ready = tmp_path / 'ignoring'
        stubborn = scene.add(
            _spawn_home_leftover(
                str(home),
                'task-c-789',
                setup=(
                    'import signal; '
                    'signal.signal(signal.SIGTERM, signal.SIG_IGN); '
                    f'open({str(ready)!r}, "w").close(); '
                ),
            )
        )
        deadline = time.time() + 10
        while not ready.exists() and time.time() < deadline:
            time.sleep(0.05)
        assert ready.exists()

        result = _run_stop(port, '--scoped')
        assert result.returncode == 0, result.stderr

        _wait_dead([server, stubborn])
    finally:
        scene.close()
