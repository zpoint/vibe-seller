"""HubStudio launch + discovery: the client's own records, and how to
find, start and stop the exe/bundle on Windows, WSL and macOS.

Split out of ``hubstudio`` (the client + spec) per the vendor-module
convention for large adapters. Everything here is either a blocking
helper (called through ``asyncio.to_thread`` by the client) or an
async discovery reader; the client reaches them through the names
re-exported by ``hubstudio``, which is also where the tests patch.

- The client silently moves its local API to a RANDOM port when 6873
  is held (verified live) and never rebinds; its httpServer child
  writes the real port to the newest
  ``logs/api-child-reports/httpServer-child-<pid>.log``, which is
  what discovery parses.
- The exe launch sets the install dir as the working directory (the
  children inherit the launcher's cwd; a WSL UNC cwd is not a valid
  Windows working dir).
- The stop helpers implement the recovery round's identity rule: only
  processes under the LOCATED install are stopped — never the env-kit
  kernels (also ``hubstudio.exe``, but a different path).
"""

from __future__ import annotations

import asyncio
import ntpath
import os
import re

import aiohttp
import psutil

from app.browser.win_app_locator import win_path_to_local
from app.browser.win_app_registry import run_powershell
from app.browser.ziniao_utils import get_platform

_SERVER_RUNNING_RE = re.compile(r'Server running at http://127\.0\.0\.1:(\d+)/')

_CLIENT_DATA_DIR = 'hubstudio-client'
_MAX_LOG_FILES = 3
# ── shared helpers (module-level: the test seams) ────────────────────


async def _api_answers(base: str, port: int) -> bool:
    """Whether ``GET /`` answers HubStudio's JSON envelope.

    The API answers any method on any path with
    ``{"code": "E010006", ...}`` (verified live), so a JSON body
    carrying ``code`` is the API; anything else — a foreign holder of
    6873, another HTTP server on a stale log's port, a socket that
    accepts but never answers — is not. Timeouts and OS errors count
    as 'not answering'.
    """
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f'{base}:{port}/',
                timeout=aiohttp.ClientTimeout(total=2.0),
            ) as resp:
                if resp.status != 200:
                    return False
                body = await resp.json(content_type=None)
                return isinstance(body, dict) and 'code' in body
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError):
        return False


_APPDATA_CACHE: str | None = None
_APPDATA_LOCK = asyncio.Lock()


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


def _child_reports_dir() -> str | None:
    """The api-child-reports dir as a LOCAL path, per platform.

    windows: the env; wsl: the Windows dir mapped through /mnt; mac:
    the Electron userData dir under ~/Library/Application Support.
    """
    platform = get_platform()
    if platform == 'mac':
        return os.path.expanduser(
            os.path.join(
                '~',
                'Library',
                'Application Support',
                _CLIENT_DATA_DIR,
                'logs',
                'api-child-reports',
            )
        )
    if platform in ('windows', 'wsl'):
        appdata = os.environ.get('APPDATA') or ''
        if not appdata:
            return None  # WSL resolves it through _windows_appdata
        return win_path_to_local(
            os.path.join(appdata, _CLIENT_DATA_DIR, 'logs', 'api-child-reports')
        )
    return None


def _launch_exe(exe_path: str) -> bool:
    """Launch the client detached, cwd set to its install dir.

    The working directory matters: the client's children inherit the
    launcher's cwd (verified live — a WSL UNC cwd reached the child's
    report JSON), and a UNC cwd is not a valid Windows working dir.
    ``ntpath`` (never ``os.path``): the path is a WINDOWS path, and
    this code also runs from WSL where ``os.path`` is posixpath.
    """
    quoted = exe_path.strip().strip('"').replace("'", "''")
    workdir = ntpath.dirname(quoted)
    return (
        run_powershell(
            f"try {{ Start-Process -FilePath '{quoted}' "
            f"-WorkingDirectory '{workdir}'; 'ok' }} catch {{ 'fail' }}"
        )
        .strip()
        .endswith('ok')
    )


# WSL discovery needs the Windows %APPDATA% (not in the env there);
# the async wrapper keeps the blocking PowerShell call off the loop.
async def _wsl_child_reports_dir() -> str | None:
    appdata = await _windows_appdata()
    if not appdata:
        return None
    return win_path_to_local(
        os.path.join(appdata, _CLIENT_DATA_DIR, 'logs', 'api-child-reports')
    )


def _stop_processes_win(install_dir: str) -> bool:
    """Stop every Hubstudio.exe whose exe is under ``install_dir``.

    Identity by PATH, never by name alone: the env-kit kernels are
    also ``hubstudio.exe`` (a by-name stop would kill the user's open
    store browsers) but live under AppData\\Local\\env-kit, not under
    the client install. Returns True when at least one process was
    stopped.
    """
    safe = install_dir.replace("'", "''")
    script = (
        '$stopped = 0; '
        'Get-CimInstance Win32_Process -Filter "Name=\'Hubstudio.exe\'" | '
        f"Where-Object {{ $_.ExecutablePath -like '{safe}\\*' }} | "
        'ForEach-Object { taskkill /F /PID $_.ProcessId | Out-Null; '
        '$stopped++ }; '
        '"stopped=$stopped"'
    )
    out = run_powershell(script)
    return 'stopped=' in out and 'stopped=0' not in out


def _stop_processes_mac(app_path: str) -> bool:
    """Stop the .app bundle's own Electron processes (identity by path).

    Ours are the processes whose EXECUTABLE lives under the bundle's
    ``Contents/MacOS`` or ``Contents/Frameworks`` — the main, the
    Electron helpers and the httpServer child. The bundle also carries
    ``Contents/Resources/assets/sdk/env-kit``, the env-kit service
    that PARENTS every open store kernel (the kernels themselves run
    from ``~/Library/Caches/env-kit``, outside the install), so a bare
    ``pkill -f <bundle>`` command-line substring match would signal
    that service and orphan a user's open store browsers — the exact
    thing the identity rule forbids. Matching is therefore by
    executable prefix, never by command-line substring. SIGTERM first,
    then SIGKILL for whatever is still alive after 5 s. Returns True
    when at least one process was signalled.
    """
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
        # wait_procs returns (gone, alive): the SURVIVORS are the ones
        # the graceful quit did not finish in time — they get SIGKILL.
        gone, alive = psutil.wait_procs(ours, timeout=5)
    except psutil.Error:
        return True
    for proc in alive:
        try:
            proc.kill()
        except (psutil.Error, OSError):
            pass
    return True
