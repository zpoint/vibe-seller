"""A server an e2e test OWNS: started, restarted and stopped by the test.

The shared e2e server (``E2E_BASE_URL``, started once by the harness)
serves every other test in the tier — restarting it fails every other
worker's in-flight tasks (``Server restarted while task was active``,
written by the queue's startup recovery). A test that needs to restart
"its" server must therefore OWN one: a dedicated free port and a
dedicated ``VIBE_HOME``, started and stopped here.

The ownership is enforced, not documented: :func:`assert_owned_port`
refuses the shared server's port outright, so no caller — including
the helpers below — can ever stop or restart it.
"""

from contextlib import contextmanager
import os
from pathlib import Path
import random
import shutil
import socket
import subprocess
import tempfile
import time

import httpx

from app.browser.machine_lock import MachineLock
from tests.e2e import e2e_helpers, fake_ads_service
from tests.e2e.e2e_helpers import SHARED_PORT, start_sh_log_path


def shared_port() -> int:
    """The port the shared e2e server runs on.

    One definition, in ``e2e_helpers.SHARED_PORT`` — a second default
    here is how a server ends up "owning" the wrong port.
    """
    return SHARED_PORT


def assert_owned_port(port: int) -> int:
    """Refuse to touch the shared server. This is the guard."""
    if int(port) == shared_port():
        raise ValueError(
            f'port {port} is the SHARED e2e server — a test must own its '
            'server (dedicated port + dedicated VIBE_HOME) and never '
            'restart or stop the shared one'
        )
    return int(port)


def _listening(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(('127.0.0.1', port)) == 0


def agent_cli_path() -> str:
    """The ``claude`` CLI the shared server runs its agents with, or ''.

    The server spawns the CLI from ``<its VIBE_HOME>/node_modules``, else
    from ``PATH``; in CI it lives only in the shared home (install.sh
    puts it there). The test process's home IS the shared server's, so
    the product's own resolver names the right binary.
    """
    from app.ai.claude_backend_utils import (  # noqa: PLC0415 — app import
        resolve_claude_binary,  # needs the e2e home set by conftest
    )

    cli = Path(resolve_claude_binary())
    return str(cli) if cli.is_absolute() else ''


def _path_with_the_agent_cli() -> str:
    """``PATH`` with the shared server's ``claude`` CLI first on it.

    An owned server's home is a fresh temp dir with no install: observed,
    every agent on an owned server failed with "No such file or
    directory" until the shared install's CLI was put on its PATH.
    """
    rest = os.environ.get('PATH', '')
    cli = agent_cli_path()
    if not cli:  # not installed anywhere: nothing to add
        return rest
    return str(Path(cli).parent) + (os.pathsep + rest if rest else '')


#: Where the harness takes its ports: below every OS's ephemeral range
#: (Linux from 32768, macOS and Windows from 49152), so the kernel never
#: hands one to another process's ``bind(0)`` or outgoing connection.
PORT_RANGE = range(20000, 30000)

#: One lock file per claimed port. In the user's home, so that every
#: process finds the same files whatever its ``TMPDIR``. The files stay;
#: a lock on one goes with its process.
PORT_LOCKS = Path.home() / '.vibe-seller-e2e-ports'


def _claim(port: int) -> bool:
    """Make *port* this process's: False if another picker holds it or
    something already listens on it.

    The claim is a lock file, not a socket on the port: ``lsof`` lists a
    socket of any protocol under its port number, so ``start.sh`` took a
    claim made that way for a server and ``stop.sh`` would have killed
    the process holding it.
    """
    PORT_LOCKS.mkdir(exist_ok=True)
    claim = MachineLock(f'e2e-port-{port}', PORT_LOCKS)
    if not claim.try_acquire():
        return False
    try:
        with socket.socket() as probe:
            probe.bind(('0.0.0.0', port))
    except OSError:
        claim.release()
        return False
    # Never released: the OS drops the lock when this process ends.
    return True


def pick_free_port() -> int:
    """A port that stays this process's until it exits.

    The server starts seconds after the pick (``start.sh`` checks its
    dependencies first), so a port that is only free NOW can be taken by
    then. This one cannot: see :data:`PORT_RANGE` and :func:`_claim`.
    """
    first = random.randrange(len(PORT_RANGE))
    for port in [*PORT_RANGE[first:], *PORT_RANGE[:first]]:
        if _claim(port):
            return port
    raise RuntimeError(f'every port of {PORT_RANGE} is taken')


#: Every VIBE_HOME this harness creates lives under the system temp dir
#: with this prefix. The name is neutral on purpose: an agent's CWD sits
#: inside its task's workspace under the home, and a home named after
#: the scenario ("schedule-draft0") is a hint about the test a real
#: user's task would never carry — a release-run agent read exactly
#: that off its path and acted on it. Prefixed and temp-dir-scoped so
#: the stale sweep below can never touch anything else (ScratchDir
#: rule).
_HOME_PREFIX = 'vibe-seller-e2e-home-'


def _sweep_stale_homes(max_age_s: float = 24 * 3600) -> None:
    """Remove e2e homes from PREVIOUS runs (>= *max_age_s* old).

    Nothing rmtrees a home at teardown: a failed run's home is the
    post-mortem (its DB, its task workspaces), so it is kept as long
    as pytest's own tmp dirs would keep it. A SIGKILLed worker skips
    any cleanup, so homes are swept by age instead — a concurrent
    run's home is live and never a day old.
    """
    root = Path(tempfile.gettempdir())
    cutoff = time.time() - max_age_s
    try:
        entries = list(root.iterdir())
    except OSError:
        return
    for entry in entries:
        if not entry.name.startswith(_HOME_PREFIX):
            continue
        try:
            if not entry.is_dir() or entry.stat().st_mtime >= cutoff:
                continue
        except OSError:
            continue
        shutil.rmtree(entry, ignore_errors=True)


def neutral_home() -> Path:
    """A fresh VIBE_HOME dir whose name tells the agent nothing."""
    _sweep_stale_homes()
    return Path(tempfile.mkdtemp(prefix=_HOME_PREFIX))


#: For the e2e that test the sync jobs themselves: their server reads a
#: fake GitHub and fake services, so the outside sources are on even when
#: the surrounding run (CI) turns them off for every other server.
SYNC_SWITCHES_ON = {'VIBE_GITHUB_MAIN_SYNC': 'on', 'VIBE_EXTERNAL_SYNC': 'on'}

#: What a test-owned server needs to run REAL AGENTS like the shared CI
#: server does. The pytest step's environment is not the server step's:
#: CI sets ``MAX_AGENT_CONCURRENCY`` (and the sync-off / telemetry-off
#: switches) when it STARTS the shared server, so an owned server started
#: from the test step would silently run with the app's default 2 agent
#: slots — a 12-task catalog fanout would queue instead of fan out — and
#: would pull skills/knowledge from GitHub main and phone home mid-run.
#: Same choice ci.yml makes for the shared server ("the tree under test is
#: this PR, not main"); the sync e2e opt back in with SYNC_SWITCHES_ON.
#: ``AGENT_DEBUG`` as on the shared server: the agent's events (its
#: reasoning, tool calls, results) are in the uploaded server log, so a
#: failure on an owned server can be traced like one on the shared one.
#: An explicit ``env`` on the owned server still wins over this.
AGENT_SERVER_ENV = {
    'MAX_AGENT_CONCURRENCY': os.environ.get('MAX_AGENT_CONCURRENCY', '16'),
    'AGENT_DEBUG': '1',
    'VIBE_GITHUB_MAIN_SYNC': 'off',
    'VIBE_EXTERNAL_SYNC': 'off',
    'VIBE_SELLER_TELEMETRY': '0',
}

#: Every server the e2e harness owns is a test server, so it never
#: reaches the production ads service: without demo mode the ads client
#: defaults to the production URL, and the first Settings → Integrations
#: visit (the panel syncs on mount) registers a real installation there
#: and uploads the home's store names. Demo mode points ads at the local
#: stand-in instead. Enforced in :meth:`OwnServer.start` — the one
#: choke point every owned launch goes through, plain ``OwnServer``
#: included — and an explicit ``env`` still wins (the ads modules point
#: their own servers at a fake they own, which demo mode allows).
DEMO_ENV = {'VIBE_DEMO_MODE': '1'}


@contextmanager
def owned_agent_stack(
    env: dict | None = None,
    auto_answer: bool = True,
):
    """One server this MODULE owns, with every helper pointed at it.

    The whole owned-stack ritual in one place, because a test that
    touches server-global state must do ALL of it to leave the shared
    server behind, and a half-done move is worse than none:

      * a dedicated free port and a dedicated ``VIBE_HOME`` —
        :func:`neutral_home`, so its catalogs, its settings rows, its
        ``.claude`` memory dir and its agent venv are nobody else's,
        and its name carries no hint about the scenario (the agent's
        CWD sits inside it);
      * ``AGENT_SERVER_ENV`` — the shared server's agent capacity and
        its no-outside-calls switches;
      * an ads stand-in of its own: demo mode's default address is the
        one the SHARED server's stand-in listens on, which only exists
        when whoever started that server started it too. An ``env``
        naming a service still wins;
      * ``e2e_helpers.point_at_server`` — the helpers, the worker's
        provider profile and an SSE auto-answer for THIS server.

    Use it from a module-scoped fixture (``scope='module'`` runs the
    setup once PER WORKER: if xdist splits the module's tests over two
    workers, each gets its own server and its own home — which is the
    point of owning one).
    """
    home = neutral_home()
    ads = fake_ads_service.serve(port=0)
    try:
        server = OwnServer(
            port=pick_free_port(),
            home=home,
            env={
                **AGENT_SERVER_ENV,
                'VIBE_ADS_SERVICE_URL': fake_ads_service.url_of(ads),
                **(env or {}),
            },
        )
        server.start()
        try:
            with e2e_helpers.point_at_server(
                server.base_url, auto_answer=auto_answer
            ):
                yield server
        finally:
            server.stop()
    finally:
        ads.shutdown()
        ads.server_close()


#: Every server THIS process started and has not stopped, kept for the
#: session-end leak check (:func:`assert_no_owned_server_leaked`). A
#: per-process list is exactly right under xdist: each worker owns the
#: servers it started, and the worker that leaked one is the one that
#: says so. ``stop()`` takes its server off: once its port is free the
#: port is the kernel's again, and another worker's server may be
#: listening on it (and writing its own ``.pids_<port>``) by the time
#: this worker's session ends — observed, and reported as this worker's
#: leak.
_STARTED: list['OwnServer'] = []


def assert_no_owned_server_leaked() -> None:
    """Fail loudly if a server this worker started is still around.

    A server that outlives the run holds its port, keeps writing to its
    ``logs/backend_<port>.log``, and leaves ``.pids_<port>`` behind for
    the next ``./stop.sh`` — or the next test session — to act on. The
    module fixtures stop their servers today, so this is not a fix for a
    leak seen; it is the check that keeps a future fixture that forgets
    ``stop()`` from silently becoming one, since the symptom shows up
    much later and somewhere else.

    It only ever LOOKS (a connect probe and a file check): it never
    signals a process, and the shared server's port is refused by
    :func:`assert_owned_port` on the way in, so there is nothing here
    that could touch it.
    """
    leaked = []
    for server in _STARTED:
        if int(server.port) == shared_port():
            # Not ours to police, and it is SUPPOSED to outlive the
            # run: counting it would fail every session of the tier.
            continue
        holding = []
        if _listening(server.port):
            holding.append('still listening')
        if server._pidfile.exists():
            holding.append(f'{server._pidfile} still there')
        if holding:
            leaked.append(f'{server.base_url} ({", ".join(holding)})')
    if leaked:
        raise AssertionError(
            'owned e2e servers outlived the run — a module fixture '
            'started them and never stopped them: ' + '; '.join(leaked)
        )
    _STARTED.clear()


class OwnServer:
    """One test-owned server: its own port, its own home, its own pid."""

    def __init__(self, port: int, home: Path, env: dict | None = None):
        self.port = assert_owned_port(port)
        self.home = Path(home)
        self.extra_env = dict(env or {})

    @property
    def base_url(self) -> str:
        return f'http://127.0.0.1:{self.port}'

    @property
    def log(self) -> Path:
        """Where THIS server's app log will be — a fact, not a search.

        ``OwnServer`` runs ``start.sh`` itself, and ``start.sh``
        forces ``LOG_DIR`` to the repo's ``logs/`` before launching
        uvicorn — so the path is deterministic from the moment the
        port is picked, and valid BEFORE ``start()`` (the fixture
        needs it to point readers at the log the run is about to
        create). Only a non-owner of a server searches for its log
        (``e2e_helpers.server_log_candidates``).
        """
        return start_sh_log_path(self.port)

    @property
    def pid(self) -> int:
        """The running server's process id (its agents are descendants)."""
        return int(self._pidfile.read_text(encoding='utf-8').split()[0])

    @property
    def _pidfile(self) -> Path:
        return Path(f'.pids_{self.port}')

    def _stop_own(self) -> None:
        """SIGTERM this server (and its uvicorn child) — nobody else's."""
        pidfile = self._pidfile
        if not pidfile.exists():
            return
        pid = int(pidfile.read_text(encoding='utf-8').strip() or 0)
        if pid:
            kids = subprocess.run(
                ['pgrep', '-P', str(pid)],
                capture_output=True,
                text=True,
                encoding='utf-8',
            ).stdout.split()
            try:
                os.kill(pid, 15)
            except ProcessLookupError:
                pid = 0  # a pid file from a killed session: already exited
            for kid in kids:
                try:
                    os.kill(int(kid), 15)
                except (ProcessLookupError, ValueError):
                    pass
            for _ in range(150 if pid else 0):
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.2)
        pidfile.unlink(missing_ok=True)
        # Stopped means the PORT is free: the pid file holds `uv run`,
        # whose uvicorn child still listens through its shutdown, and
        # start.sh refuses a port something listens on (observed: a
        # restart with no frontend build in between found it busy).
        deadline = time.time() + 30
        while _listening(self.port):
            if time.time() > deadline:
                raise AssertionError(
                    f'port {self.port} still listened on 30s after stopping '
                    'this server'
                )
            time.sleep(0.2)

    def start(self, env: dict | None = None) -> None:
        """(Re)start this server with its home and any env additions."""
        assert_owned_port(self.port)
        self._stop_own()
        self.home.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(
            ['./start.sh', str(self.port)],
            env={
                **os.environ,
                'VIBE_HOME': str(self.home),
                # A server the e2e harness owns is a test server: demo
                # mode keeps ads off the production service (see
                # DEMO_ENV). Placed before the merges so an explicit
                # env still wins.
                **DEMO_ENV,
                **self.extra_env,
                **(env or {}),
                # Rebuilding would empty the frontend the shared server
                # serves from this same checkout (observed: a UI test's
                # page load got 404 during a restart here).
                'VIBE_SKIP_FRONTEND_BUILD': '1',
                'PATH': _path_with_the_agent_cli(),
            },
            check=False,
            capture_output=True,
            text=True,
            encoding='utf-8',
        )
        if done.returncode != 0:
            raise AssertionError(
                f'start.sh {self.port} failed ({done.returncode}):\n'
                f'{(done.stdout or "")[-1500:]}{(done.stderr or "")[-1500:]}'
            )
        self.wait_health()
        # Booked as soon as it is up: the session-end check reports the
        # servers this worker started, whether or not their fixture got
        # as far as calling stop().
        if self not in _STARTED:
            _STARTED.append(self)

    def wait_health(self, timeout: float = 60) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if (
                    httpx.get(
                        f'{self.base_url}/api/health', timeout=2
                    ).status_code
                    == 200
                ):
                    return
            except httpx.HTTPError:
                pass
            time.sleep(1)
        raise AssertionError(
            f'server on {self.base_url} (VIBE_HOME={self.home}) did not come up'
        )

    def stop(self) -> None:
        """Stop this server — only ever its own pid file."""
        assert_owned_port(self.port)
        self._stop_own()
        # Reached only with the port verified free (``_stop_own`` raises
        # otherwise): nothing on it is this server any more.
        if self in _STARTED:
            _STARTED.remove(self)
