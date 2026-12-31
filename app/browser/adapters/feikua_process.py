"""飞跨 (Feikua) discovery + launch: find the local API, and find,
start and stop the client on Windows, WSL and macOS.

Split out of ``feikua`` (the client + spec) per the vendor-module
convention. Everything here is either a blocking helper (called
through ``asyncio.to_thread``) or a bounded async probe.

- The API port is 10039; when it is held the client moves up in steps
  of 13 (10052, 10065 … 10988, then 11001 — documented, and read from
  the Windows client), so discovery probes exactly those.
- Windows has TWO programs: the background service
  (``Feikua_Service.exe`` — the API lives here, and starting it also
  opens the main window) and the main window itself
  (``Feikua_Browser.exe``, a Chromium the user signs in with).
- macOS has one app; every open store is another process of the SAME
  executable, so the main client is told apart by its command line.
"""

from __future__ import annotations

import asyncio
import ntpath
from pathlib import Path

import aiohttp

from app.browser import mac_app_locator as _mac_locator
from app.browser.win_app_locator import WinAppSpec, win_path_to_local
from app.browser.win_app_registry import run_powershell

API_PREFIX = '/api/external/webdriver'
DEFAULT_PORT = 10039
#: The documented fallback ports, in the order the client tries them.
API_PORTS = (*range(DEFAULT_PORT, 10989, 13), 11001)
_PROBE_TIMEOUT_S = 2.0

#: A store window's process carries this flag; the main client never.
_MAC_STORE_FLAG = '--store-unique'
#: Where a Chromium started with port 0 writes the port it chose.
_PORT_FILE = 'DevToolsActivePort'

FEIKUA_WIN_APP = WinAppSpec(
    key='feikua',
    display_name='飞跨',
    exe_names=('Feikua_Service.exe',),
    match_tokens=('feikua', '飞跨'),
    dir_names=('feikua\\feikua', 'feikua'),
)


def mac_app_descriptor() -> _mac_locator.MacAppSpec:
    """The 飞跨 MacAppSpec for the shared macOS locator."""
    return _mac_locator.MacAppSpec(
        key='feikua',
        display_name='飞跨',
        bundle_ids=('org.feikua.FeikuaBrowser',),
        app_names=('FeikuaBrowser.app', '飞跨浏览器.app'),
    )


async def api_answers(base: str, port: int) -> bool:
    """Whether ``port`` serves the 飞跨 API (a foreign holder never
    counts: the store list's own shape is required)."""
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f'{base}:{port}{API_PREFIX}/stores',
                timeout=aiohttp.ClientTimeout(total=_PROBE_TIMEOUT_S),
            ) as resp:
                body = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError):
        return False
    data = body.get('data') if isinstance(body, dict) else None
    return isinstance(data, dict) and isinstance(data.get('stores'), list)


async def find_api_port(base: str) -> int | None:
    """The first documented port that serves the API, or None."""
    if await api_answers(base, DEFAULT_PORT):
        return DEFAULT_PORT
    rest = API_PORTS[1:]
    hits = await asyncio.gather(*(api_answers(base, p) for p in rest))
    return next((p for p, hit in zip(rest, hits, strict=True) if hit), None)


def _quote(value: str) -> str:
    """One single-quoted PowerShell literal."""
    return "'" + value.replace("'", "''") + "'"


def launch_service(exe_path: str) -> bool:
    """Start the Windows client detached, cwd = its install dir (a WSL
    UNC cwd is not a valid Windows working dir)."""
    workdir = ntpath.dirname(exe_path)
    return (
        run_powershell(
            f'try {{ Start-Process -FilePath {_quote(exe_path)} '
            f"-WorkingDirectory {_quote(workdir)}; 'ok' }} "
            "catch { 'fail' }"
        )
        .strip()
        .endswith('ok')
    )


def stop_service(install_dir: str) -> bool:
    """Stop the located install's own service processes.

    Identity by PATH: only ``Feikua_Service.exe`` under the install we
    located — never the store kernels or the user's main window.
    """
    script = (
        f'$d = {_quote(install_dir)}; $n = 0; '
        'Get-CimInstance Win32_Process -Filter '
        '"Name=\'Feikua_Service.exe\'" | Where-Object { '
        "$_.ExecutablePath -and $_.ExecutablePath.StartsWith($d + '\\', "
        "'OrdinalIgnoreCase') } | ForEach-Object { "
        'Stop-Process -Id $_.ProcessId -Force '
        '-ErrorAction SilentlyContinue; $n++ }; "stopped=$n"'
    )
    out = run_powershell(script)
    return 'stopped=' in out and 'stopped=0' not in out


def _profile_script(profile: str) -> str:
    """PowerShell that sets ``$d`` to the profile's folder and
    ``$ours`` to a finder of OUR sign-in window: the main-window
    program running on exactly that folder (the user's own window has
    another one, so it can never match)."""
    where = (
        _quote(profile)
        if ntpath.isabs(profile)
        else f'(Join-Path $env:LOCALAPPDATA {_quote(profile)})'
    )
    return (
        f'$d = {where}; $ours = {{ Get-CimInstance Win32_Process -Filter '
        '"Name=\'Feikua_Browser.exe\'" | Where-Object { $_.CommandLine -and '
        "$_.CommandLine.Contains('\"--user-data-dir=' + $d + '\"') } }; "
    )


_STOP_OURS = (
    '& $ours | ForEach-Object { Stop-Process -Id $_.ProcessId -Force '
    '-ErrorAction SilentlyContinue }; '
)


def open_sign_in_window(profile: str, url: str) -> str | None:
    """Open 飞跨's own main-window program on a separate profile.

    A separate profile, because Chromium refuses a debugging port on
    the default one — and so the user's own window is never touched.
    ``profile`` is an absolute Windows path, or a bare relative one
    that is placed under ``%LOCALAPPDATA%`` (WSL driving Windows).

    The program picks its own debugging port (:func:`debugging_port`):
    a port chosen on the WSL side can lie in the range Windows may not
    bind. A window left over on this profile is ended first, since a
    second start would only hand its URL to that one. Returns the
    profile's folder as a LOCAL path, or None when it did not start.
    """
    script = (
        _profile_script(profile) + "$exe = (Get-Process -Name 'Feikua_Browser' "
        '-ErrorAction SilentlyContinue | Where-Object Path | '
        'Select-Object -First 1).Path; '
        'if (-not $exe) { $exe = Join-Path $env:LOCALAPPDATA '
        "'feikua\\other\\Application\\Feikua_Browser.exe' }; "
        "if (-not (Test-Path $exe)) { 'missing'; exit }; "
        + _STOP_OURS
        + 'New-Item -ItemType Directory -Force $d | Out-Null; '
        f"Remove-Item (Join-Path $d '{_PORT_FILE}') "
        '-ErrorAction SilentlyContinue; '
        "Start-Process -FilePath $exe -ArgumentList '--peer-launch', "
        "('\"--user-data-dir=' + $d + '\"'), "
        "'--remote-debugging-port=0', '--no-first-run', "
        f'{_quote(url)}; "dir=$d"'
    )
    _, found, folder = run_powershell(script).strip().rpartition('dir=')
    return win_path_to_local(folder.strip()) if found else None


def debugging_port(folder: str) -> int | None:
    """The port the window wrote to its profile, once it is up."""
    try:
        text = Path(folder, _PORT_FILE).read_text(encoding='utf-8')
        return int(text.split()[0])
    except (OSError, ValueError, IndexError):
        return None


def end_sign_in_window(profile: str) -> None:
    """Make sure OUR window is gone; one that is already closing gets a
    few seconds, so that it saves its session."""
    run_powershell(
        _profile_script(profile)
        + 'foreach ($i in 1..10) { if (-not (& $ours)) { break }; '
        'Start-Sleep -Milliseconds 500 }; ' + _STOP_OURS
    )


def mac_client_running(located: _mac_locator.LocatedMacApp) -> bool:
    """Whether the main 飞跨 app is up (store windows and helpers run
    from the same bundle and do not count)."""
    for proc in _mac_locator.app_processes(located):
        line = ' '.join(proc.args)
        if '--type=' in line or _MAC_STORE_FLAG in line:
            continue
        if 'crashpad' in (proc.exe or ''):
            continue
        return True
    return False
