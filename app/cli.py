"""CLI entry point for vibe-seller.

Registered as ``vibe-seller`` via pyproject.toml [project.scripts].
The wheel ships everything needed (skills, knowledge, built frontend),
so `pip install vibe-seller` followed by `vibe-seller start` is enough
for end users — no clone, no start.sh.

`vibe-seller start` daemonizes by default (PID + log under
~/.vibe-seller/), so closing the terminal doesn't kill the server.
Use `--foreground` to keep uvicorn in the current process (dev only).
For contributors working from a clone, start.sh adds frontend build,
PID-file daemonization, and stop/restart helpers; the CLI's
daemonization is the equivalent for the wheel-installed path.
"""

import argparse
import asyncio
from contextlib import suppress
from importlib.metadata import PackageNotFoundError, version as _pkg_version
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

from packaging.version import Version

from app import (
    claude_cli_install,
    login_autostart,
    server_env,
    upstream,
    uv_tool,
    windows_update,
)
from app.platform import (
    collect_agent_descendants,
    find_pid_listening_on_port,
    is_process_alive,
    kill_process,
    reap_task_agents,
)
from app.release_channel import (
    best_upgrade,
    channel_of,
    is_newer,
    offered_versions,
)
from app.server_pid import read_server_pid


def _resolve_version() -> str:
    """Read the installed package version from wheel metadata.

    setuptools-scm bakes this in at build time (derived from the
    `v*` git tag). The PackageNotFoundError branch covers running
    cli.py straight out of a clone without `pip install -e .`.
    """
    try:
        return _pkg_version('vibe-seller')
    except PackageNotFoundError:
        return '0.0.0+dev'


# Resolve VIBE_HOME the same way app.config does, but without
# pulling in the rest of the app module on startup (the CLI must
# load fast and not import anything that opens a DB connection).
def _vibe_home() -> Path:
    return Path(
        os.environ.get('VIBE_HOME') or str(Path.home() / '.vibe-seller')
    )


def _pid_dir() -> Path:
    p = _vibe_home() / 'pids'
    p.mkdir(parents=True, exist_ok=True)
    return p


def _log_dir() -> Path:
    p = _vibe_home() / 'logs'
    p.mkdir(parents=True, exist_ok=True)
    return p


def _pid_file_for(port: int) -> Path:
    return _pid_dir() / f'backend_{port}.pid'


def _log_file_for(port: int) -> Path:
    return _log_dir() / f'backend_{port}.log'


def _pid_alive(pid: int) -> bool:
    # psutil.pid_exists — cross-platform (os.kill(pid, 0) raises
    # WinError 87 on Windows, where signal 0 is not a valid argument).
    return is_process_alive(pid)


def _read_pid(port: int) -> int | None:
    """The running server's PID — app/server_pid.py says when it is."""
    return read_server_pid(_pid_file_for(port), _pid_alive)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='vibe-seller',
        description=(
            'Vibe Seller command-line entry. Run a subcommand to do '
            'something — bare `vibe-seller` prints this help.'
        ),
    )
    parser.add_argument(
        '--version',
        '-V',
        action='version',
        version=f'vibe-seller {_resolve_version()}',
    )
    subs = parser.add_subparsers(dest='command', metavar='<command>')
    subs.required = True

    # start ----------------------------------------------------------
    start = subs.add_parser(
        'start',
        help=(
            'Start the server in the background. Closes-terminal-safe; '
            'use `vibe-seller stop` to terminate.'
        ),
    )
    start.add_argument(
        '--port',
        type=int,
        default=7777,
        help='Port to listen on (default: 7777).',
    )
    start.add_argument(
        '--host',
        default='0.0.0.0',
        help='Host interface to bind (default: 0.0.0.0).',
    )
    start.add_argument(
        '-f',
        '--foreground',
        action='store_true',
        help=(
            'Run in the foreground (Ctrl+C to stop). Implied by '
            '--dev. Use when you want to watch logs directly.'
        ),
    )
    start.add_argument(
        '--dev',
        action='store_true',
        help=(
            'Dev mode: foreground + uvicorn auto-reload on code '
            'changes. Only meaningful from a clone where source files '
            'exist.'
        ),
    )

    # stop -----------------------------------------------------------
    stop = subs.add_parser(
        'stop',
        help='Stop a backgrounded server started with `vibe-seller start`.',
    )
    stop.add_argument(
        '--port',
        type=int,
        default=7777,
        help='Port the server is running on (default: 7777).',
    )

    # upgrade --------------------------------------------------------
    up = subs.add_parser(
        'upgrade',
        help=(
            'Upgrade vibe-seller in place (needs uv, as install.sh sets '
            'up). Everything the new version needs is prepared first — '
            'the package, its Chromium and its Claude Code CLI — while '
            'the installed version is left alone; only when all three '
            'are ready is the install switched over.'
        ),
    )
    up.add_argument(
        '--test-pypi',
        action='store_true',
        help=(
            'Upgrade to a release candidate on TestPyPI instead of the '
            'latest PyPI release. Requires --version. Mirrors '
            '`install.sh --test-pypi`.'
        ),
    )
    up.add_argument(
        '--version',
        dest='target_version',
        default=None,
        help=(
            'Install EXACTLY this version (required with --test-pypi, '
            'and what the in-app update passes so the release the check '
            'approved is the release installed — see app/uv_tool.py.',
        ),
    )
    up.add_argument(
        '--prepared',
        action='store_true',
        help=(
            'Only switch to --version, from what the in-app update check '
            'already prepared; reads nothing from the network, and fails '
            'without changing anything when something is not prepared.'
        ),
    )
    channel = up.add_mutually_exclusive_group()
    channel.add_argument(
        '--nightly',
        action='store_true',
        help=(
            'Switch to (or stay on) the nightly channel: the newest '
            'nightly or stable build, whichever is higher. A nightly '
            'install already upgrades this way without the flag.'
        ),
    )
    channel.add_argument(
        '--stable',
        action='store_true',
        help='Leave the nightly channel: reinstall the latest stable release.',
    )

    # install-browser ------------------------------------------------
    subs.add_parser(
        'install-browser',
        help=(
            'Install the Chromium this version drives for Chrome stores, '
            'from the faster of the official CDN and a China mirror. The '
            'server also does this by itself at startup.'
        ),
    )

    # prepare-claude-cli ---------------------------------------------
    prep = subs.add_parser(
        'prepare-claude-cli',
        help=(
            "Install this version's Claude Code CLI into a staging "
            'directory (used by upgrades, before they switch anything).'
        ),
    )
    prep.add_argument('--into', required=True, help='The staging directory.')

    # reset-auth -----------------------------------------------------
    # Declared so it shows up in `vibe-seller --help`. The command is
    # intercepted in main() before argparse runs, because it brings its
    # own parser (see app/auth_reset.py).
    subs.add_parser(
        'reset-auth',
        help=(
            'Recover a locked-out install: reset the admin password, or '
            'turn the login screen off. Works while the server is up.'
        ),
        add_help=False,
    )
    login_autostart.add_subparser(subs)
    return parser


def _daemon_detach_kwargs() -> dict:
    """How the daemon's Popen leaves the launcher's session behind.

    POSIX: a new session with no controlling terminal, so closing the
    terminal can't take it down. Windows: ``start_new_session`` is
    POSIX-only and silently IGNORED, so the daemon used to stay on the
    launcher's console, where a console-wide event (Ctrl+C, Ctrl+Break,
    closing the terminal) kills every process silently — no traceback,
    no WER entry. ``CREATE_NO_WINDOW`` gives it a hidden console of its
    own (not DETACHED_PROCESS: the daemon's console-app children —
    agents, browser-use daemons, PowerShell helpers — inherit that
    console instead of each popping a visible window), and
    ``CREATE_NEW_PROCESS_GROUP`` makes it a group root no event aimed
    at the launcher's console or group can reach.
    """
    if sys.platform == 'win32':
        flags = (
            windows_update.CREATE_NEW_PROCESS_GROUP
            | windows_update.CREATE_NO_WINDOW
        )
        return {'creationflags': flags}
    return {'start_new_session': True}


def _cmd_start(args: argparse.Namespace) -> int:
    host: str = args.host
    port: int = args.port

    server_env.export_port(port)

    # Foreground path — for dev / log-watching. uvicorn auto-reload
    # also requires the main thread, so --dev implies --foreground.
    # `import uvicorn` is lazy on purpose: `vibe-seller stop` and
    # `vibe-seller upgrade` shouldn't drag uvicorn (and FastAPI, and
    # the rest of the app graph) onto the import path.
    if args.foreground or args.dev:
        import uvicorn  # noqa: PLC0415

        uvicorn.run('app.main:app', host=host, port=port, reload=args.dev)
        return 0

    # Background daemon path -----------------------------------------
    existing = _read_pid(port)
    if existing is not None:
        print(
            f'vibe-seller already running on port {port} (PID {existing}).',
            file=sys.stderr,
        )
        print(
            f'Run `vibe-seller stop --port {port}` to stop it first.',
            file=sys.stderr,
        )
        return 1

    log_path = _log_file_for(port)
    pid_path = _pid_file_for(port)
    # Run uvicorn from VIBE_HOME so a stray `app/` directory in the
    # caller's CWD (e.g. someone running `vibe-seller start` from
    # inside a vibe-seller checkout) can't shadow the installed
    # wheel's `app` package. Python prepends CWD to sys.path on
    # import; without this Popen `cwd=` argument the wheel-installed
    # daemon ends up importing the source tree instead of itself.
    daemon_cwd = _vibe_home()

    env = server_env.daemon_env()

    # Open the log under `with` so ruff is happy; the OS dups the fd
    # into the Popen child, so closing the parent handle right after
    # spawn is fine — the child keeps writing through its own fd.
    with open(log_path, 'ab') as log_fp:
        proc = subprocess.Popen(
            [
                sys.executable,
                '-m',
                'uvicorn',
                'app.main:app',
                '--host',
                host,
                '--port',
                str(port),
            ],
            cwd=str(daemon_cwd),
            stdout=log_fp,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=env,
            **_daemon_detach_kwargs(),
        )

    # Give uvicorn ~2s to boot or fail fast so we can report
    # something useful instead of "started" + immediate crash.
    time.sleep(2)
    if proc.poll() is not None:
        with suppress(OSError):
            pid_path.unlink(missing_ok=True)
        print(
            f'vibe-seller failed to start (exit {proc.returncode}). '
            f'Last lines of {log_path}:',
            file=sys.stderr,
        )
        try:
            text = log_path.read_text(errors='replace', encoding='utf-8')
            for line in text.splitlines()[-15:]:
                print(f'  {line}', file=sys.stderr)
        except OSError:
            pass
        return proc.returncode or 1

    pid_path.write_text(str(proc.pid), encoding='utf-8')
    print(f'vibe-seller running on http://{host}:{port}  (PID {proc.pid})')
    print(f'  logs: {log_path}')
    print(f'  stop: vibe-seller stop --port {port}')
    return 0


def _cmd_stop(args: argparse.Namespace) -> int:
    port: int = args.port
    # The PORT is authoritative for "which process is the server": kill
    # whatever is LISTENING on it (like stop.sh's `lsof -ti:PORT`); the
    # pid file is only a fallback for a server that somehow isn't holding
    # the port. This closes two failure modes: (a) a missing/stale pid
    # file making stop a silent no-op — which left the Windows tray
    # 'restart' (stop → start) running the OLD server and old code; and
    # (b) a pid file pointing at the WRONG live PID (reuse, or a restart
    # outside the CLI), where we'd kill an innocent process and leave the
    # real listener up.
    listener = find_pid_listening_on_port(port)
    pid = listener if listener is not None else _read_pid(port)
    if pid is None:
        print(f'No vibe-seller process running on port {port}.')
        return 0

    # Collect THIS server's task-agent descendants BEFORE killing it, so
    # the reap is scoped to its own agents — a second vibe-seller server
    # on another port keeps its agents. (Agents are spawned with
    # start_new_session but remain descendants of the server until it
    # exits; once it's killed they reparent to init/launchd, so we must
    # snapshot them first.)
    agent_pids = collect_agent_descendants(pid)

    # kill_process (psutil): terminate → poll → kill, cross-platform.
    # The old os.kill(SIGTERM)→SIGKILL path was Unix-only — signal.SIGKILL
    # doesn't even exist on Windows.
    #
    # Then reap those agents. On Unix a SIGTERM'd server runs its graceful
    # shutdown (agent_manager.stop_all) and reaps its own agents; on
    # Windows terminate()=TerminateProcess kills the server WITHOUT that
    # handler, so we reap at the process level here as a backstop —
    # otherwise orphaned `claude -p` agents keep driving browser/start on
    # the next server and thrash the shared Ziniao client.
    asyncio.run(kill_process(pid))
    reaped = asyncio.run(reap_task_agents(pids=agent_pids)) if agent_pids else 0
    _pid_file_for(port).unlink(missing_ok=True)
    via = 'port' if listener is not None else 'pid file'
    suffix = f' (+{reaped} task agent(s) reaped)' if reaped else ''
    print(f'Stopped vibe-seller on port {port} (PID {pid}, via {via}).{suffix}')
    return 0


_PYPI_JSON_URL = 'https://pypi.org/pypi/vibe-seller/json'


def _pypi_versions() -> list[str]:
    """Every non-yanked vibe-seller version on PyPI."""
    body = upstream.fetch(_PYPI_JSON_URL, timeout=30)
    releases = json.loads(body.decode())['releases']
    return [
        v
        for v, files in releases.items()
        if files and not all(f.get('yanked') for f in files)
    ]


def _upgrade_target(args: argparse.Namespace, current: str) -> str | None:
    """The version ``vibe-seller upgrade`` moves to, or None when there
    is nothing newer; raises when that cannot be learnt.

    ``--version`` names it. Stable: the newest stable build the index
    offers (``vibe-seller@latest`` through uv, so a mirror or find-links
    source answers, as ``uv tool upgrade`` would; never a pre-release).
    Nightly (a nightly install, or ``--nightly``): the update popup's
    pick; ``--stable`` leaves it for the newest stable. The target is
    installed by exact version, receipt left unpinned (``app/uv_tool.py``)
    — a pre-release allowed for vibe-seller alone, never `--prerelease
    allow`, which once dragged in an apscheduler 4.0 alpha (install.sh).
    """
    from app import pip_update  # noqa: PLC0415 — pulls in app.config

    exact = (getattr(args, 'target_version', None) or '').strip()
    if exact:
        return exact
    stable = bool(getattr(args, 'stable', False))
    nightly = not stable and (
        bool(getattr(args, 'nightly', False))
        or channel_of(current) == 'nightly'
    )
    if not nightly and not stable:
        latest = pip_update.latest_on_index()
        return latest if is_newer(latest, current) else None
    versions = _pypi_versions()
    if stable:
        # Even below a nightly of the next version: leaving the channel
        # is what was asked.
        target = max(
            offered_versions(versions, 'stable'), key=Version, default=None
        )
        return target if target != current else None
    # `--nightly` from a stable install: pick as if already nightly.
    return best_upgrade(versions, current, channel='nightly')


def _cmd_prepare_claude_cli(args: argparse.Namespace) -> int:
    return claude_cli_install.prepare(Path(args.into))


def _cmd_install_browser(args: argparse.Namespace) -> int:
    from app.browser import chromium_engine  # noqa: PLC0415

    return chromium_engine.install_foreground()


def _cmd_upgrade(args: argparse.Namespace) -> int:
    """Prepare every dependency of the new version, then switch to it.

    The rule pip follows for a package, applied to the whole install: a
    version is switched to only once ALL it needs is ready — the
    package in the uv cache, its Chromium, its Claude Code CLI
    (``pip_update.prepare_steps``). Any one that cannot be prepared
    stops the upgrade with the installed version untouched. The switch
    itself (:func:`_switch`) reads only local files.

    The in-app update runs the same two halves at different times: the
    prepare in its background check, the switch in its detached helper
    (``--version X --prepared``).
    """
    if getattr(args, 'test_pypi', False):
        return _upgrade_from_test_pypi(args.target_version)
    if not uv_tool.has_uv():
        print(
            '`vibe-seller upgrade` needs uv on PATH (install.sh sets it '
            'up). Reinstall with install.sh to get updates.',
            file=sys.stderr,
        )
        return 1
    current = _resolve_version()
    try:
        target = _upgrade_target(args, current)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(
            f'Could not find the version to upgrade to: {exc}', file=sys.stderr
        )
        return 1
    if target is None:
        print(f'vibe-seller {current} is already up to date.')
        return 0
    return _upgrade_to(
        target, current, prepared=bool(getattr(args, 'prepared', False))
    )


def _upgrade_to(target: str, current: str, *, prepared: bool) -> int:
    """Prepare *target* (unless the update check already did), then
    switch. Everything this needs is imported here, BEFORE the switch:
    once the package is replaced, a late import would load the NEW
    version's modules into this OLD process."""
    from app import pip_update  # noqa: PLC0415 — pulls in app.config

    home = _vibe_home()
    if not prepared:
        print(
            f'==> preparing vibe-seller {target}: the package, its browser '
            f'and its Claude Code CLI (vibe-seller {current} stays '
            'installed until all three are ready)',
            flush=True,
        )
        for step, call in pip_update.prepare_steps(target, home, stream=True):
            print(f'==> {step}', flush=True)
            try:
                call()
            except (pip_update.PrefetchError, OSError) as exc:
                print(
                    f'Could not {step}: {exc}\nNothing was changed — '
                    f'vibe-seller {current} is still installed. Fix the '
                    'cause and run `vibe-seller upgrade` again.',
                    file=sys.stderr,
                )
                return 1
    return _switch(target, current, home, pip_update.prefetch_python())


def _switch(target: str, current: str, home: Path, python: str) -> int:
    """Move the install onto *target* from prepared files only.

    The package installs ``--offline`` from the uv cache, with the
    interpreter the prepare resolved it for; the Claude Code CLI is
    renamed into place from its staging directory; Chromium is already
    in Playwright's own directory, where the prepare installed it. The
    staged CLI is checked FIRST, so a missing piece fails before
    anything changed.
    """
    stage = claude_cli_install.stage_dir(home, target)
    cli_ready = claude_cli_install.is_prepared(stage)
    if not cli_ready and shutil.which('npm'):
        print(
            f'The Claude Code CLI of vibe-seller {target} is not prepared '
            f'(nothing usable in {stage}). Nothing was changed — run '
            '`vibe-seller upgrade` to prepare it.',
            file=sys.stderr,
        )
        return 1
    print(f'==> switching to vibe-seller {target}', flush=True)
    rc = uv_tool.install_exactly(target, offline=True, python=python)
    if rc != 0:
        print(
            f'Installing vibe-seller {target} from the prepared files '
            f'failed ({rc}).',
            file=sys.stderr,
        )
        return rc
    if cli_ready:
        print('==> putting its Claude Code CLI in place', flush=True)
        try:
            rc = claude_cli_install.put_in_place(home, stage)
        except OSError as exc:
            print(f'Could not move the Claude Code CLI: {exc}', file=sys.stderr)
            rc = 1
        if rc != 0:
            return rc
    # The running server restarts ITSELF onto the new install
    # (app/upgrade_restart.py); this only waits for it and says what
    # happened, so the upgrade doesn't look finished while the old code
    # is still serving.
    return _await_servers_upgraded(current)


#: How long `vibe-seller upgrade` waits for a server to come back on the
#: new version. The server checks every 10 s and boots in seconds.
_UPGRADE_WAIT_SECONDS = 120.0
#: After a server reports it is draining (`pending_version`), how long to
#: keep waiting before concluding its tasks will outlast the command.
_DRAIN_WAIT_SECONDS = 30.0


def _probe_version(port: int) -> dict | None:
    """``/api/version`` of the server on *port*, or None if none answers."""
    # No proxy: a shell-level proxy must not intercept loopback.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(
            f'http://127.0.0.1:{port}/api/version', timeout=3
        ) as resp:
            body = json.loads(resp.read().decode())
    except (OSError, ValueError):
        return None
    return body if isinstance(body, dict) else None


def _server_ports() -> list[int]:
    """Ports of the servers `vibe-seller start` launched (pid files).

    Only for reporting: every server restarts itself onto the upgrade
    (app/upgrade_restart.py), including ones run under launchd/systemd
    or start.sh, which keep no pid file here.
    """
    ports = []
    for f in sorted(_pid_dir().glob('backend_*.pid')):
        with suppress(ValueError):
            port = int(f.stem.removeprefix('backend_'))
            if _read_pid(port) is not None:
                ports.append(port)
    return ports


def _await_servers_upgraded(before: str) -> int:
    """Wait for running servers to come back on the new version.

    Returns 1 if a server that can restart itself never picked the
    upgrade up — the one outcome where the upgrade did not take effect.
    """
    # Live pid files, not "answering now": a self-restart keeps its PID.
    servers = _server_ports()
    if not servers:
        return 0
    target = _new_cli_version()
    if target is None or target == before:
        return 0
    rc = 0
    for port in servers:
        rc = max(rc, _await_one(port, target))
    return rc


def _await_one(port: int, target: str) -> int:
    restart = (
        f'vibe-seller stop --port {port} && vibe-seller start --port {port}'
    )
    deadline = time.monotonic() + _UPGRADE_WAIT_SECONDS
    draining_since = None
    print(f'==> waiting for the server on port {port} to restart onto {target}')
    while time.monotonic() < deadline:
        body = _probe_version(port)
        if body is not None:
            if body.get('version') == target:
                print(f'Server on port {port} is now running {target}.')
                return 0
            if 'pending_version' not in body:
                # A server from before self-restart existed: this one
                # time it needs a hand.
                print(
                    f'The server on port {port} runs {body.get("version")}, '
                    f'which cannot restart itself. Restart it once to load '
                    f'{target}:\n  {restart}'
                )
                return 0
            if body.get('pending_version') == target:
                draining_since = draining_since or time.monotonic()
                if time.monotonic() - draining_since > _DRAIN_WAIT_SECONDS:
                    print(
                        f'The server on port {port} is finishing its running '
                        f'tasks; it restarts onto {target} by itself when '
                        f'they are done. No new tasks start meanwhile.'
                    )
                    return 0
        time.sleep(2)
    print(
        f'The server on port {port} did not pick up {target}. Restart it:'
        f'\n  {restart}',
        file=sys.stderr,
    )
    return 1


def _new_cli_version() -> str | None:
    """The version now installed on disk (not the one loaded here)."""
    try:
        out = subprocess.run(
            [sys.executable, '-I', '-m', 'app.cli', '--version'],
            capture_output=True,
            text=True,
            timeout=60,
            encoding='utf-8',
        )
    except (OSError, subprocess.SubprocessError):
        return None
    words = out.stdout.split()
    return words[-1] if out.returncode == 0 and words else None


def _upgrade_from_test_pypi(version: str | None) -> int:
    """Replace the current install with a specific TestPyPI wheel.

    Release-candidate testing path — mirrors ``install.sh --test-pypi
    --version``. TestPyPI hosts only this project and its wheels are
    dev-versioned, so (like install.sh) we download the wheel by exact
    version and offer it to uv as a find-links source, letting
    dependencies resolve from real PyPI. From there it is an ordinary
    exact upgrade: prepared first, then switched. Requires ``uv`` and an
    explicit version.
    """
    if not version:
        print(
            'vibe-seller upgrade --test-pypi requires --version <ver>',
            file=sys.stderr,
        )
        return 2
    if not shutil.which('uv'):
        print(
            'vibe-seller upgrade --test-pypi requires uv on PATH',
            file=sys.stderr,
        )
        return 2
    meta_url = f'https://test.pypi.org/pypi/vibe-seller/{version}/json'
    try:
        with upstream.urlopen(meta_url, timeout=30) as resp:
            meta = json.loads(resp.read().decode())
        wheel_url = next(
            u['url'] for u in meta['urls'] if u['packagetype'] == 'bdist_wheel'
        )
    except (OSError, ValueError, KeyError, StopIteration) as exc:
        print(
            f'no TestPyPI wheel for vibe-seller=={version}: {exc}',
            file=sys.stderr,
        )
        return 1
    # Keep the wheel's real filename — uv reads name/version/tags from it.
    tmp_dir = tempfile.mkdtemp(prefix='vibe-seller-wheel-')
    wheel_path = os.path.join(tmp_dir, os.path.basename(wheel_url))
    try:
        with (
            upstream.urlopen(wheel_url, timeout=300) as resp,
            open(wheel_path, 'wb') as f,
        ):
            shutil.copyfileobj(resp, f)
        # uv reads UV_FIND_LINKS in every command the upgrade runs (the
        # prepare's `uv tool run` and the offline switch alike).
        links = os.environ.get('UV_FIND_LINKS') or ''
        os.environ['UV_FIND_LINKS'] = ','.join(p for p in (tmp_dir, links) if p)
        try:
            return _upgrade_to(version, _resolve_version(), prepared=False)
        finally:
            if links:
                os.environ['UV_FIND_LINKS'] = links
            else:
                os.environ.pop('UV_FIND_LINKS', None)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # `reset-auth` owns its own parser (app/auth_reset.py is also a
    # standalone module and a standalone script), so hand it the rest of
    # the command line untouched instead of re-declaring its options
    # here — argparse.REMAINDER would swallow `--db` and friends.
    if argv and argv[0] == 'reset-auth':
        from app.auth_reset import main as auth_reset_main  # noqa: PLC0415

        return auth_reset_main(argv[1:])

    args = _build_parser().parse_args(argv)
    handlers = {
        'start': _cmd_start,
        'stop': _cmd_stop,
        'upgrade': _cmd_upgrade,
        'install-browser': _cmd_install_browser,
        'prepare-claude-cli': _cmd_prepare_claude_cli,
        'autostart': login_autostart.cmd_autostart,
    }
    return handlers[args.command](args)  # subparsers.required = True


if __name__ == '__main__':
    sys.exit(main())
