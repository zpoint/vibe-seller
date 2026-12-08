"""Live smoke test for the HubStudio bind / open / auto-login flow.

Runs against the REAL HubStudio client on Windows, WSL (driving the
Windows side over 127.0.0.1) or macOS. NOT a CI test: it pins the
coupling to the vendor's local API shapes (verified live 2026-11-30,
client 3.61.2, on Windows and macOS). If HubStudio changes its API
(logged-out shape, the debuggingPort field, the child-log port
record), a scenario FAILS and names what broke.

It reads `test.yaml` from the repo root (gitignored — local-only
config) and SKIPS cleanly when the file or the client is absent:

    python tests/e2e/hubstudio_live_smoke.py
    python tests/e2e/hubstudio_live_smoke.py --restart  # kill client
                                                       # + relaunch

Scenarios: enumerate (paged, size=1 forced to walk ≥2 pages),
open → CDP → about:blank tab, open-again → same port, close → the
client's status list agrees, env_was_open states, logout → auto-login
round trip (needs the credentials in test.yaml), client killed →
ensure_running relaunches it. Exit 0 ⇒ all passed; 1 ⇒ one failed.
"""

# T201: prints in a script.
import argparse
import asyncio
from pathlib import Path
import sys

import aiohttp
import yaml

from app.browser.adapters.hubstudio import HubStudioClient
from app.browser.inject.errors import ClientNotRunning, LoginRequired
from app.browser.ziniao_utils import get_platform

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TEST_YAML = _REPO_ROOT / 'test.yaml'

_results: list[tuple[str, bool, str]] = []


def _record(name: str, passed: bool, detail: str = '') -> None:
    _results.append((name, passed, detail))
    mark = 'PASS' if passed else 'FAIL'
    print(f'  [{mark}] {name}' + (f' — {detail}' if detail else ''), flush=True)


def _load_config() -> dict | None:
    """The hubstudio block of test.yaml, or None (skip cleanly)."""
    if not _TEST_YAML.is_file():
        return None
    try:
        data = yaml.safe_load(_TEST_YAML.read_text(encoding='utf-8'))
    except yaml.YAMLError:
        return None
    cfg = (data or {}).get('hubstudio') or {}
    if not cfg.get('api_port'):
        return None
    return cfg


async def _client_reachable(port: int) -> bool:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                f'http://127.0.0.1:{port}/',
                timeout=aiohttp.ClientTimeout(total=4),
            ) as r:
                body = await r.json(content_type=None)
                return isinstance(body, dict) and 'code' in body
    except Exception:
        return False


async def _cdp_pages(host: str, port: int) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                f'http://{host}:{port}/json/list',
                timeout=aiohttp.ClientTimeout(total=5),
            ) as r:
                targets = await r.json(content_type=None)
        return [t for t in targets if t.get('type') == 'page']
    except Exception:
        return []


async def _status_of(client: HubStudioClient, ref: str) -> int | None:
    """The env's state int from all-browser-status (None when absent)."""
    _, payload = await client.api_call(
        'POST',
        HubStudioClient.P_STATUS,
        json_body={'containerCodes': [str(ref)]},
    )
    for row in ((payload or {}).get('data') or {}).get('containers') or []:
        if str(row.get('containerCode') or '') == str(ref):
            return row.get('status')
    return None


def _main_process_mac() -> str | None:
    """The located bundle's MAIN executable path (macOS), or None.

    The main process's whole command line IS the executable (no
    arguments); the httpServer child runs the SAME executable with a
    long argument tail, and the Electron helpers live under
    ``Contents/Frameworks`` — so an exactly-anchored match singles out
    the main.
    """
    import subprocess

    from app.browser import mac_app_locator
    from app.browser.adapters.hubstudio import mac_app_descriptor

    located = mac_app_locator.locate(mac_app_descriptor())
    if located is None:
        return None
    try:
        proc = subprocess.run(
            ['pgrep', '-f', f'^{located.exe_path}$'],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            encoding='utf-8',
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return located.exe_path if proc.returncode == 0 else None


async def _kill_client(port: int) -> bool:
    """Kill the client's MAIN process (Windows: taskkill; macOS: pkill
    on the exactly-anchored main executable).

    The API port is owned by the httpServer CHILD (verified live), so
    killing the port owner would leave the main alive — a relaunch is
    then a single-instance no-op and the API never comes back. The
    main is the Hubstudio.exe under the install dir whose parent is
    not itself a Hubstudio process; killing it takes the whole tree.
    On macOS the main is the only process whose ENTIRE command line is
    the bundle executable (children and helpers carry arguments).
    """
    import subprocess

    if get_platform() == 'mac':
        exe = await asyncio.to_thread(_main_process_mac)
        if exe is None:
            return False
        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                ['pkill', '-f', f'^{exe}$'],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return proc.returncode == 0
    script = (
        '($p = Get-CimInstance Win32_Process -Filter '
        '"Name=\'Hubstudio.exe\'" | '
        "Where-Object { $_.ExecutablePath -like 'C:\\Program Files\\"
        "Hubstudio\\*' -and $_.ParentProcessId -notin ("
        'Get-CimInstance Win32_Process -Filter "Name=\'Hubstudio.exe\'"'
        ').Id } | Select-Object -First 1) | ForEach-Object '
        '{ taskkill /F /PID $_.ProcessId | Out-Null; "killed" }'
    )
    try:
        out = await asyncio.to_thread(
            subprocess.run,
            [
                'powershell.exe',
                '-NoProfile',
                '-NonInteractive',
                '-Command',
                script,
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return 'killed' in (out.stdout or '')


async def _scenario_enumerate(client: HubStudioClient) -> str | None:
    """Paged enumeration (size forced to 1 → walks every page)."""
    client.LIST_PAGE_SIZE = 1  # force ≥2 pages whenever ≥2 envs exist
    refs = await client.list_stores()
    client.LIST_PAGE_SIZE = HubStudioClient.LIST_PAGE_SIZE
    if not refs:
        return 'the list is empty (no environments for this team?)'
    print(f'    {len(refs)} environments', flush=True)
    for ref in refs:
        if not ref.name or not ref.ref:
            return f'a row lost its binding fields: {ref!r}'
    return None


async def _scenario_open_env_states_close(
    client: HubStudioClient, ref: str
) -> str | None:
    """env_was_open(False) on a closed env → open → CDP answers with a
    page tab → env_was_open(True) → reopen → SAME port → close → the
    client's status list agrees (state 3)."""
    if await client.env_was_open(ref) is not False:
        return 'env reported open before we opened it (hand-opened?)'
    opened = await client.open_store(ref)
    pages = await _cdp_pages(opened.cdp_host, opened.cdp_port)
    if not pages:
        return 'no page tabs after open'
    if await client.env_was_open(ref) is not True:
        return 'env_was_open said False right after our own open'
    again = await client.open_store(ref)
    if (again.cdp_host, again.cdp_port) != (opened.cdp_host, opened.cdp_port):
        return f'port rotated on reopen: {opened.cdp_port} -> {again.cdp_port}'
    await client.close_store(ref)
    await asyncio.sleep(2)
    state = await _status_of(client, ref)
    if state not in (2, 3):
        return f'status said {state} after close (expected 关闭中/已关闭)'
    return None


async def _scenario_auto_login(client: HubStudioClient) -> str | None:
    """Logout → the shared path sees the logged-out shape → the client
    logs itself back in with the stored triple → list works again."""
    _, payload = await client.api_call(
        'POST', '/api/v1/user/logout', json_body={}
    )
    if not isinstance(payload, dict) or payload.get('code') != 0:
        return f'logout answered {payload!r}'
    logged_in = await client.is_logged_in()
    if logged_in:
        return 'still logged in right after logout (shape drifted?)'
    try:
        await client.ensure_logged_in()
    except Exception as e:  # noqa: BLE001 - reported as the failure
        return f'auto-login failed: {e}'
    refs = await client.list_stores()
    if not refs:
        return 'no rows after auto-login'
    return None


async def _kill_api_child(port: int) -> bool:
    """Kill ONLY the httpServer child owning the API port (Windows:
    taskkill; macOS: SIGKILL the lsof-named listener) — the half-dead
    state: the main stays alive, a plain relaunch is a single-instance
    no-op, and only the recovery round comes back."""
    import subprocess

    if get_platform() == 'mac':
        return await asyncio.to_thread(_kill_api_child_mac, port)
    script = (
        f'$p = (Get-NetTCPConnection -LocalPort {port} -State Listen '
        '-ErrorAction SilentlyContinue | Select-Object -First 1)'
        '.OwningProcess; '
        'if ($p) { taskkill /F /PID $p | Out-Null; "killed" } '
        'else { "no-owner" }'
    )
    try:
        out = await asyncio.to_thread(
            subprocess.run,
            [
                'powershell.exe',
                '-NoProfile',
                '-NonInteractive',
                '-Command',
                script,
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return 'killed' in (out.stdout or '')


def _kill_api_child_mac(port: int) -> bool:
    """SIGKILL the process listening on the port (macOS)."""
    import os
    import signal
    import subprocess

    try:
        out = subprocess.run(
            ['lsof', '-nP', '-t', f'-iTCP:{port}', '-sTCP:LISTEN'],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            encoding='utf-8',
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    pids = [int(x) for x in (out.stdout or '').split() if x.isdigit()]
    if not pids:
        return False
    try:
        os.kill(pids[0], signal.SIGKILL)
    except OSError:
        return False
    return True


async def _scenario_api_child_killed(
    client: HubStudioClient, cfg, creds: dict
) -> str | None:
    """--restart: kill ONLY the API child (the main survives) → the
    next browser use recovers through the bounded round (stop the
    install's own processes → relaunch → the API answers). A forced
    kill can also drop the client's session, so the engine's next
    step (ensure_logged_in) runs too. On macOS the API can answer
    BEFORE the login subsystem is ready (recorded live: the first
    login right after the recovery relaunch answers 登录未成功, a
    login seconds later succeeds) — exactly like the engine's next
    browser use, the scenario retries the login ONCE after a wait."""
    port = int(cfg['api_port'])
    if not await _kill_api_child(port):
        return 'could not kill the API child (no port owner?)'
    await asyncio.sleep(2)
    client2 = HubStudioClient(creds)  # no pinned port: full discovery
    try:
        await client2.ensure_running()  # probe → launch(no-op) → round
        try:
            await client2.ensure_logged_in()
        except LoginRequired:
            await asyncio.sleep(10)
            await client2.ensure_logged_in()
        await client2.list_stores()
        return None
    except ClientNotRunning as e:
        return f'ensure_running did not recover: {e}'
    except LoginRequired as e:
        return f'auto-login after the recovery round failed: {e}'
    finally:
        await client2.aclose()


async def _scenario_client_killed(client: HubStudioClient, cfg) -> str | None:
    """--restart: kill the client → the next browser use relaunches it
    (ensure_running) and the env opens."""
    port = int(cfg['api_port'])
    if not await _kill_client(port):
        return 'could not kill the client (no port owner?)'
    await asyncio.sleep(3)
    client2 = HubStudioClient({})  # no pinned port: full discovery
    try:
        await client2.ensure_running()  # discover → launch → poll
        return None
    except ClientNotRunning as e:
        return f'ensure_running did not recover: {e}'
    finally:
        await client2.aclose()


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        '--restart',
        action='store_true',
        help='also kill the client mid-flow and prove recovery',
    )
    args = parser.parse_args()

    cfg = _load_config()
    if cfg is None:
        print('SKIP: no test.yaml hubstudio section (local-only file)')
        return 0
    port = int(cfg['api_port'])
    if not await _client_reachable(port):
        print(
            f'SKIP: no HubStudio local API on 127.0.0.1:{port} '
            '(client not running?)'
        )
        return 0

    creds = {
        'hubstudio_app_key': cfg.get('app_key') or '',
        'hubstudio_app_secret': cfg.get('app_secret') or '',
        'hubstudio_group_code': str(cfg.get('group_code') or ''),
    }
    ref = str(cfg.get('test_container_code') or '')

    print(f'HubStudio live smoke (client on 127.0.0.1:{port})', flush=True)
    client = HubStudioClient({'api_port': port, **creds})
    try:
        # The engine's order: ensure_running → ensure_logged_in (the
        # client may be signed out after a restart — the stored triple
        # signs it back in, which is itself part of the smoke).
        await client.ensure_running()
        await client.ensure_logged_in()
        err = await _scenario_enumerate(client)
        _record('enumerate (paged)', err is None, err or '')
        if not ref:
            _record(
                'open/env states/close',
                False,
                'test.yaml has no hubstudio.test_container_code',
            )
        else:
            err = await _scenario_open_env_states_close(client, ref)
            _record('open/env states/close', err is None, err or '')
        if creds['hubstudio_app_key']:
            err = await _scenario_auto_login(client)
            _record('logout → auto-login → list', err is None, err or '')
        else:
            print(
                '  (no credentials in test.yaml — auto-login skipped)',
                flush=True,
            )
        if args.restart:
            err = await _scenario_api_child_killed(client, cfg, creds)
            _record(
                'API child killed → recovery round recovers',
                err is None,
                err or '',
            )
            err = await _scenario_client_killed(client, cfg)
            _record(
                'client killed → ensure_running recovers',
                err is None,
                err or '',
            )
    finally:
        await client.aclose()

    failed = [r for r in _results if not r[1]]
    print(
        f'\n{len(_results) - len(failed)}/{len(_results)} passed',
        flush=True,
    )
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
