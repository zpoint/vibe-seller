"""站斧 launch + process layer: Http.ini discovery, the kernel
identity check, and how to find, start and stop the exe on Windows,
WSL and macOS.

Split out of ``zhanfu`` (the client + spec) per the vendor-module
convention for large adapters. Everything here is a blocking helper
(called through ``asyncio.to_thread`` by the client) or a cached
async resolver; the client reaches them through the names re-exported
by ``zhanfu``, which is also where the tests patch.

Live-probed facts this encodes (2026-12-10, client 5.3.19):

- The client's local HTTP API port is recorded in
  ``%APPDATA%\\ZhanFu\\Http.ini`` (``[Common] httpport=<n>``) and the
  client REWRITES the file on every change — including the
  foreign-holder fallback (a held port makes it move and record the
  new one), so the file is always current. Under WSL the Windows
  ``%APPDATA%`` is resolved through PowerShell and mapped via /mnt.
- A store kernel is ``zhanfubrowser.exe`` carrying
  ``--browser_id=<mall_id>`` on its command line — the precise
  per-store identity ``env_was_open`` and the close verification use
  (never ``GetBrowserWebDriver``: it can block ~30 s and was observed
  racing a close into a relaunch).
- The client is Electron single-instance: a launch while an instance
  runs is a no-op, so recovering a half-dead client needs a
  stop-ours-then-relaunch round; only processes whose executable is
  under the LOCATED install are stopped (the kernels live under
  ``%LOCALAPPDATA%\\zhanfubrowser`` and are never touched).
"""

from __future__ import annotations

import asyncio
import logging
import ntpath
import os
import re
import socket
import subprocess

import aiohttp
import psutil

from app.browser import mac_app_locator as _mac_locator
from app.browser.inject.errors import ClientNotRunning
from app.browser.win_app_locator import (
    WinAppSpec,
    locate as locate_win_app,
    win_path_to_local,
)
from app.browser.win_app_registry import run_powershell
from app.browser.ziniao_utils import get_platform

logger = logging.getLogger(__name__)

# The userData dir name on every OS: the Electron default under
# %APPDATA% (Windows) / ~/Library/Application Support (macOS).
APP_DIR = 'ZhanFu'
HTTP_INI_NAME = 'Http.ini'

# The official automation launch flags, and the port OUR launcher asks
# the client to serve on. Required on client builds without the
# always-on API (verified live: macOS 5.2.15 — the CURRENT mac build —
# serves NO HTTP API on a normal launch and writes no Http.ini);
# harmless where the API is always on (Windows 5.3.19 accepts the port
# and records it in Http.ini). NO --multip: ONE client, shared with
# the user — the flags only switch the SAME client into serving its
# API (user decision; the 紫鸟 model).
LAUNCH_ARGS = ('--run_type=web_driver', '--ipc_type=http')
DEFAULT_HTTP_PORT = 17801

_HTTPPORT_RE = re.compile(r'httpport\s*=\s*(\d+)')

# ── the Windows app descriptor (any install location) ────────────────
#: Carried on the spec (``win_app``) and used by :func:`locate_and_
#: launch` — the locate layer owns it so this module never imports
#: the client module.
ZHANFU_WIN_APP = WinAppSpec(
    key='zhanfu',
    display_name='站斧',
    exe_names=('站斧.exe',),
    match_tokens=('ZhanFu', '站斧'),
    dir_names=('ZhanFu', '站斧'),
)

# The store kernel's exe name on Windows (its command line carries
# ``--browser_id=<mall_id>``; the macOS build is not vision-verified,
# so the mac check matches the command line without a name filter).
_WIN_KERNEL_EXE = 'zhanfubrowser.exe'

_APPDATA_CACHE: str | None = None
_APPDATA_LOCK = asyncio.Lock()


def read_httpport(ini_path: str) -> int | None:
    """The ``httpport`` value from a Zhanfu Http.ini (None when
    unreadable or absent)."""
    try:
        with open(ini_path, encoding='utf-8', errors='replace') as fh:
            text = fh.read()
    except OSError:
        return None
    found = _HTTPPORT_RE.search(text)
    if not found:
        return None
    port = int(found.group(1))
    return port if 0 < port < 65536 else None


def _http_ini_windows() -> str | None:
    appdata = os.environ.get('APPDATA') or ''
    if not appdata:
        return None  # WSL resolves it through _windows_appdata
    return os.path.join(appdata, APP_DIR, HTTP_INI_NAME)


def _http_ini_mac() -> str:
    return os.path.expanduser(
        os.path.join(
            '~', 'Library', 'Application Support', APP_DIR, HTTP_INI_NAME
        )
    )


async def _windows_appdata() -> str | None:
    """The Windows ``%APPDATA%`` dir as a Windows-style path.

    Native Windows: the environment. WSL driving the Windows side:
    asked of Windows itself via PowerShell (the win_app_locator
    technique); resolved once and cached.
    """
    global _APPDATA_CACHE
    env = os.environ.get('APPDATA')
    if env:
        return env
    if _APPDATA_CACHE is not None:
        return _APPDATA_CACHE
    async with _APPDATA_LOCK:
        if _APPDATA_CACHE is None:
            _APPDATA_CACHE = await asyncio.to_thread(
                lambda: (
                    run_powershell(
                        "[Environment]::GetFolderPath('ApplicationData')"
                    ).strip()
                    or ''
                )
            )
    return _APPDATA_CACHE or None


async def resolve_http_ini() -> str | None:
    """The Http.ini path as a LOCAL path, per platform.

    windows: a direct path; wsl: the Windows dir resolved through
    PowerShell first, then mapped through /mnt; mac: the Electron
    userData default (the macOS client is not verified live).
    """
    platform = get_platform()
    if platform == 'mac':
        return _http_ini_mac()
    if platform in ('windows', 'wsl'):
        ini = _http_ini_windows()
        if ini is None:  # WSL without APPDATA in the env
            appdata = await _windows_appdata()
            if not appdata:
                return None
            ini = os.path.join(appdata, APP_DIR, HTTP_INI_NAME)
        return win_path_to_local(ini)
    return None


def client_main_pid() -> int | None:
    """The pid of the RUNNING 站斧 client's MAIN process (None when it
    is not running). The main is the process whose executable is the
    client binary WITHOUT an Electron ``--type=`` child flag — on mac
    the bundle's MacOS executable, on Windows the 站斧.exe under the
    install (matched by path, never a bare name)."""
    if get_platform() == 'mac':
        return _client_main_pid_mac()
    return _client_main_pid_win()


def _client_main_pid_mac() -> int | None:
    try:
        out = subprocess.run(
            ['ps', '-axo', 'pid,command'],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            encoding='utf-8',
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        if (
            '站斧.app/Contents/MacOS' in line
            and '--type=' not in line
            and 'Helper' not in line
        ):
            try:
                return int(line.strip().split()[0])
            except (ValueError, IndexError):
                continue
    return None


def _client_main_pid_win() -> int | None:
    out = run_powershell(
        '$p = Get-CimInstance Win32_Process | '
        "Where-Object { $_.ExecutablePath -like '*ZhanFu*' "
        "-and $_.Name -eq '站斧.exe' -and $_.CommandLine -notmatch "
        "'--type=' }; "
        'if ($p) { "$($p.ProcessId)" }'
    )
    # The exe NAME is Chinese: on a codepage-mangled console the name
    # filter may miss, so fall back to the path-only match.
    if not out.strip():
        out = run_powershell(
            '$p = Get-CimInstance Win32_Process | '
            'Where-Object { $_.ExecutablePath -like '
            "'*Programs*ZhanFu*站斧.exe' -and $_.CommandLine "
            "-notmatch '--type=' }; "
            'if ($p) { "$($p.ProcessId)" }'
        )
    try:
        return int(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None


def client_httpport_from_argv() -> int | None:
    """The ``--httpport=N`` the RUNNING client was launched with
    (parsed from the main process's command line — survives our
    server restarts, needs no state of ours; None when the client is
    not running or was launched without the flag)."""
    pid = client_main_pid()
    if pid is None:
        return None
    if get_platform() == 'mac':
        try:
            out = subprocess.run(
                ['ps', '-axo', 'pid,command'],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
                encoding='utf-8',
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        for line in out.splitlines():
            if line.strip().split() and line.strip().split()[0] == str(pid):
                return _parse_httpport(line)
        return None
    out = run_powershell(
        '$p = Get-CimInstance Win32_Process -Filter '
        f'"ProcessId={pid}" | Select-Object -First 1; '
        'if ($p) { $p.CommandLine }'
    )
    return _parse_httpport(out)


def _parse_httpport(command_line: str) -> int | None:
    match = re.search(r'--httpport=(\d+)', command_line or '')
    if not match:
        return None
    port = int(match.group(1))
    return port if 0 < port < 65536 else None


def client_listener_ports(pid: int) -> list[int]:
    """The TCP ports the client MAIN process listens on (the fallback
    when our chosen port went unanswered: the client can silently
    fall back to another port — recorded live on Windows). Only the
    MAIN process's own listeners; children (xray, kernels) are not
    the API."""
    if get_platform() == 'mac':
        try:
            out = subprocess.run(
                ['lsof', '-nP', '-p', str(pid), '-a', '-iTCP', '-sTCP:LISTEN'],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
                encoding='utf-8',
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return []
        ports = []
        for line in out.splitlines():
            # lsof layout: COMMAND PID USER FD TYPE DEVICE SIZE/OFF
            # NODE NAME (LISTEN) — the NAME column is host:port.
            if '(LISTEN)' not in line:
                continue
            name = line.split('(LISTEN)')[0].split()[-1]
            if ':' in name:
                try:
                    ports.append(int(name.rsplit(':', 1)[1]))
                except ValueError:
                    continue
        return sorted(set(ports))
    out = run_powershell(
        f'Get-NetTCPConnection -OwningProcess {pid} -State Listen '
        '-ErrorAction SilentlyContinue | '
        'ForEach-Object { "$($_.LocalPort)" }'
    )
    ports = []
    for line in out.split():
        try:
            ports.append(int(line))
        except ValueError:
            continue
    return sorted(set(ports))


def pick_free_port() -> int:
    """A free loopback port for OUR launch request (DEFAULT_HTTP_PORT
    when it is free, else an OS-assigned one)."""
    with socket.socket() as s:
        try:
            s.bind(('127.0.0.1', DEFAULT_HTTP_PORT))
            return DEFAULT_HTTP_PORT
        except OSError:
            pass
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def launch_exe(exe_path: str, port: int) -> bool:
    """Launch the client detached with the automation flags, cwd set
    to its install dir.

    The flags ask the SAME (single-instance) client to serve its HTTP
    API on ``port``: builds without the always-on API need them
    (macOS 5.2.15, verified live), and always-on builds accept the
    port and record it in Http.ini (Windows 5.3.19, verified live).
    The working directory matters (children inherit the launcher's
    cwd; a WSL UNC cwd is not a valid Windows working dir).
    ``ntpath`` (never ``os.path``): the path is a WINDOWS path, and
    this code also runs from WSL where ``os.path`` is posixpath.
    """
    quoted = exe_path.strip().strip('"').replace("'", "''")
    workdir = ntpath.dirname(quoted)
    args = ' '.join((*LAUNCH_ARGS, f'--httpport={int(port)}'))
    return (
        run_powershell(
            f"try {{ Start-Process -FilePath '{quoted}' "
            f"-ArgumentList '{args}' "
            f"-WorkingDirectory '{workdir}'; 'ok' }} catch {{ 'fail' }}"
        )
        .strip()
        .endswith('ok')
    )


def kernel_browser_id_running(ref: str) -> bool | None:
    """Whether a store kernel for ``ref`` runs RIGHT NOW.

    The precise per-store identity: the kernel's command line carries
    ``--browser_id=<mall_id>`` (verified live). True/False is the
    process truth; None means the CHECK could not answer (the tool
    failed) — callers decide (env_was_open raises, the close
    verification gives up). Never ``GetBrowserWebDriver``: it can
    block ~30 s on a closed store and was observed racing a close
    into a relaunch.
    """
    if get_platform() in ('windows', 'wsl'):
        return _kernel_running_win(ref)
    return _kernel_running_mac(ref)


def kill_kernel_tree(ref: str) -> bool:
    """Force-stop the store kernel processes for ``ref`` (the orphan
    recovery; verified live: an orphaned kernel is cleared by exactly
    this and a fresh open over the killed profile works).

    Only used after the client's own CloseBrowser provably failed to
    clear a kernel it no longer tracks (closing during an in-flight
    open flow orphans it; no API call recovers that state — recorded
    live). The identity is the exact ``--browser_id`` match, so only
    THIS store's kernel tree is ever signalled. True when something
    was stopped."""
    if get_platform() in ('windows', 'wsl'):
        return _kill_kernel_win(ref)
    return _kill_kernel_mac(ref)


def _kernel_filter_ps(ref: str) -> str:
    """The PowerShell process filter for one store's kernels (shared
    by the running check and the kill; the ref is regex-escaped)."""
    safe = str(ref).replace("'", "''")
    return (
        'Get-CimInstance Win32_Process '
        f'-Filter "Name=\'{_WIN_KERNEL_EXE}\'" | '
        'Where-Object { $_.CommandLine -match '
        f"('--browser_id=' + [regex]::Escape('{safe}') + '(\\s|$)') }}"
    )


def _kill_kernel_win(ref: str) -> bool:
    script = (
        f'$k = @({_kernel_filter_ps(ref)}); '
        '$k | ForEach-Object { Stop-Process -Id $_.ProcessId -Force '
        '-ErrorAction SilentlyContinue }; '
        '"killed=" + $k.Count'
    )
    out = run_powershell(script, timeout=30.0)
    return 'killed=' in out and 'killed=0' not in out


def _kill_kernel_mac(ref: str) -> bool:
    ours = _mac_procs_for_ref(ref)
    for proc in ours:
        try:
            proc.kill()
        except (psutil.Error, OSError):
            pass
    return bool(ours)


def _kernel_running_win(ref: str) -> bool | None:
    script = f'$n = @({_kernel_filter_ps(ref)}); "kernel=" + $n.Count'
    out = run_powershell(script, timeout=15.0)
    match = re.search(r'kernel=(\d+)', out)
    if not match:
        return None
    return int(match.group(1)) > 0


def _cmdline_has_browser_id(cmdline: list, ref: str) -> bool:
    """``--browser_id=<ref>`` in either joined or split form, with the
    value compared exactly (never a prefix match)."""
    for i, arg in enumerate(cmdline):
        if arg == f'--browser_id={ref}':
            return True
        if arg == '--browser_id' and i + 1 < len(cmdline):
            return cmdline[i + 1] == str(ref)
    return False


def _mac_procs_for_ref(ref: str) -> list:
    """The Zhanfu kernel processes carrying ``--browser_id=<ref>``.

    Identity is BOTH the flag and the executable PATH (the kernel
    store dir name ``zhanfubrowser`` or the app dir ``ZhanFu``,
    case-insensitive): Ziniao — the same company's SuperBrowser —
    also passes numeric ids to its kernels, and a flag-only match
    would signal a Ziniao store's kernel."""
    out = []
    try:
        for proc in psutil.process_iter(['pid', 'exe', 'cmdline']):
            cmdline = proc.info.get('cmdline') or []
            if not _cmdline_has_browser_id(cmdline, ref):
                continue
            path = (proc.info.get('exe') or '').lower()
            if not path and cmdline:
                path = str(cmdline[0]).lower()
            if 'zhanfu' in path:
                out.append(proc)
    except psutil.Error:
        return out
    return out


def _kernel_running_mac(ref: str) -> bool | None:
    """The macOS process truth (the kernel process name is not
    verified live, hence the path + flag identity)."""
    return bool(_mac_procs_for_ref(ref))


def stop_processes_win(install_dir: str) -> bool:
    """Stop every client process whose exe is under ``install_dir``.

    Identity by PATH, never by name alone: the exe name is the Chinese
    站斧.exe (awkward in a PowerShell command line) and the store
    KERNELS live under %LOCALAPPDATA%\\zhanfubrowser anyway — a
    different path this match can never reach. Returns True when at
    least one process was stopped.
    """
    safe = install_dir.replace("'", "''")
    script = (
        '$stopped = 0; '
        'Get-CimInstance Win32_Process | '
        f"Where-Object {{ $_.ExecutablePath -like '{safe}\\*' }} | "
        'ForEach-Object { taskkill /F /PID $_.ProcessId | Out-Null; '
        '$stopped++ }; '
        '"stopped=$stopped"'
    )
    out = run_powershell(script, timeout=30.0)
    return 'stopped=' in out and 'stopped=0' not in out


def stop_processes_mac(app_path: str) -> bool:
    """Stop the .app bundle's own Electron processes (identity by
    executable prefix, never a command-line substring — the bundle
    parents store kernels a pkill -f would orphan)."""
    bundle = app_path.rstrip('/')
    roots = tuple(
        os.path.join(bundle, 'Contents', part)
        for part in ('MacOS', 'Frameworks')
    )

    def _ours(proc) -> bool:
        exe = proc.info.get('exe') or ''
        return any(
            exe == root or exe.startswith(root + os.sep) for root in roots
        )

    ours: list = []
    try:
        for proc in psutil.process_iter(['pid', 'exe']):
            if _ours(proc):
                ours.append(proc)
    except psutil.Error:
        return False
    for proc in ours:
        try:
            proc.terminate()
        except (psutil.Error, OSError):
            pass
    if not ours:
        return False
    try:
        gone, alive = psutil.wait_procs(ours, timeout=5)
    except psutil.Error:
        return True
    for proc in alive:
        try:
            proc.kill()
        except (psutil.Error, OSError):
            pass
    return True


async def api_answers(base: str, port: int) -> bool:
    """Whether ``port`` answers the 站斧 envelope: one tiny
    GetBrowserList whose JSON echo carries our action. A foreign HTTP
    server on a stale Http.ini port does not count; timeouts and OS
    errors count as "not answering"."""
    body = {
        'action': 'GetBrowserList',
        'module': 'WebDriverModule',
        'args': '{"page": 1, "limit": 1}',
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f'{base}:{port}/',
                json=body,
                timeout=aiohttp.ClientTimeout(total=2.5),
            ) as resp:
                if resp.status != 200:
                    return False
                answer = await resp.json(content_type=None)
                return (
                    isinstance(answer, dict)
                    and answer.get('action') == 'GetBrowserList'
                )
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError):
        return False


async def locate_and_launch(configured_path: str, port: int) -> str:
    """Locate the exe and launch it detached with the automation
    flags on ``port`` (Windows/WSL).

    Returns the located INSTALL dir (the recovery round's
    kill-identity check); raises ClientNotRunning with the install
    hint when nothing is found or the launch fails.
    """
    exe = await asyncio.to_thread(
        locate_win_app, ZHANFU_WIN_APP, configured_path=configured_path
    )
    if exe is None:
        raise ClientNotRunning(
            'could not find the 站斧 client — install it from '
            'zhanfubrowser.com, or save its install path in '
            'Settings.'
        )
    if not await asyncio.to_thread(launch_exe, exe.exe_path, port):
        raise ClientNotRunning(
            f'could not launch the 站斧 client at '
            f'{exe.exe_path} (located via {exe.hint})'
        )
    return ntpath.dirname(exe.exe_path)


async def launch_mac(configured_path: str, port: int) -> str:
    """Locate the app bundle and ``open`` it with the automation
    flags on ``port`` (verified live on macOS 5.2.15: a normal launch
    serves NO HTTP API, so the flags are required there); returns the
    bundle path (the recovery round's identity check)."""
    located = await asyncio.to_thread(
        _mac_locator.locate,
        mac_app_descriptor(),
        configured_path or None,
    )
    if located is None:
        raise ClientNotRunning(
            _mac_locator.not_found_message(mac_app_descriptor())
        )

    def _open() -> None:
        subprocess.run(
            [
                'open',
                '-a',
                located.app_path,
                '--args',
                *LAUNCH_ARGS,
                f'--httpport={int(port)}',
            ],
            check=False,
            timeout=30,
        )

    await asyncio.to_thread(_open)
    return located.app_path


def mac_app_descriptor():
    """The 站斧 MacAppSpec for the shared macOS locator (verified
    live on the mac pass: /Applications/站斧.app, bundle id
    com.zhanfubrowser.zhanfu, executable 站斧, client 5.2.15)."""
    return _mac_locator.MacAppSpec(
        key='zhanfu',
        display_name='站斧',
        bundle_ids=('com.zhanfubrowser.zhanfu',),
        app_names=('站斧.app', 'Zhanfu.app', 'ZhanFu.app'),
    )
